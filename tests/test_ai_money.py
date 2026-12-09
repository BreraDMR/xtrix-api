"""E2: the assistant answers money questions from numbers the server counted, never its own.

The owner asking about revenue or no-shows gets a `money` block in DATA: stored prices of completed
visits per currency (as the financial report: no FX, unknown currency counted but not summed) and
no-shows, for today, this week, this month and last month. Staff and other questions get nothing.
"""
from datetime import timedelta

import pytest

from app.ai.context import build_context
from app.api.core.clock import utcnow
from app.api.crud import crud_user
from tests.tenant_world import build_tenant


def _visit(client, t, start, status, price):
    body = {"client_id": t["client"]["id"], "specialist_id": t["owner"].id, "date_start": start.isoformat(),
            "date_end": (start + timedelta(hours=1)).isoformat(), "price": price}
    r = client.post("/visits/", json=body, headers=t["headers"])
    assert r.status_code == 200, r.text
    r = client.put(f"/visits/{r.json()['id']}", json={"status": status, "payment_method": "cash"}
                   if status == "completed" else {"status": status}, headers=t["headers"])
    assert r.status_code == 200, r.text


@pytest.fixture
def salon(client, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070061")
    b = build_tenant(client, make_user, headers_for, "Beta", "+42070062")
    # the tenant's own visit sits in today's hours; move it away so it doesn't clash or count
    far = (utcnow() + timedelta(days=200)).replace(hour=10, minute=0, second=0, microsecond=0)
    client.put(f"/visits/{a['visit']['id']}", headers=a["headers"],
               json={"date_start": far.isoformat(), "date_end": (far + timedelta(hours=1)).isoformat()})
    now = utcnow().replace(minute=0, second=0, microsecond=0)
    _visit(client, a, now - timedelta(minutes=1) - timedelta(hours=2), "completed", 500)
    _visit(client, a, now - timedelta(hours=4), "completed", 300)
    _visit(client, a, now - timedelta(hours=6), "no_show", 900)
    _visit(client, b, now - timedelta(hours=2), "completed", 7000)
    return a, b, now


def _ctx(db, user, text, now):
    return build_context(db, crud_user.get_active_user(db, user.id), text, locale="en", tz_name="UTC",
                         now=now + timedelta(minutes=30))


@pytest.mark.parametrize("text", ["What's our revenue today?", "Какая выручка за месяц?", "Kolik byly tržby?",
                                  "How many no-shows this week?", "сколько неявок"])
def test_the_owner_gets_the_counted_numbers_for_a_money_question(db, salon, text):
    a, _b, now = salon
    money = _ctx(db, a["owner"], text, now)["money"]
    if now.hour >= 7:  # all three visits fall on today (UTC)
        today = money["today"]
        # the visits keep the salon's currency; the test salon's isn't CZK
        from app.db.models.business import Business
        currency = db.get(Business, a["business"]["id"]).currency
        assert today["revenue"] == [{"currency": currency, "amount": "800.00", "visits": 2}]
        assert today["no_show"] == 1
    month = money["this_month"]
    assert sum(int(float(row["amount"])) for row in month["revenue"]) >= 800  # can include today
    assert set(money) == {"today", "this_week", "this_month", "last_month", "note"}
    assert "7000" not in str(money)  # another salon's


def test_no_money_question_no_money_block(db, salon):
    a, _b, now = salon
    assert "money" not in _ctx(db, a["owner"], "Book Clara tomorrow at 10", now)


def test_staff_get_no_money(db, client, headers_for, salon):
    a, _b, now = salon
    from app.db.models.user import User
    employee = client.post("/employees/create-with-user", json={"full_name": "Money Staff",
                                                                "email": "money.staff@example.com"},
                           headers=a["headers"]).json()
    staff = db.get(User, employee["employee_user_id"])
    assert "money" not in _ctx(db, staff, "What's our revenue today?", now)
