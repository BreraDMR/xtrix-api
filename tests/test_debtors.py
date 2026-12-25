"""R2 (Damir 22.12): a debtor is a client with a completed visit that is not fully paid.

One count of what is owed - the visit's price after discounts and bonuses minus what was paid, per currency - feeds
the "debtors" segment, the visits filter and the assistant. A visit marked paid by cash, card, transfer or "other"
counts as paid in full; a visit whose amounts are not all known (unknown currency, a payment to review) is not
called a debt.
"""
from datetime import timedelta
from decimal import Decimal

import pytest

from app.ai.context import build_context
from app.api.core import client_segments, debts
from app.api.core.clock import utcnow
from app.api.crud import crud_user
from app.db.models.user import User
from app.db.models.visit import Visit
from app.db.models.visit_settlement_entry import VisitSettlementEntry
from tests.test_client_segments import _client, _ids

_hour = [0]


@pytest.fixture
def salon(client, make_user, headers_for):
    owner = make_user("business_owner", full_name="Debt Owner", email="debt.owner@example.com")
    headers = headers_for(owner)
    business = client.post("/businesses/", json={"name": "Debt Salon", "business_type": "salon"}, headers=headers)
    assert business.status_code == 200, business.text
    return {"owner": owner, "headers": headers, "business_id": business.json()["id"]}


def _visit(db, salon, client_id, *, price=100, status="completed", payment_method=None, currency="EUR", days_ago=3):
    _hour[0] += 1
    start = (utcnow() - timedelta(days=days_ago)).replace(minute=0, second=0, microsecond=0) - timedelta(hours=_hour[0])
    visit = Visit(client_id=client_id, specialist_id=salon["owner"].id, business_id=salon["business_id"],
                  date_start=start, date_end=start + timedelta(minutes=30), price=price, status=status,
                  payment_method=payment_method, currency_snapshot=currency)
    db.add(visit)
    db.commit()
    return visit.id


def _receipt(db, salon, visit_id, amount, currency="EUR"):
    _hour[0] += 1
    db.add(VisitSettlementEntry(business_id=salon["business_id"], visit_id=visit_id, kind="manual_receipt",
                                amount=Decimal(amount), currency=currency, reason="part paid",
                                idempotency_key=f"debt-test-{_hour[0]:04d}", request_hash="d" * 64,
                                created_at=utcnow()))
    db.commit()


@pytest.fixture
def book(client, db, salon):
    p = {}
    p["owes"] = _client(client, salon, "Owing Olga")
    p["owes_visit"] = _visit(db, salon, p["owes"])
    p["paid"] = _client(client, salon, "Paid Petra")
    _visit(db, salon, p["paid"], payment_method="cash")
    _visit(db, salon, p["paid"], payment_method="transfer")
    p["part"] = _client(client, salon, "Part Pavla")
    p["part_visit"] = _visit(db, salon, p["part"])
    _receipt(db, salon, p["part_visit"], "30")
    p["planned"] = _client(client, salon, "Planned Pia")
    _visit(db, salon, p["planned"], status="planned", days_ago=-3)
    _visit(db, salon, p["planned"], status="cancelled")
    p["unknown"] = _client(client, salon, "Unknown Ulla")
    _visit(db, salon, p["unknown"], currency=None)
    p["two"] = _client(client, salon, "Two Tana")
    _visit(db, salon, p["two"], price=50)
    _visit(db, salon, p["two"], price=200, currency="CZK")
    return p


def test_one_count_of_what_is_owed_per_client_and_currency(db, salon, book):
    owed = debts.client_debts(db, salon["business_id"])
    assert owed == {
        book["owes"]: {"EUR": Decimal("100.00")},
        book["part"]: {"EUR": Decimal("70.00")},
        book["two"]: {"EUR": Decimal("50.00"), "CZK": Decimal("200.00")},
    }
    visits = debts.visit_debts(db, salon["business_id"])
    assert visits[book["owes_visit"]] == (book["owes"], "EUR", Decimal("100.00"))
    assert visits[book["part_visit"]] == (book["part"], "EUR", Decimal("70.00"))
    assert len(visits) == 4


def test_a_payment_mark_or_full_receipt_ends_the_debt(db, salon, book):
    _receipt(db, salon, book["part_visit"], "70")
    db.query(Visit).filter(Visit.id == book["owes_visit"]).update({"payment_method": "card"})
    db.commit()
    assert set(debts.client_debts(db, salon["business_id"])) == {book["two"]}


def test_debtors_segment_in_the_list_and_the_counts(client, salon, book):
    assert "debtors" in client_segments.SEGMENTS
    assert _ids(client, salon, "debtors") == {book["owes"], book["part"], book["two"]}
    counts = {item["key"]: item["clients"] for item in
              client.get("/businesses/me/client-segments/builtin", headers=salon["headers"]).json()}
    assert counts["debtors"] == 3


def test_another_salon_sees_no_debtors_of_this_one(client, make_user, headers_for, salon, book):
    other_owner = make_user("business_owner", full_name="Other Debt Owner", email="debt.other@example.com")
    other = headers_for(other_owner)
    client.post("/businesses/", json={"name": "Other Debt Salon", "business_type": "salon"}, headers=other)
    assert _ids(client, salon, "debtors", headers=other) == set()
    response = client.get("/visits/", params={"unpaid": True}, headers=other)
    assert response.status_code == 200, response.text
    assert response.json()["total"] == 0


def test_visits_filter_shows_the_unpaid_completed_visits(client, salon, book):
    response = client.get("/visits/", params={"unpaid": True, "per_page": 100}, headers=salon["headers"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 4
    assert {item["client_id"] for item in body["items"]} == {book["owes"], book["part"], book["two"]}


def test_staff_without_money_rights_get_no_debts(client, db, salon, book, headers_for):
    employee = client.post("/employees/create-with-user", json={"full_name": "Debt Staff",
                                                                "email": "debt.staff@example.com"},
                           headers=salon["headers"]).json()
    staff = headers_for(db.get(User, employee["employee_user_id"]))
    assert client.get("/visits/", params={"unpaid": True}, headers=staff).status_code == 403
    counts = {item["key"]: item["clients"] for item in
              client.get("/businesses/me/client-segments/builtin", headers=staff).json()}
    assert counts["debtors"] == 0


@pytest.mark.parametrize("text", ["Who owes us money?", "Кто нам должен?", "Kdo nám dluží?", "Список должников"])
def test_the_assistant_gets_the_debts_on_a_debt_question(db, salon, book, text):
    owner = crud_user.get_active_user(db, salon["owner"].id)
    money = build_context(db, owner, text, locale="en", tz_name="UTC", now=utcnow())["money"]
    owed = money["debts"]
    assert owed["total"] == [{"currency": "CZK", "amount": "200.00"}, {"currency": "EUR", "amount": "220.00"}]
    assert owed["clients"] == 3
    names = {row["name"] for row in owed["debtors"]}
    assert names == {"Owing Olga", "Part Pavla", "Two Tana"}
    assert "not available" not in money["note"]


def test_no_debts_for_a_revenue_question(db, salon, book):
    owner = crud_user.get_active_user(db, salon["owner"].id)
    money = build_context(db, owner, "What's our revenue today?", locale="en", tz_name="UTC", now=utcnow())["money"]
    assert "debts" not in money
