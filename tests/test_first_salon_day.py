"""What a walk through a first salon's day turned up on 24.12: each of these silently lost work, money or a letter."""
from datetime import timedelta

import pytest
from sqlalchemy import update

from app.api.core.clock import utcnow
from app.db.models.money_account import MoneyAccount
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.user import User
from app.db.models.visit import Visit
from tests.tenant_world import build_tenant


def _ok(r, codes=(200, 201)):
    assert r.status_code in codes, f"{r.status_code} {r.text[:300]}"
    return r.json()


@pytest.fixture
def salon(client, db, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070081")
    a["staff"] = db.get(User, a["employee_user_id"])
    a["staff_headers"] = headers_for(a["staff"])
    return a


def _role(client, a, sections, **extra):
    role = _ok(client.post("/businesses/me/roles", json={"name": "R" + str(len(str(sections))) + str(sorted(sections)[0]),
                                                         "sections": sections, **extra}, headers=a["headers"]))
    _ok(client.put(f"/employees/{a['employee']['id']}", json={"role": role["ref"]}, headers=a["headers"]))


def _visit(client, a, hours, **extra):
    start = (utcnow() + timedelta(hours=hours)).replace(minute=0, second=0, microsecond=0)
    return _ok(client.post("/visits/", headers=a["headers"], json={
        "client_id": a["client"]["id"], "specialist_id": a["owner"].id, "service_id": a["service"]["id"],
        "date_start": start.isoformat(), "date_end": (start + timedelta(hours=1)).isoformat(), **extra}))


# --- a master books: the form needs the salon's services ---

def test_a_master_sees_the_services_they_book(client, salon):
    listed = _ok(client.get("/services/", headers=salon["staff_headers"]))
    assert [s["id"] for s in listed["items"]] == [salon["service"]["id"]]


@pytest.mark.parametrize("ready", ["master", "admin", "readonly"])
def test_every_role_that_sees_visits_sees_the_services(client, salon, ready):
    _ok(client.put(f"/employees/{salon['employee']['id']}", json={"role": ready}, headers=salon["headers"]))
    assert _ok(client.get("/services/", headers=salon["staff_headers"]))["total"] == 1


def test_a_role_without_visits_and_settings_still_gets_no_price_list(client, salon):
    _role(client, salon, {"campaigns": "view"})
    assert client.get("/services/", headers=salon["staff_headers"]).status_code == 403


def test_the_services_of_another_salon_stay_out(client, salon, make_user, headers_for):
    b = build_tenant(client, make_user, headers_for, "Bravo", "+42070082")
    assert b["service"]["id"] not in [s["id"] for s in _ok(client.get("/services/", headers=salon["staff_headers"]))["items"]]


# --- the master of a visit changes ---

def test_a_new_master_is_saved(client, db, salon):
    visit = _visit(client, salon, 72)
    _ok(client.put(f"/visits/{visit['id']}", json={"specialist_id": salon["staff"].id, "note": "moved"}, headers=salon["headers"]))
    db.expire_all()
    row = db.get(Visit, visit["id"])
    assert (row.specialist_id, [i.specialist_id for i in row.items], float(row.price)) == (
        salon["staff"].id, [salon["staff"].id], visit["price"])


def test_a_new_master_must_be_free_and_from_the_salon(client, salon, make_user, headers_for):
    first, second = _visit(client, salon, 72), _visit(client, salon, 72, specialist_id=salon["staff"].id)
    assert client.put(f"/visits/{second['id']}", json={"specialist_id": salon["owner"].id},
                      headers=salon["headers"]).status_code == 409, first
    b = build_tenant(client, make_user, headers_for, "Bravo", "+42070083")
    assert client.put(f"/visits/{second['id']}", json={"specialist_id": b["owner"].id},
                      headers=salon["headers"]).status_code == 403


def test_another_client_is_refused_out_loud(client, db, salon):
    visit = _visit(client, salon, 72)
    other = _ok(client.post("/clients/", json={"full_name": "Alpha Other"}, headers=salon["headers"]))
    r = client.put(f"/visits/{visit['id']}", json={"client_id": other["id"]}, headers=salon["headers"])
    assert r.status_code == 409 and r.json()["error"]["detail"]["code"] == "visit_client_fixed"
    # the same client sent along by the form is fine
    _ok(client.put(f"/visits/{visit['id']}", json={"client_id": salon["client"]["id"], "note": "x"}, headers=salon["headers"]))


# --- paid in part ---

def _entry(client, a, visit_id, kind, amount, key):
    currency = _ok(client.get(f"/visits/{visit_id}/settlement", headers=a["headers"]))["currency"]
    return _ok(client.post(f"/visits/{visit_id}/settlement-entries", headers=a["headers"], json={
        "kind": kind, "amount": amount, "currency": currency, "reason": "At the desk", "idempotency_key": key}))


def _paid_in_part(client, db, a):
    # the tenant's own cash desk, opened a few days ago with 100 in it
    db.execute(update(MoneyAccount).where(MoneyAccount.id == a["money_account"]["id"]).values(
        opening_date=(utcnow() - timedelta(days=3)).date()))
    db.commit()
    cash = {**a["money_account"], "before": _balance(client, a, a["money_account"])}
    visit = _visit(client, a, -26, price=500, status="completed", payment_method="cash")
    _entry(client, a, visit["id"], "manual_receipt", "300.00", "part-first-1")
    return cash, visit


def _balance(client, a, account):
    return next(float(x["balance"]) for x in _ok(client.get("/businesses/me/accounts", headers=a["headers"])) if x["id"] == account["id"])


def test_what_was_left_to_pay_does_not_disappear(client, db, salon):
    from app.api.core.debts import client_debts
    cash, visit = _paid_in_part(client, db, salon)
    url = f"/visits/{visit['id']}/settlement"
    assert float(_ok(client.get(url, headers=salon["headers"]))["outstanding"]) == 200
    owed = client_debts(db, salon["business"]["id"])[salon["client"]["id"]]
    assert [float(v) for v in owed.values()] == [200]
    assert _balance(client, salon, cash) == cash["before"] + 300
    _entry(client, salon, visit["id"], "manual_receipt", "200.00", "part-second-1")
    db.rollback()
    assert float(_ok(client.get(url, headers=salon["headers"]))["outstanding"]) == 0
    assert client_debts(db, salon["business"]["id"]) == {}
    assert _balance(client, salon, cash) == cash["before"] + 500


def test_a_paid_mark_alone_and_an_extra_charge_stay_as_they_were(client, db, salon):
    from app.api.core.debts import client_debts
    visit = _visit(client, salon, -26, price=500, status="completed", payment_method="cash")
    _entry(client, salon, visit["id"], "charge", "100.00", "extra-charge-1")
    _entry(client, salon, visit["id"], "manual_receipt", "100.00", "extra-paid-1")
    db.rollback()
    assert client_debts(db, salon["business"]["id"]) == {}


def test_the_payments_report_counts_what_came_in(client, db, salon):
    _paid_in_part(client, db, salon)
    day = lambda d: (utcnow() + timedelta(days=d)).isoformat()  # noqa: E731
    report = _ok(client.get("/analytics/payments/statistics", params={"date_from": day(-5), "date_to": day(1)},
                            headers=salon["headers"]))
    assert "300" in str(report) and "500" not in str(report), report


# --- view only ---

def test_view_only_records_no_work_tips_payments_or_links(client, db, salon):
    visit = _visit(client, salon, -26, price=500, status="completed", payment_method="cash", specialist_id=salon["staff"].id)
    _ok(client.put(f"/employees/{salon['employee']['id']}", json={"role": "readonly"}, headers=salon["headers"]))
    h, url = salon["staff_headers"], f"/visits/{visit['id']}"
    currency = _ok(client.get(f"{url}/settlement", headers=salon["headers"]))["currency"]
    codes = {
        "formula": client.put(f"{url}/work", json={"formula": "6N"}, headers=h),
        "tip": client.put(f"{url}/tip", json={"amount": 10}, headers=h),
        "payment": client.post(f"{url}/settlement-entries", headers=h, json={
            "kind": "manual_receipt", "amount": "1.00", "currency": currency, "reason": "test", "idempotency_key": "view-only-1"}),
        "link": client.post(f"{url}/questionnaire-token", headers=h),
    }
    assert {k: r.status_code for k, r in codes.items()} == {k: 403 for k in codes}


def test_an_accountant_still_records_payments(client, salon):
    visit = _visit(client, salon, -26, price=500, status="completed", payment_method="cash", specialist_id=salon["staff"].id)
    _ok(client.put(f"/employees/{salon['employee']['id']}", json={"role": "accountant"}, headers=salon["headers"]))
    currency = _ok(client.get(f"/visits/{visit['id']}/settlement", headers=salon["headers"]))["currency"]
    r = client.post(f"/visits/{visit['id']}/settlement-entries", headers=salon["staff_headers"], json={
        "kind": "manual_receipt", "amount": "500.00", "currency": currency, "reason": "Paid at the desk",
        "idempotency_key": "accountant-1"})
    assert r.status_code in (200, 201), r.text


# --- a guest whose phone the salon already has ---

def test_a_known_phone_does_not_swallow_the_guests_e_mail(client, db, make_user, headers_for, monkeypatch):
    from app.api.core import notification_preferences
    from tests.test_public_booking_acceptance import _body, _book, _local_utc, _salon
    monkeypatch.setattr(notification_preferences, "channel_ready", lambda channel: channel == "email")
    salon = _salon(client, make_user, headers_for, "Known")
    _ok(client.put("/businesses/me/notification-settings", json={"is_enabled": True, "channel": "email"}, headers=salon["headers"]))
    card = _ok(client.post("/clients/", json={"full_name": "Petra Known", "contact_phone": "+420608111222"}, headers=salon["headers"]))
    body = _body(salon, _local_utc(hour=11)[0], "known-phone-1", full_name="Karolina New", phone="+420608111222",
                 email="karolina.new@example.com")
    booked = _ok(_book(client, salon, body))
    assert booked["confirmation_email"] is True
    row = db.query(NotificationOutbox).filter(NotificationOutbox.event_key == f"visit:{booked['id']}:created").one()
    assert row.recipient == "karolina.new@example.com"
    # the salon sees that the guest wrote something else; the card itself is not touched - an address on it opens
    # the client's whole history, and a phone number alone proves nothing
    visit = db.get(Visit, booked["id"])
    assert visit.note == "Online: Karolina New"
    assert row.payload["client_name"] == "Karolina New"
    again = _ok(client.get(f"/clients/{card['id']}", headers=salon["headers"]))
    assert (again["full_name"], again["contact_email"]) == ("Petra Known", None)
