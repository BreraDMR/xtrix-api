"""I4b: selling a product.

A sale writes the product off a location (the main one by default), keeps the price, the salon currency and
the payment method, and its money lands on the money account of that method. Voiding a sale puts the stock
back and takes the money off. The same `client_request_id` never sells twice.
"""
from decimal import Decimal

import pytest

from tests.test_stock_locations import _levels, _location, _ok


@pytest.fixture
def shop(client, make_user, headers_for):
    owner = make_user("business_owner")
    h = headers_for(owner)
    business = _ok(client.post("/businesses/", json={"name": "Sale Salon", "business_type": "salon",
                                                     "currency": "CZK"}, headers=h))
    product = _ok(client.post("/products/", json={"business_id": business["id"], "name": "Hair oil", "unit": "pcs",
                                                  "quantity": 10, "price_per_unit": 250}, headers=h))
    return {"owner": owner, "h": h, "business": business, "product": product}


def _sell(client, shop, **fields):
    body = {"product_id": shop["product"]["id"], "quantity": 2, "payment_method": "card", **fields}
    return client.post("/stock/sales", json=body, headers=shop["h"])


def test_a_sale_writes_off_stock_and_lands_on_the_account(client, shop):
    terminal = _ok(client.post("/businesses/me/accounts", json={"name": "Terminal", "kind": "card",
                                                                "payment_methods": ["card"]}, headers=shop["h"]))
    sale = _sell(client, shop)
    assert sale.status_code == 201, sale.text
    body = sale.json()
    assert Decimal(body["unit_price"]) == Decimal("250") and Decimal(body["total"]) == Decimal("500")
    assert body["currency"] == "CZK" and body["payment_method"] == "card"
    assert _levels(client, shop) == ({None: Decimal("8")}, Decimal("8"))
    account = _ok(client.get(f"/businesses/me/accounts/{terminal['id']}", headers=shop["h"]))
    assert Decimal(account["balance"]) == Decimal("500")
    statement = _ok(client.get(f"/businesses/me/accounts/{terminal['id']}/statement", headers=shop["h"]))
    assert [line["kind"] for line in statement["lines"]] == ["sale"]
    journal = _ok(client.get("/stock/movements", params={"product_id": shop["product"]["id"]}, headers=shop["h"]))
    assert journal[0]["kind"] == "sale" and Decimal(str(journal[0]["quantity"])) == Decimal("2")


def test_a_sale_from_a_location_and_its_own_price(client, shop):
    cabinet = _location(client, shop, "Reception")
    _ok(client.post("/stock/transfers", json={"product_id": shop["product"]["id"], "from_location_id": None,
                                              "to_location_id": cabinet["id"], "quantity": 3}, headers=shop["h"]))
    assert _sell(client, shop, location_id=cabinet["id"], quantity=4).status_code == 409
    sold = _ok(_sell(client, shop, location_id=cabinet["id"], quantity=3, unit_price="199.90"))
    assert Decimal(sold["total"]) == Decimal("599.70")
    assert _levels(client, shop) == ({None: Decimal("7"), cabinet["id"]: Decimal("0")}, Decimal("7"))


def test_a_product_without_a_price_needs_one(client, shop):
    bare = _ok(client.post("/products/", json={"business_id": shop["business"]["id"], "name": "Comb",
                                               "quantity": 5}, headers=shop["h"]))
    assert _sell(client, shop, product_id=bare["id"]).status_code == 422
    assert _sell(client, shop, product_id=bare["id"], unit_price="30").status_code == 201


def test_the_same_request_id_sells_once(client, shop):
    first = _sell(client, shop, client_request_id="sale-1")
    again = _sell(client, shop, client_request_id="sale-1")
    assert first.status_code == 201 and again.status_code == 200
    assert again.json()["id"] == first.json()["id"]
    assert _levels(client, shop) == ({None: Decimal("8")}, Decimal("8"))
    assert _sell(client, shop, client_request_id="sale-1", quantity=3).status_code == 409


def test_voiding_a_sale_puts_the_stock_back_and_takes_the_money_off(client, shop):
    cash = _ok(client.post("/businesses/me/accounts", json={"name": "Cash", "kind": "cash",
                                                            "payment_methods": ["cash"]}, headers=shop["h"]))
    sale = _ok(_sell(client, shop, payment_method="cash"))
    voided = client.post(f"/stock/sales/{sale['id']}/void", json={"reason": "Returned unopened"}, headers=shop["h"])
    assert voided.status_code == 200, voided.text
    assert voided.json()["voided"] is True
    assert client.post(f"/stock/sales/{sale['id']}/void", json={"reason": "Again"}, headers=shop["h"]).status_code == 409
    assert _levels(client, shop) == ({None: Decimal("10")}, Decimal("10"))
    assert Decimal(_ok(client.get(f"/businesses/me/accounts/{cash['id']}", headers=shop["h"]))["balance"]) == 0
    listed = _ok(client.get("/stock/sales", headers=shop["h"]))
    assert [row["voided"] for row in listed] == [True]


def test_only_this_salon(client, make_user, headers_for, shop):
    sale = _ok(_sell(client, shop))
    other = make_user("business_owner")
    oh = headers_for(other)
    _ok(client.post("/businesses/", json={"name": "Other", "business_type": "salon", "currency": "CZK"}, headers=oh))
    assert client.post("/stock/sales", json={"product_id": shop["product"]["id"], "quantity": 1,
                                             "payment_method": "cash"}, headers=oh).status_code == 404
    assert client.post(f"/stock/sales/{sale['id']}/void", json={"reason": "Not mine"}, headers=oh).status_code == 404
    assert _ok(client.get("/stock/sales", headers=oh)) == []
