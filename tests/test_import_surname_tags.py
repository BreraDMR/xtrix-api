"""Import (W37): a surname column and client categories as tags.

Altegio keeps the client's name and surname apart and has categories (API model: name, surname,
categories); Fresha and most other exports give "First name" / "Last name". Xtrix's own client
export writes the tags as a "Tags" column joined by commas.
"""
from app.db.models.client import Client
from app.db.models.client_business_relation import ClientBusinessRelation
from tests.tenant_world import build_tenant
from tests.test_imports import _confirm, _csv, _prepare, _upload

HEADERS = ["First name", "Last name", "Phone", "Tags"]


def _tags(db, world, full_name):
    client = db.query(Client).filter(Client.full_name == full_name).one()
    relation = db.query(ClientBusinessRelation).filter(
        ClientBusinessRelation.client_id == client.id,
        ClientBusinessRelation.business_id == world["business"]["id"]).one()
    return relation.tags


def _run(client, world, rows, policy="skip", headers=HEADERS):
    batch = _prepare(client, world["headers"], _csv(rows, headers), policy=policy)
    assert batch["error_count"] == 0, client.get(f"/businesses/me/imports/{batch['id']}/rows",
                                                 headers=world["headers"]).json()
    confirmed = _confirm(client, world["headers"], batch)
    assert confirmed.status_code == 200, confirmed.text
    return batch


def test_name_surname_and_tag_columns_are_recognised(client, make_user, headers_for):
    world = build_tenant(client, make_user, headers_for, "Alpha", "+42070081")
    for headers, expected in (
        (HEADERS, {"full_name": "First name", "last_name": "Last name", "phone": "Phone", "client_tags": "Tags"}),
        (["Name", "Surname", "Phone", "Categories"],
         {"full_name": "Name", "last_name": "Surname", "phone": "Phone", "client_tags": "Categories"}),
        (["Jméno", "Příjmení", "Telefon", "Štítky"],
         {"full_name": "Jméno", "last_name": "Příjmení", "phone": "Telefon", "client_tags": "Štítky"}),
    ):
        uploaded = _upload(client, world["headers"], _csv([["Eva", "Malá", "+420777100401", ""]], headers))
        assert uploaded.status_code == 200, uploaded.text
        assert uploaded.json()["suggested_mapping"] == expected, headers


def test_the_surname_is_added_to_the_name_once(client, db, make_user, headers_for):
    world = build_tenant(client, make_user, headers_for, "Alpha", "+42070082")
    _run(client, world, [
        ["Jana", "Nováková", "+420777100411", ""],
        # a file whose name column already holds the whole name
        ["Petr Svoboda", "Svoboda", "+420777100412", ""],
        ["", "Dvořák", "+420777100413", ""],
        ["Lea", "", "+420777100414", ""],
    ])
    db.expire_all()
    names = {c.contact_phone: c.full_name for c in db.query(Client).filter(Client.contact_phone.like("+42077710041%"))}
    assert names == {"+420777100411": "Jana Nováková", "+420777100412": "Petr Svoboda",
                     "+420777100413": "Dvořák", "+420777100414": "Lea"}


def test_tags_are_added_to_the_card_without_losing_the_old_ones(client, db, make_user, headers_for):
    world = build_tenant(client, make_user, headers_for, "Alpha", "+42070083")
    _run(client, world, [["Jana", "Nováková", "+420777100421", "VIP, Barvení; vip"],
                         ["Petr", "Svoboda", "+420777100422", ""]])
    db.expire_all()
    assert _tags(db, world, "Jana Nováková") == ["VIP", "Barvení"]
    assert not _tags(db, world, "Petr Svoboda")

    jana = db.query(Client).filter(Client.full_name == "Jana Nováková").one()
    relation = db.query(ClientBusinessRelation).filter(ClientBusinessRelation.client_id == jana.id).one()
    relation.tags = ["VIP", "Barvení", "Ruční"]
    db.commit()

    # the next export: "skip" leaves the card alone, "update" adds what is new
    _run(client, world, [["Jana", "Nováková", "+420777100421", "Nová"], ["Iva", "Malá", "+420777100423", ""]])
    db.expire_all()
    assert _tags(db, world, "Jana Nováková") == ["VIP", "Barvení", "Ruční"]
    _run(client, world, [["Jana", "Nováková", "+420777100421", "nová|vip"], ["Ola", "Nová", "+420777100424", ""]],
         policy="update")
    db.expire_all()
    assert _tags(db, world, "Jana Nováková") == ["VIP", "Barvení", "Ruční", "nová"]


def test_bad_tags_are_row_errors(client, make_user, headers_for):
    world = build_tenant(client, make_user, headers_for, "Alpha", "+42070084")
    rows = [
        ["Long", "Tag", "+420777100431", "x" * 41],
        ["Many", "Tags", "+420777100432", ",".join(f"t{n}" for n in range(21))],
        ["Html", "Tag", "+420777100433", "<b>VIP</b>"],
        ["Fine", "Tags", "+420777100434", " , VIP ,, "],
    ]
    batch = _prepare(client, world["headers"], _csv(rows, HEADERS))
    items = client.get(f"/businesses/me/imports/{batch['id']}/rows", headers=world["headers"]).json()["items"]
    by_row = {item["row_number"]: (item["error_code"], item["error_detail"]) for item in items}
    assert by_row[2] == ("too_long", "client_tags")
    assert by_row[3] == ("too_many_tags", "client_tags")
    assert by_row[4] == ("invalid_tag", "client_tags")
    assert by_row[5] == (None, None)
    fine = next(item for item in items if item["row_number"] == 5)
    assert fine["client"]["full_name"] == "Fine Tags" and fine["client"]["tags"] == ["VIP"]
