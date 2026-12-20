"""D2: the salon's client tags - colours, a filter in the list and the exports, bulk add/remove, rename and remove.

Tags stay where they were (the client card's list in client_business_relations.tags); the salon only adds a colour.
The salon-wide changes (colour, rename, remove) are owner-level like the salon's client fields; tagging many
clients at once needs the right to edit clients and only touches clients the user can see.
"""
from app.db.models.client_business_relation import ClientBusinessRelation
from app.db.models.user import User


def _salon(client, make_user, headers_for, name):
    owner = make_user("business_owner", full_name=f"{name} Owner", email=f"{name.lower()}.tags@example.com")
    headers = headers_for(owner)
    business = client.post("/businesses/", json={"name": f"{name} Salon", "business_type": "salon"}, headers=headers)
    assert business.status_code == 200, business.text
    clients = []
    for index in range(3):
        row = client.post("/clients/", json={"full_name": f"{name} Client{index}"}, headers=headers)
        assert row.status_code == 200, row.text
        clients.append(row.json()["id"])
    return {"headers": headers, "clients": clients, "business_id": business.json()["id"]}


def _tags(client, headers, client_id):
    return client.get(f"/clients/{client_id}/profile", headers=headers).json()["tags"]


def _staff(client, db, headers_for, salon, email, permissions):
    employee = client.post("/employees/create-with-user", json={"full_name": "Tag Staff", "email": email},
                           headers=salon["headers"])
    assert employee.status_code == 200, employee.text
    row = employee.json()
    client.put(f"/employees/{row['id']}", json={"permissions": permissions}, headers=salon["headers"])
    return headers_for(db.get(User, row["employee_user_id"]))


def test_tags_in_use_with_counts_and_colours(client, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Tagcount")
    h, (a, b, c) = salon["headers"], salon["clients"]
    client.put(f"/clients/{a}/profile", json={"tags": ["VIP", "morning"]}, headers=h)
    client.put(f"/clients/{b}/profile", json={"tags": ["vip"]}, headers=h)

    coloured = client.put("/businesses/me/client-tags", json={"name": "vip", "color": "amber"}, headers=h)
    assert coloured.status_code == 200, coloured.text
    assert coloured.json() == {"name": "VIP", "color": "amber", "clients": 2}

    listed = client.get("/businesses/me/client-tags", headers=h)
    assert listed.status_code == 200, listed.text
    assert listed.json() == [
        {"name": "morning", "color": None, "clients": 1},
        {"name": "VIP", "color": "amber", "clients": 2},
    ]
    # a colour for a tag nobody has yet keeps the tag in the list, ready to use
    client.put("/businesses/me/client-tags", json={"name": "new", "color": "blue"}, headers=h)
    assert {"name": "new", "color": "blue", "clients": 0} in client.get("/businesses/me/client-tags", headers=h).json()
    # no colour again
    cleared = client.put("/businesses/me/client-tags", json={"name": "VIP", "color": None}, headers=h)
    assert cleared.json()["color"] is None
    assert client.put("/businesses/me/client-tags", json={"name": "VIP", "color": "purple-ish"},
                      headers=h).status_code == 422


def test_filter_the_list_and_the_export_by_tag(client, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Tagfilter")
    h, (a, b, c) = salon["headers"], salon["clients"]
    client.put(f"/clients/{a}/profile", json={"tags": ["Blonde"]}, headers=h)
    client.put(f"/clients/{b}/profile", json={"tags": ["blonde", "vip"]}, headers=h)

    listed = client.get("/clients/", params={"tag": "BLONDE"}, headers=h)
    assert listed.status_code == 200, listed.text
    assert sorted(item["id"] for item in listed.json()["items"]) == [a, b]
    assert listed.json()["total"] == 2
    assert client.get("/clients/", params={"tag": "nobody"}, headers=h).json()["total"] == 0

    exported = client.get("/clients/export/csv", params={"tag": "vip"}, headers=h)
    assert exported.status_code == 200, exported.text
    assert "Tagfilter Client1" in exported.text and "Tagfilter Client0" not in exported.text


def test_tag_and_untag_many_clients_at_once(client, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Tagbulk")
    h, (a, b, c) = salon["headers"], salon["clients"]
    client.put(f"/clients/{a}/profile", json={"tags": ["old", "Keep"]}, headers=h)

    applied = client.post("/businesses/me/client-tags/apply",
                          json={"client_ids": [a, b], "add": ["Summer", "keep"], "remove": ["OLD"]}, headers=h)
    assert applied.status_code == 200, applied.text
    assert applied.json() == {"changed": 2}
    assert _tags(client, h, a) == ["Keep", "Summer"]
    assert _tags(client, h, b) == ["Summer", "keep"]
    assert _tags(client, h, c) == []

    # nothing to do for a client is not a change
    again = client.post("/businesses/me/client-tags/apply", json={"client_ids": [a], "add": ["summer"]}, headers=h)
    assert again.json() == {"changed": 0}
    assert client.post("/businesses/me/client-tags/apply", json={"client_ids": [a]}, headers=h).status_code == 422


def test_bulk_tagging_keeps_the_card_limit(client, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Taglimit")
    h, (a, b, _c) = salon["headers"], salon["clients"]
    client.put(f"/clients/{a}/profile", json={"tags": [f"t{n}" for n in range(20)]}, headers=h)
    response = client.post("/businesses/me/client-tags/apply", json={"client_ids": [a, b], "add": ["more"]}, headers=h)
    assert response.status_code == 422, response.text
    # all or nothing
    assert _tags(client, h, b) == []


def test_rename_and_remove_a_tag_across_the_salon(client, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Tagrename")
    h, (a, b, c) = salon["headers"], salon["clients"]
    client.put(f"/clients/{a}/profile", json={"tags": ["vip", "Gold"]}, headers=h)
    client.put(f"/clients/{b}/profile", json={"tags": ["VIP"]}, headers=h)
    client.put("/businesses/me/client-tags", json={"name": "vip", "color": "green"}, headers=h)

    renamed = client.post("/businesses/me/client-tags/rename", json={"name": "Vip", "new_name": "gold"}, headers=h)
    assert renamed.status_code == 200, renamed.text
    # merged into the existing spelling on a card that already had it, no duplicates
    assert _tags(client, h, a) == ["Gold"]
    assert _tags(client, h, b) == ["gold"]
    listed = {item["name"].casefold(): item for item in client.get("/businesses/me/client-tags", headers=h).json()}
    assert "vip" not in listed
    assert listed["gold"]["clients"] == 2 and listed["gold"]["color"] == "green"

    removed = client.post("/businesses/me/client-tags/remove", json={"name": "GOLD"}, headers=h)
    assert removed.status_code == 200, removed.text
    assert removed.json() == {"changed": 2}
    assert _tags(client, h, a) == [] and _tags(client, h, b) == []
    assert client.get("/businesses/me/client-tags", headers=h).json() == []


def test_another_salon_sees_and_changes_nothing(client, make_user, headers_for):
    first = _salon(client, make_user, headers_for, "Tagfirst")
    other = _salon(client, make_user, headers_for, "Tagother")
    a = first["clients"][0]
    client.put(f"/clients/{a}/profile", json={"tags": ["secret"]}, headers=first["headers"])
    client.put("/businesses/me/client-tags", json={"name": "secret", "color": "red"}, headers=first["headers"])

    assert client.get("/businesses/me/client-tags", headers=other["headers"]).json() == []
    assert client.get("/clients/", params={"tag": "secret"}, headers=other["headers"]).json()["total"] == 0
    assert client.post("/businesses/me/client-tags/apply", json={"client_ids": [a], "remove": ["secret"]},
                       headers=other["headers"]).status_code == 404
    client.post("/businesses/me/client-tags/rename", json={"name": "secret", "new_name": "open"}, headers=other["headers"])
    client.post("/businesses/me/client-tags/remove", json={"name": "secret"}, headers=other["headers"])
    assert _tags(client, first["headers"], a) == ["secret"]
    assert client.get("/businesses/me/client-tags", headers=first["headers"]).json() == [
        {"name": "secret", "color": "red", "clients": 1}]


def test_staff_tag_only_the_clients_they_see_and_leave_the_salon_settings_to_the_owner(
        client, make_user, headers_for, db):
    salon = _salon(client, make_user, headers_for, "Tagstaff")
    h, (a, b, _c) = salon["headers"], salon["clients"]
    client.put(f"/clients/{b}/profile", json={"tags": ["hidden-tag"]}, headers=h)
    staff = _staff(client, db, headers_for, salon, "tag.staff@example.com",
                   {"can_edit_clients": True, "assigned_client_ids": [a]})

    # counts only over the clients they see
    assert client.get("/businesses/me/client-tags", headers=staff).json() == []
    assert client.post("/businesses/me/client-tags/apply", json={"client_ids": [a], "add": ["mine"]},
                       headers=staff).json() == {"changed": 1}
    assert client.post("/businesses/me/client-tags/apply", json={"client_ids": [a, b], "add": ["x"]},
                       headers=staff).status_code == 404
    assert _tags(client, h, a) == ["mine"]
    for path, body in (("", {"name": "mine", "color": "red"}), ("/rename", {"name": "mine", "new_name": "x"}),
                       ("/remove", {"name": "mine"})):
        method = client.put if path == "" else client.post
        assert method(f"/businesses/me/client-tags{path}", json=body, headers=staff).status_code == 403, path

    readonly = _staff(client, db, headers_for, salon, "tag.readonly@example.com", {"can_edit_clients": False})
    assert client.post("/businesses/me/client-tags/apply", json={"client_ids": [a], "add": ["no"]},
                       headers=readonly).status_code == 403


def test_tag_colours_go_with_the_salon(db, client, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Tagrows")
    client.put("/businesses/me/client-tags", json={"name": "vip", "color": "pink"}, headers=salon["headers"])
    from app.db.models.client_tag import ClientTagColor
    rows = db.query(ClientTagColor).filter(ClientTagColor.business_id == salon["business_id"]).all()
    assert [(row.name, row.color) for row in rows] == [("vip", "pink")]
    assert db.query(ClientBusinessRelation).filter(ClientBusinessRelation.business_id == salon["business_id"]).count() == 3
