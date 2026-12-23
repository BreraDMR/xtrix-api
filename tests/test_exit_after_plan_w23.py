"""W23 (23.12): what an owner can take after the plan ends.

Three days of viewing after the trial or a paid period, with the whole-salon export and the request to close the
salon open; then everything is closed and the owner writes to us (docs/resheniya.md, 23.12).
"""
from datetime import timedelta

import pytest

from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.api.crud import crud_subscription
from app.db.models.subscription import Subscription
from app.db.models.user import User
from tests.tenant_world import build_tenant


@pytest.fixture
def tenant(client, make_user, headers_for, monkeypatch):
    monkeypatch.setattr(settings, "pilot_mode_enabled", True)
    return build_tenant(client, make_user, headers_for, "Exw", "+420797")


def _trial_ended(db, owner, days):
    sub = crud_subscription.get_active_subscription(db, owner.id)
    sub.trial_end = sub.current_period_end = utcnow() - timedelta(days=days)
    db.commit()


def _paid(db, owner, *, ended, **fields):
    for sub in db.query(Subscription).filter_by(user_id=owner.id, is_trial=True):
        sub.status, sub.trial_end = "expired", utcnow() - timedelta(days=60)
        sub.current_period_end = sub.trial_end
    plan = crud_subscription.get_plan_by_code(db, "solo_basic")
    values = {"status": "expired", "provider": "stripe", "external_id": "sub_w23", **fields}
    db.add(Subscription(user_id=owner.id, plan_id=plan.id, is_trial=False, current_period_end=ended, **values))
    db.commit()


def _mode(client, tenant):
    return client.get("/subscriptions/access", headers=tenant["headers"]).json()


def test_the_salon_export_and_closing_work_while_viewing_lasts(client, db, tenant, headers_for):
    _trial_ended(db, tenant["owner"], 1)
    headers = tenant["headers"]
    assert _mode(client, tenant)["crm_mode"] == "read_only"
    export = client.get("/businesses/me/export", headers=headers)
    assert export.status_code == 200 and export.headers["content-type"] == "application/zip"
    assert client.post("/businesses/me/deletion", json={"confirm_name": "Exw Salon"}, headers=headers).status_code == 200
    assert client.delete("/businesses/me/deletion", headers=headers).status_code == 200
    # everything else stays as it was: no other exports, no changes, nothing for staff
    assert client.get("/clients/export/csv", headers=headers).status_code == 402
    assert client.put("/businesses/me", json={"name": "New"}, headers=headers).status_code == 402
    staff = headers_for(db.get(User, tenant["employee_user_id"]))
    assert client.get("/businesses/me/export", headers=staff).status_code in (402, 403)


def test_after_three_days_the_export_is_closed_too(client, db, tenant):
    _trial_ended(db, tenant["owner"], 3)
    assert _mode(client, tenant)["crm_mode"] == "blocked"
    assert client.get("/businesses/me/export", headers=tenant["headers"]).status_code == 402
    assert client.post("/businesses/me/deletion", json={"confirm_name": "Exw Salon"},
                       headers=tenant["headers"]).status_code == 402


@pytest.mark.parametrize("status", ["expired", "active", "pending_cancellation", "cancelled"])
def test_a_paid_plan_that_ended_gives_three_days_of_viewing(client, db, tenant, status):
    ended = utcnow() - timedelta(days=1)
    _paid(db, tenant["owner"], ended=ended, status=status, cancelled_at=utcnow() - timedelta(days=20),
          cancel_at_period_end=True)
    state = _mode(client, tenant)
    assert (state["crm_mode"], state["reason"]) == ("read_only", "subscription_expired")
    assert client.get("/clients/", headers=tenant["headers"]).status_code == 200
    assert client.get("/businesses/me/export", headers=tenant["headers"]).status_code == 200


def test_a_paid_plan_is_closed_after_the_three_days(client, db, tenant):
    _paid(db, tenant["owner"], ended=utcnow() - timedelta(days=3))
    assert _mode(client, tenant)["crm_mode"] == "blocked"


def test_a_plan_cancelled_at_once_counts_from_the_cancellation(client, db, tenant):
    """Stripe keeps the end of the period in the future; the three days start when the plan stopped."""
    ahead = utcnow() + timedelta(days=25)
    _paid(db, tenant["owner"], ended=ahead, status="cancelled", cancelled_at=utcnow() - timedelta(days=1))
    assert _mode(client, tenant)["crm_mode"] == "read_only"
    db.query(Subscription).filter_by(external_id="sub_w23").update({"cancelled_at": utcnow() - timedelta(days=4)})
    db.commit()
    assert _mode(client, tenant)["crm_mode"] == "blocked"


@pytest.mark.parametrize("status", ["incomplete", "past_due", "unpaid"])
def test_a_payment_that_did_not_go_through_opens_nothing(client, db, tenant, status):
    _paid(db, tenant["owner"], ended=utcnow() + timedelta(days=25), status=status)
    assert _mode(client, tenant)["crm_mode"] == "blocked"
