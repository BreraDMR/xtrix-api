"""D3: saved segments - a named set of the client list's filters, shared in the salon, with a live count.

The owner saves, renames and deletes them (owner-level, like the salon's client fields); everyone in the salon
reads them, counted over the clients they can see.
"""
from datetime import timedelta

from app.api.core.clock import utcnow
from app.db.models.user import User
from app.db.models.visit import Visit


def _salon(client, make_user, headers_for, name):
    owner = make_user("business_owner", full_name=f"{name} Owner", email=f"{name.lower()}.seg@example.com")
    headers = headers_for(owner)
    business = client.post("/businesses/", json={"name": f"{name} Salon", "business_type": "salon"}, headers=headers)
    assert business.status_code == 200, business.text
    return {"owner": owner, "headers": headers, "business_id": business.json()["id"]}


def _client(client, salon, name, tags=(), **extra):
    row = client.post("/clients/", json={"full_name": name, **extra}, headers=salon["headers"]).json()
    if tags:
        client.put(f"/clients/{row['id']}/profile", json={"tags": list(tags)}, headers=salon["headers"])
    return row["id"]


def test_save_a_segment_and_count_it_live(client, db, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Saved")
    h = salon["headers"]
    a = _client(client, salon, "Anna Blond", tags=["blonde"], gender="female")
    _client(client, salon, "Bara Blond", tags=["blonde"], gender="male")
    _client(client, salon, "Cyril Dark")

    created = client.post("/businesses/me/client-segments", json={
        "name": "Blonde women", "filters": {"tag": "blonde", "gender": "female"}}, headers=h)
    assert created.status_code == 201, created.text
    segment = created.json()
    assert segment["name"] == "Blonde women"
    assert segment["filters"] == {"tag": "blonde", "gender": "female"}
    assert segment["clients"] == 1

    # the count follows the cards, nothing is stored per client
    _client(client, salon, "Dana Blond", tags=["Blonde"], gender="female")
    listed = client.get("/businesses/me/client-segments", headers=h)
    assert listed.status_code == 200, listed.text
    assert [(item["name"], item["clients"]) for item in listed.json()] == [("Blonde women", 2)]

    # a ready-made segment inside a saved one: lost VIPs
    start = utcnow() - timedelta(days=90)
    db.add(Visit(client_id=a, specialist_id=salon["owner"].id, business_id=salon["business_id"],
                 date_start=start, date_end=start + timedelta(minutes=30), price=10, status="completed"))
    db.commit()
    lost = client.post("/businesses/me/client-segments", json={
        "name": "Lost blondes", "filters": {"segment": "lost", "tag": "blonde"}}, headers=h).json()
    assert lost["clients"] == 1

    renamed = client.put(f"/businesses/me/client-segments/{segment['id']}", json={
        "name": "All blondes", "filters": {"tag": "blonde"}}, headers=h)
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["clients"] == 3

    assert client.delete(f"/businesses/me/client-segments/{segment['id']}", headers=h).status_code == 204
    assert [item["name"] for item in client.get("/businesses/me/client-segments", headers=h).json()] == ["Lost blondes"]


def test_filters_are_checked_like_the_list(client, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Checked")
    h = salon["headers"]
    for bad in ({"segment": "everyone"}, {"gender": "robot"}, {"owner_id": 5}, {"q": "x" * 201}):
        response = client.post("/businesses/me/client-segments", json={"name": "Bad", "filters": bad}, headers=h)
        assert response.status_code == 422, (bad, response.text)
    other = _salon(client, make_user, headers_for, "Checkedother")
    foreign_field = client.post("/businesses/me/client-fields", json={"label": "Skin", "kind": "text"},
                                headers=other["headers"]).json()
    response = client.post("/businesses/me/client-segments", json={
        "name": "Foreign", "filters": {"field_id": foreign_field["id"]}}, headers=h)
    assert response.status_code == 404, response.text
    taken = client.post("/businesses/me/client-segments", json={"name": "Same", "filters": {}}, headers=h)
    assert taken.status_code == 201
    assert client.post("/businesses/me/client-segments", json={"name": "same", "filters": {}},
                       headers=h).status_code == 409


def test_staff_read_the_salon_segments_counted_over_their_clients(client, db, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Segstaff")
    h = salon["headers"]
    mine = _client(client, salon, "Mine Blond", tags=["blonde"])
    _client(client, salon, "Other Blond", tags=["blonde"])
    segment = client.post("/businesses/me/client-segments", json={"name": "Blondes", "filters": {"tag": "blonde"}},
                          headers=h).json()
    employee = client.post("/employees/create-with-user", json={"full_name": "Seg Staff", "email": "segstaff.e@example.com"},
                           headers=h).json()
    client.put(f"/employees/{employee['id']}", json={"permissions": {"assigned_client_ids": [mine]}}, headers=h)
    staff = headers_for(db.get(User, employee["employee_user_id"]))

    assert [(item["name"], item["clients"]) for item in
            client.get("/businesses/me/client-segments", headers=staff).json()] == [("Blondes", 1)]
    assert client.post("/businesses/me/client-segments", json={"name": "Mine", "filters": {}},
                       headers=staff).status_code == 403
    assert client.put(f"/businesses/me/client-segments/{segment['id']}", json={"name": "X", "filters": {}},
                      headers=staff).status_code == 403
    assert client.delete(f"/businesses/me/client-segments/{segment['id']}", headers=staff).status_code == 403


def test_another_salon_cannot_see_or_touch_a_segment(client, make_user, headers_for):
    first = _salon(client, make_user, headers_for, "Segfirst")
    other = _salon(client, make_user, headers_for, "Segother")
    segment = client.post("/businesses/me/client-segments", json={"name": "Secret", "filters": {}},
                          headers=first["headers"]).json()
    assert client.get("/businesses/me/client-segments", headers=other["headers"]).json() == []
    path = f"/businesses/me/client-segments/{segment['id']}"
    assert client.put(path, json={"name": "Mine", "filters": {}}, headers=other["headers"]).status_code == 404
    assert client.delete(path, headers=other["headers"]).status_code == 404
    assert [item["name"] for item in client.get("/businesses/me/client-segments", headers=first["headers"]).json()] \
        == ["Secret"]
