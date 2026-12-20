"""I3d: the old money columns are stored as NUMERIC, not binary FLOAT.

What the salon typed in is what the database keeps (0.1 stays 0.1), and sums in SQL are exact. The API is
unchanged: amounts still come out as JSON numbers.
"""
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import inspect, text

MONEY_COLUMNS = {
    "visits": {"price"},
    "services": {"price"},
    "expenses": {"amount"},
    "products": {"price_per_unit"},
    "transactions": {"amount"},
    "subscription_plans": {"price"},
    "employees": {"base_salary"},
    "salary_adjustments": {"amount"},
    "salary_payments": {"amount"},
    "salary_calculations": {"total_revenue", "commission_amount", "base_salary", "total_salary",
                            "adjustments_total", "total_with_adjustments", "paid_amount"},
    "loyalty_transactions": {"cashback_amount", "cashback_balance_after"},
    "client_business_relations": {"loyalty_cashback"},
    "loyalty_levels": {"min_spending"},
    "loyalty_promotions": {"min_amount"},
}


def test_the_old_money_columns_are_numeric(db):
    inspector = inspect(db.get_bind())
    wrong = []
    for table, columns in MONEY_COLUMNS.items():
        types = {column["name"]: column["type"] for column in inspector.get_columns(table)}
        wrong += [f"{table}.{name}: {types[name]}" for name in sorted(columns) if "NUMERIC" not in str(types[name])]
    assert wrong == []


def test_sums_in_sql_are_exact_and_the_api_still_answers_numbers(client, db, make_user, headers_for):
    owner = make_user("business_owner")
    h = headers_for(owner)
    business = client.post("/businesses/", json={"name": "Exact", "business_type": "salon", "currency": "CZK"},
                           headers=h).json()
    day = (datetime.utcnow() - timedelta(days=1)).isoformat()
    for amount in (0.1, 0.2):
        made = client.post("/expenses/", json={"business_id": business["id"], "amount": amount, "currency": "CZK",
                                               "payment_method": "cash", "expense_date": day, "description": "Tea"},
                           headers=h)
        assert made.status_code in (200, 201), made.text
    total = db.execute(text("SELECT SUM(amount) FROM expenses WHERE business_id = :b"), {"b": business["id"]}).scalar_one()
    assert Decimal(str(total)) == Decimal("0.3") and str(total) == "0.3"
    listed = client.get("/expenses/", params={"business_id": business["id"]}, headers=h)
    assert listed.status_code == 200, listed.text
    rows = listed.json()["items"] if isinstance(listed.json(), dict) else listed.json()
    assert sorted(row["amount"] for row in rows) == [0.1, 0.2]
