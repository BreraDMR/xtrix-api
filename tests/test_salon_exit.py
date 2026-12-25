"""R12 (22.12): leaving Xtrix without calling support.

The owner downloads everything the salon has in one zip, asks to delete the salon by typing its name and gets
90 days to change their mind (docs/resheniya.md, 23.12: after them the salon is archived, not erased). The online
booking link and the gift shop close at once; the plan is cancelled at the end of the paid period unless the
owner keeps another salon. When the date comes a job closes the salon.
"""
import csv
import io
import zipfile
from datetime import timedelta

import pytest

from app.api.core import salon_exit, subscription_cancel_mail
from app.api.core.clock import utcnow
from app.db.models.business import Business
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.subscription import Subscription
from app.db.models.subscription_plan import SubscriptionPlan
from app.db.models.user import User
from tests.tenant_world import build_tenant


@pytest.fixture
def world(client, make_user, headers_for):
    return (build_tenant(client, make_user, headers_for, "Exa", "+420791"),
            build_tenant(client, make_user, headers_for, "Exb", "+420792"))


def _rows(archive: zipfile.ZipFile, name: str) -> list[dict]:
    return list(csv.DictReader(io.StringIO(archive.read(name).decode("utf-8-sig"))))


def test_the_owner_downloads_the_whole_salon_and_nothing_else(client, world, headers_for, db):
    a, _ = world
    r = client.get("/businesses/me/export", headers=a["headers"])
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/zip"
    assert "attachment" in r.headers["content-disposition"]
    archive = zipfile.ZipFile(io.BytesIO(r.content))
    names = set(archive.namelist())
    for table in ("businesses.csv", "clients.csv", "visits.csv", "visit_items.csv", "services.csv",
                  "users.csv", "products.csv", "expense_categories.csv"):
        assert table in names, table
    assert not {"refresh_tokens.csv", "password_reset_tokens.csv", "subscriptions.csv"} & names
    clients = [row["full_name"] for row in _rows(archive, "clients.csv")]
    assert "Exa Klientka" in clients and not [name for name in clients if name.startswith("Exb")]
    assert [row["note"] for row in _rows(archive, "visits.csv")] == ["Exa visit note"]
    assert {row["visit_id"] for row in _rows(archive, "visit_items.csv")} == {str(a["visit"]["id"])}
    assert [row["id"] for row in _rows(archive, "businesses.csv")] == [str(a["business"]["id"])]
    users = _rows(archive, "users.csv")
    assert "hashed_password" not in users[0] and "totp_secret" not in users[0]
    assert "Exb" not in archive.read("users.csv").decode()
    # staff do not take the salon away
    assert client.get("/businesses/me/export", headers=headers_for(db.get(User, a["employee_user_id"]))).status_code == 403


def _enable_booking(client, tenant):
    r = client.put("/businesses/me/public-booking", json={"is_enabled": True}, headers=tenant["headers"])
    assert r.status_code == 200, r.text
    return r.json()["slug"]


def test_deletion_needs_the_salon_name_and_closes_the_link_at_once(client, world, db):
    a, _ = world
    slug = _enable_booking(client, a)
    assert client.get(f"/public/booking/{slug}").status_code == 200
    wrong = client.post("/businesses/me/deletion", json={"confirm_name": "Exb Salon"}, headers=a["headers"])
    assert wrong.status_code == 422, wrong.text
    assert wrong.json()["error"]["detail"]["code"] == "salon_name_mismatch"
    r = client.post("/businesses/me/deletion", json={"confirm_name": " exa salon "}, headers=a["headers"])
    assert r.status_code == 200, r.text
    due = r.json()["deletion_scheduled_for"]
    biz = db.get(Business, a["business"]["id"])
    db.refresh(biz)
    assert biz.deletion_scheduled_for - biz.deletion_requested_at == timedelta(days=90)
    assert due.startswith(biz.deletion_scheduled_for.date().isoformat())
    assert client.get("/businesses/me", headers=a["headers"]).json()["deletion_scheduled_for"] is not None
    assert client.get(f"/public/booking/{slug}").status_code == 404
    # the CRM stays open to export and to change one's mind
    assert client.get("/businesses/me/export", headers=a["headers"]).status_code == 200
    back = client.delete("/businesses/me/deletion", headers=a["headers"])
    assert back.status_code == 200, back.text
    assert back.json()["deletion_scheduled_for"] is None
    assert client.get(f"/public/booking/{slug}").status_code == 200


def test_only_the_founding_owner_can_ask(client, world, headers_for, db):
    a, _ = world
    r = client.post("/businesses/me/deletion", json={"confirm_name": "Exa Salon"},
                    headers=headers_for(db.get(User, a["employee_user_id"])))
    assert r.status_code == 403


def test_the_plan_ends_with_the_paid_period(client, world, db):
    a, _ = world
    owner = a["owner"]
    plan = SubscriptionPlan(code="exit_plan", name="Synthetic", period_days=30, price=200)
    db.add(plan)
    db.flush()
    sub = Subscription(user_id=owner.id, plan_id=plan.id, status="active", provider="bank_transfer",
                       current_period_end=utcnow() + timedelta(days=20))
    db.add(sub)
    db.commit()
    r = client.post("/businesses/me/deletion", json={"confirm_name": "Exa Salon"}, headers=a["headers"])
    assert r.status_code == 200, r.text
    db.refresh(sub)
    assert (sub.status, sub.cancel_at_period_end) == ("pending_cancellation", True)


def test_closing_the_salon_sends_the_no_more_charges_letter(client, world, db):
    a, _ = world
    owner = a["owner"]
    plan = SubscriptionPlan(code="exit_letter_plan", name="Synthetic", period_days=30, price=200)
    db.add(plan)
    db.flush()
    sub = Subscription(user_id=owner.id, plan_id=plan.id, status="active", provider="bank_transfer",
                       current_period_end=utcnow() + timedelta(days=20))
    db.add(sub)
    db.commit()
    r = client.post("/businesses/me/deletion", json={"confirm_name": "Exa Salon"}, headers=a["headers"])
    assert r.status_code == 200, r.text
    # asking twice must not queue a second letter
    client.post("/businesses/me/deletion", json={"confirm_name": "Exa Salon"}, headers=a["headers"])
    letters = db.query(NotificationOutbox).filter(NotificationOutbox.kind == subscription_cancel_mail.KIND,
                                                  NotificationOutbox.user_id == owner.id).all()
    assert [row.recipient for row in letters] == [owner.email]


def test_the_job_closes_the_salon_when_the_date_comes(client, world, db):
    a, b = world
    assert client.post("/businesses/me/deletion", json={"confirm_name": "Exa Salon"},
                       headers=a["headers"]).status_code == 200
    biz, other = db.get(Business, a["business"]["id"]), db.get(Business, b["business"]["id"])
    assert salon_exit.run(db, utcnow() + timedelta(days=89)) == 0
    db.refresh(biz)
    assert biz.deleted_at is None
    assert salon_exit.run(db, utcnow() + timedelta(days=91)) == 1
    db.refresh(biz)
    db.refresh(other)
    assert biz.deleted_at is not None and other.deleted_at is None
    assert salon_exit.run(db, utcnow() + timedelta(days=92)) == 0
