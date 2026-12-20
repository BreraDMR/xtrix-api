"""D5: duplicate clients in a salon - found by phone (any format), email or name with birthday - and what a merge
would move, before anything is touched.
"""
from datetime import timedelta

from app.api.core.clock import utcnow
from app.db.models.user import User
from app.db.models.visit import Visit


def _salon(client, make_user, headers_for, name):
    owner = make_user("business_owner", full_name=f"{name} Owner", email=f"{name.lower()}.dup@example.com")
    headers = headers_for(owner)
    business = client.post("/businesses/", json={"name": f"{name} Salon", "business_type": "salon"}, headers=headers)
    assert business.status_code == 200, business.text
    return {"owner": owner, "headers": headers, "business_id": business.json()["id"]}


def _client(client, salon, **body):
    row = client.post("/clients/", json=body, headers=salon["headers"])
    assert row.status_code == 200, row.text
    return row.json()["id"]


def _groups(client, headers):
    response = client.get("/businesses/me/client-duplicates", headers=headers)
    assert response.status_code == 200, response.text
    return {(group["reason"], frozenset(item["id"] for item in group["clients"])) for group in response.json()}


def _local_phone(db, client_id, phone):
    # the API takes +country numbers only; a bare local one comes from an import
    from app.db.models.client import Client
    db.get(Client, client_id).contact_phone = phone
    db.commit()


def test_finds_duplicates_by_phone_email_and_name_with_birthday(client, db, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Dupfind")
    a = _client(client, salon, full_name="Jana Nova", contact_phone="+420777123456")
    b = _client(client, salon, full_name="Jana N.")
    _local_phone(db, b, "777 123 456")
    c = _client(client, salon, full_name="Olga Kral", contact_email="Olga@Example.com")
    d = _client(client, salon, full_name="Olga K")
    from app.db.models.client import Client
    db.get(Client, d).contact_email = "olga@example.com "   # an old card: the API refuses a second one today
    db.commit()
    e = _client(client, salon, full_name="Eva  Mala", birth_date="1990-05-01")
    f = _client(client, salon, full_name="eva mala", birth_date="1990-05-01")
    _client(client, salon, full_name="Eva Mala", birth_date="1991-05-01")      # same name, another birthday
    _client(client, salon, full_name="Unique Person", contact_phone="+420777999000")
    assert _groups(client, salon["headers"]) == {
        ("phone", frozenset({a, b})), ("email", frozenset({c, d})), ("name_birthday", frozenset({e, f}))}


def test_preview_says_what_moves_and_what_clashes(client, db, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Duppreview")
    h = salon["headers"]
    keep = _client(client, salon, full_name="Keep Me", contact_phone="+420777100200")
    dup = _client(client, salon, full_name="Dup Me", contact_email="dup@example.com")
    _local_phone(db, dup, "777100200")
    client.put(f"/clients/{keep}/profile", json={"tags": ["vip"]}, headers=h)
    client.put(f"/clients/{dup}/profile", json={"tags": ["VIP", "blonde"]}, headers=h)
    client.post(f"/clients/{dup}/notes", json={"body": "Allergic to latex"}, headers=h)
    for days in (30, 60):
        start = utcnow() - timedelta(days=days)
        db.add(Visit(client_id=dup, specialist_id=salon["owner"].id, business_id=salon["business_id"],
                     date_start=start, date_end=start + timedelta(minutes=30), price=10, status="completed"))
    db.commit()

    response = client.get("/businesses/me/client-duplicates/preview", params={"keep": keep, "merge": dup}, headers=h)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["keep"]["id"] == keep and body["merge"]["id"] == dup
    moves = {item["area"]: item["count"] for item in body["moves"]}
    assert moves["visits"] == 2
    assert moves["notes"] == 1
    assert body["tags_after"] == ["vip", "blonde"]
    assert "dup@example.com" in body["contacts_to_add"]
    assert body["merge_card_shared"] is False


def test_preview_refuses_the_same_client_and_foreign_or_hidden_ones(client, db, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Dupguard")
    other = _salon(client, make_user, headers_for, "Dupother")
    a = _client(client, salon, full_name="A One")
    b = _client(client, salon, full_name="B Two")
    foreign = _client(client, other, full_name="F Three")
    path = "/businesses/me/client-duplicates/preview"
    assert client.get(path, params={"keep": a, "merge": a}, headers=salon["headers"]).status_code == 422
    assert client.get(path, params={"keep": a, "merge": foreign}, headers=salon["headers"]).status_code == 404
    assert client.get(path, params={"keep": a, "merge": b}, headers=other["headers"]).status_code == 404
    assert _groups(client, other["headers"]) == set()

    employee = client.post("/employees/create-with-user", json={"full_name": "Dup Staff", "email": "dup.staff@example.com"},
                           headers=salon["headers"]).json()
    staff = headers_for(db.get(User, employee["employee_user_id"]))
    # merging rewrites the salon's records: owner-level
    assert client.get(path, params={"keep": a, "merge": b}, headers=staff).status_code == 403
    assert client.get("/businesses/me/client-duplicates", headers=staff).status_code == 403
