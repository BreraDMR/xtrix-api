"""W52: the "stock" section of a role at "edit" lets a staff member keep the stock.

Until now a role could give "stock: edit" (the ready "admin" role does), but receipts, transfers, counts,
locations, voiding a sale and the product cards stayed the owner's. "view", roles without the section and
staff without a role keep the old rule: these writes are refused.
"""
import pytest

from app.db.models.user import User


def _ok(r, codes=(200, 201, 204)):
    assert r.status_code in codes, r.text[:300]
    return r.json() if r.content else None


@pytest.fixture
def shop(client, db, make_user, headers_for):
    owner = make_user("business_owner")
    h = headers_for(owner)
    business = _ok(client.post("/businesses/", json={"name": "Stock Role Salon", "business_type": "salon",
                                                     "currency": "CZK"}, headers=h))
    product = _ok(client.post("/products/", json={"business_id": business["id"], "name": "Shampoo", "unit": "pcs",
                                                  "quantity": 10}, headers=h))
    body = _ok(client.post("/employees/create-with-user", json={
        "full_name": "Stock Keeper", "email": "stock.keeper.w52@example.com"}, headers=h))
    employee = body.get("employee", body)
    staff = db.query(User).filter(User.email == "stock.keeper.w52@example.com").one()
    return {"h": h, "business": business, "product": product, "employee": employee, "sh": headers_for(staff)}


def _role(client, shop, role):
    _ok(client.put(f"/employees/{shop['employee']['id']}", json={"role": role}, headers=shop["h"]))


def _custom(client, shop, level):
    role = _ok(client.post("/businesses/me/roles", json={
        "name": f"Stock {level}", "sections": {"stock": level, "visits": "view"}}, headers=shop["h"]))
    _role(client, shop, role["ref"])


def _writes(client, shop):
    """Every stock write the staff member tries, by name -> status code."""
    sh, pid, bid = shop["sh"], shop["product"]["id"], shop["business"]["id"]
    codes = {}
    r = client.post("/stock/locations", json={"name": "Shelf W52"}, headers=sh)
    codes["location"] = r.status_code
    location_id = r.json()["id"] if r.status_code == 201 else None
    codes["receipt"] = client.post("/stock/receipts", json={"product_id": pid, "quantity": 2, "unit_cost": "50",
                                                            "supplier": "Wella"}, headers=sh).status_code
    codes["transfer"] = client.post("/stock/transfers", json={
        "product_id": pid, "from_location_id": None, "to_location_id": location_id, "quantity": 1},
        headers=sh).status_code if location_id else 403
    codes["count"] = client.post("/stock/counts", json={"location_id": None, "lines": [
        {"product_id": pid, "counted": 9}]}, headers=sh).status_code
    sale = _ok(client.post("/stock/sales", json={"product_id": pid, "quantity": 1, "unit_price": "200", "payment_method": "cash"},
                           headers=shop["h"]))
    codes["void"] = client.post(f"/stock/sales/{sale['id']}/void", json={"reason": "wrong item"},
                                headers=sh).status_code
    r = client.post("/products/", json={"business_id": bid, "name": "Conditioner W52", "unit": "pcs", "quantity": 1},
                    headers=sh)
    codes["create"] = r.status_code
    codes["update"] = client.put(f"/products/{pid}", json={"name": "Shampoo 2"}, headers=sh).status_code
    codes["add"] = client.post(f"/products/{pid}/add-quantity", params={"quantity": 1}, headers=sh).status_code
    extra = _ok(client.post("/products/", json={"business_id": bid, "name": "Old W52", "unit": "pcs", "quantity": 0},
                            headers=shop["h"]))
    codes["delete"] = client.delete(f"/products/{extra['id']}", headers=sh).status_code
    if location_id:
        # the shelf holds the transferred piece; move it back so it may be archived
        client.post("/stock/transfers", json={"product_id": pid, "from_location_id": location_id,
                                              "to_location_id": None, "quantity": 1}, headers=sh)
        codes["archive"] = client.delete(f"/stock/locations/{location_id}", headers=sh).status_code
    else:
        codes["archive"] = 403
    return codes


def test_stock_edit_keeps_the_stock(client, shop):
    _custom(client, shop, "edit")
    codes = _writes(client, shop)
    assert {name: code for name, code in codes.items() if code not in (200, 201, 204)} == {}


def test_the_ready_admin_role_keeps_the_stock(client, shop):
    _role(client, shop, "admin")
    codes = _writes(client, shop)
    assert codes["receipt"] == 201 and codes["create"] in (200, 201) and codes["void"] == 200


@pytest.mark.parametrize("role", [None, "master", "readonly", "stock-view"])
def test_others_still_can_not_write(client, shop, role):
    if role == "stock-view":
        _custom(client, shop, "view")
    elif role:
        _role(client, shop, role)
    codes = _writes(client, shop)
    assert set(codes.values()) == {403}, codes
