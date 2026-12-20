"""D5: merging a duplicate into the kept card - this salon's records move, the duplicate leaves the salon, the card
itself stays (it may belong to another salon too) - with a journal and undo.
"""
from datetime import timedelta
from decimal import Decimal

from app.api.core.clock import utcnow
from app.db.models.client import Client
from app.db.models.client_business_relation import ClientBusinessRelation
from app.db.models.client_cashback_balance import ClientCashbackBalance
from app.db.models.client_note import ClientNote
from app.db.models.user import User
from app.db.models.visit import Visit


def _salon(client, make_user, headers_for, name):
    owner = make_user("business_owner", full_name=f"{name} Owner", email=f"{name.lower()}.merge@example.com")
    headers = headers_for(owner)
    business = client.post("/businesses/", json={"name": f"{name} Salon", "business_type": "salon"}, headers=headers)
    assert business.status_code == 200, business.text
    return {"owner": owner, "headers": headers, "business_id": business.json()["id"]}


def _client(client, salon, **body):
    row = client.post("/clients/", json=body, headers=salon["headers"])
    assert row.status_code == 200, row.text
    return row.json()["id"]


def _visit(db, salon, client_id, days_ago):
    start = (utcnow() - timedelta(days=days_ago)).replace(microsecond=0) + timedelta(minutes=client_id % 40)
    db.add(Visit(client_id=client_id, specialist_id=salon["owner"].id, business_id=salon["business_id"],
                 date_start=start, date_end=start + timedelta(minutes=20), price=10, status="completed"))
    db.commit()


def _relation(db, client_id, business_id):
    db.expire_all()
    return db.query(ClientBusinessRelation).filter_by(client_id=client_id, business_id=business_id).first()


def _world(client, db, make_user, headers_for, name):
    salon = _salon(client, make_user, headers_for, name)
    h, bid = salon["headers"], salon["business_id"]
    keep = _client(client, salon, full_name="Keep Kate", contact_phone="+420777300400")
    dup = _client(client, salon, full_name="Dup Kate", contact_email=f"{name.lower()}.dup@example.com")
    client.put(f"/clients/{keep}/profile", json={"tags": ["vip"], "preferences": "Quiet room"}, headers=h)
    client.put(f"/clients/{dup}/profile", json={"tags": ["VIP", "blonde"], "preferences": "Coffee"}, headers=h)
    client.post(f"/clients/{dup}/notes", json={"body": "Allergic to latex"}, headers=h)
    _visit(db, salon, dup, 30)
    _visit(db, salon, keep, 10)
    for cid, points, amount in ((keep, 10, "5.00"), (dup, 7, "3.50")):
        # set straight on the row: _relation() expires the session and would drop an unsaved change
        db.query(ClientBusinessRelation).filter_by(client_id=cid, business_id=bid).update({"loyalty_points": points})
        db.add(ClientCashbackBalance(business_id=bid, client_id=cid, currency="CZK", balance=Decimal(amount)))
    db.commit()
    return salon, keep, dup


def test_merge_moves_this_salons_records_and_keeps_the_card(client, db, make_user, headers_for):
    salon, keep, dup = _world(client, db, make_user, headers_for, "Mergeone")
    h, bid = salon["headers"], salon["business_id"]
    merged = client.post("/businesses/me/client-duplicates/merge", json={"keep": keep, "merge": dup}, headers=h)
    assert merged.status_code == 200, merged.text
    body = merged.json()
    assert body["keep_id"] == keep and body["merge_id"] == dup and body["undone_at"] is None
    moved = {item["area"]: item["count"] for item in body["moved"]}
    assert moved["visits"] == 1 and moved["notes"] == 1

    db.expire_all()
    assert db.query(Visit).filter_by(client_id=keep, business_id=bid).count() == 2
    assert db.query(ClientNote).filter_by(client_id=keep, business_id=bid).count() == 1
    kept = _relation(db, keep, bid)
    assert kept.tags == ["vip", "blonde"]
    assert kept.loyalty_points == 17
    assert "Quiet room" in kept.preferences and "Coffee" in kept.preferences
    # the duplicate's balance is added to the kept one; its own row stays at zero so undo can put it back
    balances = {b.client_id: b.balance for b in db.query(ClientCashbackBalance).filter_by(business_id=bid)}
    assert balances == {keep: Decimal("8.50"), dup: Decimal("0.00")}
    assert _relation(db, dup, bid) is None
    assert db.get(Client, dup) is not None and db.get(Client, dup).deleted_at is None
    emails = client.get(f"/clients/{keep}", headers=h).json()
    assert "mergeone.dup@example.com" in str(emails)
    listed = {item["id"] for item in client.get("/clients/", params={"per_page": 100}, headers=h).json()["items"]}
    assert dup not in listed and keep in listed
    journal = client.get("/businesses/me/client-duplicates/merges", headers=h).json()
    assert [item["id"] for item in journal] == [body["id"]]


def test_undo_puts_everything_back(client, db, make_user, headers_for):
    salon, keep, dup = _world(client, db, make_user, headers_for, "Mergeundo")
    h, bid = salon["headers"], salon["business_id"]
    merge_id = client.post("/businesses/me/client-duplicates/merge", json={"keep": keep, "merge": dup},
                           headers=h).json()["id"]
    undone = client.post(f"/businesses/me/client-duplicates/merges/{merge_id}/undo", headers=h)
    assert undone.status_code == 200, undone.text
    assert undone.json()["undone_at"] is not None

    db.expire_all()
    assert db.query(Visit).filter_by(client_id=dup, business_id=bid).count() == 1
    assert db.query(Visit).filter_by(client_id=keep, business_id=bid).count() == 1
    assert db.query(ClientNote).filter_by(client_id=dup, business_id=bid).count() == 1
    assert _relation(db, dup, bid).tags == ["VIP", "blonde"]
    assert _relation(db, dup, bid).loyalty_points == 7
    kept = _relation(db, keep, bid)
    assert kept.tags == ["vip"] and kept.loyalty_points == 10 and kept.preferences == "Quiet room"
    balances = {b.client_id: b.balance for b in db.query(ClientCashbackBalance).filter_by(business_id=bid)}
    assert balances == {keep: Decimal("5.00"), dup: Decimal("3.50")}
    assert "mergeundo.dup@example.com" not in str(client.get(f"/clients/{keep}", headers=h).json())
    assert client.post(f"/businesses/me/client-duplicates/merges/{merge_id}/undo", headers=h).status_code == 409


def test_a_shared_duplicate_stays_whole_in_the_other_salon(client, db, make_user, headers_for):
    salon, keep, dup = _world(client, db, make_user, headers_for, "Mergeshared")
    other = _salon(client, make_user, headers_for, "Mergesharedother")
    db.add(ClientBusinessRelation(client_id=dup, business_id=other["business_id"], tags=["theirs"]))
    db.commit()
    _visit(db, other, dup, 5)
    merged = client.post("/businesses/me/client-duplicates/merge", json={"keep": keep, "merge": dup},
                         headers=salon["headers"])
    assert merged.status_code == 200, merged.text
    db.expire_all()
    assert _relation(db, dup, other["business_id"]).tags == ["theirs"]
    assert db.query(Visit).filter_by(client_id=dup, business_id=other["business_id"]).count() == 1


def test_only_the_owner_of_this_salon_merges_and_undoes(client, db, make_user, headers_for):
    salon, keep, dup = _world(client, db, make_user, headers_for, "Mergeguard")
    other = _salon(client, make_user, headers_for, "Mergeguardother")
    assert client.post("/businesses/me/client-duplicates/merge", json={"keep": keep, "merge": dup},
                       headers=other["headers"]).status_code == 404
    assert client.post("/businesses/me/client-duplicates/merge", json={"keep": keep, "merge": keep},
                       headers=salon["headers"]).status_code == 422
    employee = client.post("/employees/create-with-user", json={"full_name": "Merge Staff", "email": "merge.staff@example.com"},
                           headers=salon["headers"]).json()
    staff = headers_for(db.get(User, employee["employee_user_id"]))
    assert client.post("/businesses/me/client-duplicates/merge", json={"keep": keep, "merge": dup},
                       headers=staff).status_code == 403
    merge_id = client.post("/businesses/me/client-duplicates/merge", json={"keep": keep, "merge": dup},
                           headers=salon["headers"]).json()["id"]
    assert client.post(f"/businesses/me/client-duplicates/merges/{merge_id}/undo",
                       headers=other["headers"]).status_code == 404
    assert client.get("/businesses/me/client-duplicates/merges", headers=other["headers"]).json() == []
