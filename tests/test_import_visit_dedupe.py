"""Import (W38): loading visit history again does not double the visits.

Altegio sends at most 5,000 appointments per export, so a salon uploads its history in pieces,
often overlapping. The same file twice is refused at upload; a different file with the same
visits must not create them again. A visit is the same when the client already has one with
the same start in this salon (in the CRM or a row above in the file).
"""
from app.api.core.clock import utcnow
from app.db.models.client import Client
from app.db.models.visit import Visit
from tests.tenant_world import build_tenant
from tests.test_imports import _confirm, _csv, _prepare


def _row(name, phone, when, price="700"):
    return [name, phone, "", "", "", "", when, "Cut", "", price, "completed", "cash"]


def _items(client, world, batch):
    listed = client.get(f"/businesses/me/imports/{batch['id']}/rows", headers=world["headers"])
    assert listed.status_code == 200, listed.text
    return {item["row_number"]: item for item in listed.json()["items"]}


def _import(client, world, rows, policy="update"):
    batch = _prepare(client, world["headers"], _csv(rows), policy=policy)
    assert batch["error_count"] == 0, _items(client, world, batch)
    previewed = _items(client, world, batch)
    confirmed = _confirm(client, world["headers"], batch)
    assert confirmed.status_code == 200, confirmed.text
    return previewed, _items(client, world, batch)


def _visits_of(db, phone):
    db.expire_all()
    person = db.query(Client).filter(Client.contact_phone == phone).one()
    return db.query(Visit).filter(Visit.client_id == person.id, Visit.deleted_at.is_(None)).order_by(Visit.date_start).all()


def test_an_overlapping_export_adds_only_the_new_visits(client, db, make_user, headers_for):
    world = build_tenant(client, make_user, headers_for, "Alpha", "+42070091")
    phone = "+420777100501"
    _import(client, world, [_row("Repeat Person", phone, "2026-02-01 10:00"),
                            _row("Repeat Person", phone, "2026-03-01 10:00", "800")])
    first = _visits_of(db, phone)
    assert len(first) == 2

    previewed, done = _import(client, world, [_row("Repeat Person", phone, "2026-03-01 10:00", "800"),
                                              _row("Repeat Person", phone, "2026-04-01 10:00", "900")])
    assert previewed[2]["visit"]["exists"] is True and previewed[3]["visit"]["exists"] is False
    visits = _visits_of(db, phone)
    assert [float(v.price) for v in visits] == [700, 800, 900]
    # the row points at the visit that was already there; the report says so too
    assert done[2]["status"] == "imported" and done[2]["visit_id"] == first[1].id
    assert done[2]["visit"]["exists"] is True and done[3]["visit"]["exists"] is False


def test_the_same_visit_twice_in_one_file_comes_in_once(client, db, make_user, headers_for):
    world = build_tenant(client, make_user, headers_for, "Alpha", "+42070092")
    phone = "+420777100502"
    previewed, _done = _import(client, world, [_row("Twice Person", phone, "2026-02-01 10:00"),
                                               _row("Twice Person", phone, "2026-02-01 10:00")])
    assert previewed[2]["visit"]["exists"] is False and previewed[3]["visit"]["exists"] is True
    assert len(_visits_of(db, phone)) == 1


def test_a_deleted_visit_does_not_stop_the_import(client, db, make_user, headers_for):
    world = build_tenant(client, make_user, headers_for, "Alpha", "+42070093")
    phone = "+420777100503"
    _import(client, world, [_row("Gone Person", phone, "2026-02-01 10:00")])
    visit = _visits_of(db, phone)[0]
    visit.deleted_at = utcnow()
    db.commit()

    previewed, _done = _import(client, world, [_row("Gone Person", phone, "2026-02-01 10:00"),
                                               _row("Gone Person", phone, "2026-05-01 10:00")])
    assert previewed[2]["visit"]["exists"] is False
    assert len(_visits_of(db, phone)) == 2
