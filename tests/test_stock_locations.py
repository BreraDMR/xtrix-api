"""I4a: several stock locations, receipts, transfers and stock counts.

`products.quantity` stays the salon's total stock, so everything that already adds or writes products off
keeps working. The main location is implicit: its stock is the total minus the extra locations. Every
change made here is a line in the stock journal.
"""
from decimal import Decimal

import pytest


def _ok(r, codes=(200, 201)):
    assert r.status_code in codes, r.text[:300]
    return r.json()


@pytest.fixture
def shop(client, make_user, headers_for):
    owner = make_user("business_owner")
    h = headers_for(owner)
    business = _ok(client.post("/businesses/", json={"name": "Stock Salon", "business_type": "salon",
                                                     "currency": "CZK"}, headers=h))
    product = _ok(client.post("/products/", json={"business_id": business["id"], "name": "Shampoo", "unit": "pcs",
                                                  "quantity": 10}, headers=h))
    return {"owner": owner, "h": h, "business": business, "product": product}


def _levels(client, shop):
    body = _ok(client.get(f"/stock/products/{shop['product']['id']}", headers=shop["h"]))
    return {row["location_id"]: Decimal(str(row["quantity"])) for row in body["levels"]}, Decimal(str(body["total"]))


def _location(client, shop, name):
    return _ok(client.post("/stock/locations", json={"name": name}, headers=shop["h"]))


def test_the_main_location_holds_what_the_extra_ones_do_not(client, shop):
    assert _levels(client, shop) == ({None: Decimal("10")}, Decimal("10"))
    cabinet = _location(client, shop, "Cabinet 2")
    assert client.post("/stock/locations", json={"name": "cabinet 2"}, headers=shop["h"]).status_code == 409
    listed = _ok(client.get("/stock/locations", headers=shop["h"]))
    assert [row["name"] for row in listed] == ["Cabinet 2"]
    moved = client.post("/stock/transfers", json={"product_id": shop["product"]["id"], "from_location_id": None,
                                                  "to_location_id": cabinet["id"], "quantity": 4}, headers=shop["h"])
    assert moved.status_code == 201, moved.text
    assert _levels(client, shop) == ({None: Decimal("6"), cabinet["id"]: Decimal("4")}, Decimal("10"))
    # not more than the location has, and not onto itself
    assert client.post("/stock/transfers", json={"product_id": shop["product"]["id"], "from_location_id": cabinet["id"],
                                                 "to_location_id": None, "quantity": 5}, headers=shop["h"]).status_code == 409
    assert client.post("/stock/transfers", json={"product_id": shop["product"]["id"], "from_location_id": cabinet["id"],
                                                 "to_location_id": cabinet["id"], "quantity": 1}, headers=shop["h"]).status_code == 422
    # a write-off the old way comes from the main location
    _ok(client.post(f"/products/{shop['product']['id']}/reduce-quantity", params={"quantity": 2}, headers=shop["h"]))
    assert _levels(client, shop) == ({None: Decimal("4"), cabinet["id"]: Decimal("4")}, Decimal("8"))


def test_a_receipt_adds_to_a_location_and_keeps_the_price_and_supplier(client, shop):
    cabinet = _location(client, shop, "Cabinet 2")
    received = client.post("/stock/receipts", json={"product_id": shop["product"]["id"], "location_id": cabinet["id"],
                                                    "quantity": 6, "unit_cost": "120.50", "supplier": "Wella CZ"},
                           headers=shop["h"])
    assert received.status_code == 201, received.text
    assert _levels(client, shop) == ({None: Decimal("10"), cabinet["id"]: Decimal("6")}, Decimal("16"))
    journal = _ok(client.get("/stock/movements", params={"product_id": shop["product"]["id"]}, headers=shop["h"]))
    receipt = journal[0]
    assert receipt["kind"] == "receipt" and Decimal(receipt["unit_cost"]) == Decimal("120.50")
    assert receipt["currency"] == "CZK" and receipt["supplier"] == "Wella CZ"


def test_a_count_records_the_difference(client, shop):
    cabinet = _location(client, shop, "Cabinet 2")
    _ok(client.post("/stock/transfers", json={"product_id": shop["product"]["id"], "from_location_id": None,
                                              "to_location_id": cabinet["id"], "quantity": 4}, headers=shop["h"]))
    counted = client.post("/stock/counts", json={"location_id": cabinet["id"], "lines": [
        {"product_id": shop["product"]["id"], "counted": 3}]}, headers=shop["h"])
    assert counted.status_code == 201, counted.text
    assert [Decimal(str(line["difference"])) for line in counted.json()] == [Decimal("-1")]
    assert _levels(client, shop) == ({None: Decimal("6"), cabinet["id"]: Decimal("3")}, Decimal("9"))
    # the main location is counted too
    _ok(client.post("/stock/counts", json={"location_id": None, "lines": [
        {"product_id": shop["product"]["id"], "counted": 7}]}, headers=shop["h"]))
    assert _levels(client, shop) == ({None: Decimal("7"), cabinet["id"]: Decimal("3")}, Decimal("10"))
    kinds = [row["kind"] for row in _ok(client.get("/stock/movements", headers=shop["h"]))]
    assert kinds == ["count", "count", "transfer"]


def test_a_location_with_stock_can_not_be_archived(client, shop):
    cabinet = _location(client, shop, "Cabinet 2")
    _ok(client.post("/stock/transfers", json={"product_id": shop["product"]["id"], "from_location_id": None,
                                              "to_location_id": cabinet["id"], "quantity": 1}, headers=shop["h"]))
    assert client.delete(f"/stock/locations/{cabinet['id']}", headers=shop["h"]).status_code == 409
    _ok(client.post("/stock/transfers", json={"product_id": shop["product"]["id"], "from_location_id": cabinet["id"],
                                              "to_location_id": None, "quantity": 1}, headers=shop["h"]))
    assert client.delete(f"/stock/locations/{cabinet['id']}", headers=shop["h"]).status_code == 204
    assert _ok(client.get("/stock/locations", headers=shop["h"])) == []


def test_only_this_salon(client, make_user, headers_for, shop):
    cabinet = _location(client, shop, "Cabinet 2")
    other = make_user("business_owner")
    oh = headers_for(other)
    _ok(client.post("/businesses/", json={"name": "Other", "business_type": "salon", "currency": "CZK"}, headers=oh))
    assert client.get(f"/stock/products/{shop['product']['id']}", headers=oh).status_code == 404
    assert client.post("/stock/transfers", json={"product_id": shop["product"]["id"], "from_location_id": None,
                                                 "to_location_id": cabinet["id"], "quantity": 1}, headers=oh).status_code == 404
    mine = _location(client, {"h": oh}, "Mine")
    assert client.post("/stock/receipts", json={"product_id": shop["product"]["id"], "location_id": mine["id"],
                                                "quantity": 1}, headers=oh).status_code == 404
    assert client.delete(f"/stock/locations/{cabinet['id']}", headers=oh).status_code == 404
    assert _ok(client.get("/stock/movements", headers=oh)) == []
