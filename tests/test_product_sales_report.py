"""I4: product sales in the profit report - a line of their own next to the services, inside the profit."""
from datetime import timedelta

from app.db.models.product import Product
from app.db.models.stock import ProductSale
from tests.test_expense_currency_reports import START, expense, quote, report, world  # noqa: F401 - fixture


def sell(db, w, total=50, unit="CZK", business=None, **extra):
    business_id = (business or w["business"]).id
    product = Product(business_id=business_id, name="Hair oil", unit="pcs", quantity=10, price_per_unit=total,
                      currency=unit)
    db.add(product)
    db.flush()
    db.add(ProductSale(**{"business_id": business_id, "product_id": product.id, "quantity": 1, "unit_price": total,
                          "total": total, "currency": unit, "payment_method": "card",
                          "sold_at": START + timedelta(days=1), **extra}))
    db.commit()


def test_sales_are_their_own_line_and_part_of_the_profit(client, db, world):  # noqa: F811
    quote(db, world, "CZK", 100)
    expense(db, world, "CZK", 30)
    sell(db, world, 50)
    data = report(client, world)
    # the revenue is still the services, so the average visit is not blurred by shampoo
    assert data["revenue"] == 100 and data["product_sales"] == 50 and data["expenses"] == 30
    assert data["profit"] == 120 and data["profit_margin"] == 80
    [row] = data["by_currency"]
    assert row["product_sales"] == "50.00" and row["sale_count"] == 1 and row["quote_count"] == 1
    [day] = data["daily"]
    assert day["product_sales"] == 50 and day["profit"] == 120


def test_voided_foreign_and_other_period_sales_do_not_count(client, db, world):  # noqa: F811
    quote(db, world, "CZK", 100)
    sell(db, world, 50, voided_at=START + timedelta(days=2), void_reason="Returned")
    sell(db, world, 70, business=world["other"])
    sell(db, world, 90, sold_at=START - timedelta(days=1))
    data = report(client, world)
    assert data["product_sales"] == 0 and data["profit"] == 100
    assert data["by_currency"][0]["sale_count"] == 0


def test_a_sale_in_another_currency_is_never_added_up(client, db, world):  # noqa: F811
    quote(db, world, "CZK", 100)
    sell(db, world, 50, unit="EUR")
    data = report(client, world)
    assert data["product_sales"] is None and data["profit"] is None and data["requires_review"]
    units = {row["currency"]: row for row in data["by_currency"]}
    assert units["EUR"]["product_sales"] == "50.00" and units["EUR"]["profit"] == "50.00" and units["EUR"]["revenue"] == "0.00"
    assert units["CZK"]["profit"] == "100.00"


def test_a_salon_that_only_sells_still_has_a_margin(client, db, world):  # noqa: F811
    sell(db, world, 50)
    expense(db, world, "CZK", 10)
    data = report(client, world)
    assert data["revenue"] == 0 and data["profit"] == 40 and data["profit_margin"] == 80
