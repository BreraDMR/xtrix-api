"""R9 (22.12): the formula and before/after photos of a visit, and their history on the client card.

A visit has one "formula / mix" text and up to 10 photos marked before or after. Files go through the api into
the files folder (B3), are checked by their bytes and given out only after the visit access check. Anyone who may
see the visit sees its record; the owner, an admin, the visit's master or staff allowed to edit clients change it.
Another salon gets 404.
"""
import io
from datetime import timedelta

import pytest

from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.db.models.user import User
from app.db.models.visit import Visit
from tests.tenant_world import build_tenant

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64


@pytest.fixture
def world(client, make_user, headers_for, db, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "files_dir", str(tmp_path))
    a = build_tenant(client, make_user, headers_for, "Worka", "+420761")
    b = build_tenant(client, make_user, headers_for, "Workb", "+420762")
    for t in (a, b):
        t["emp_headers"] = headers_for(db.get(User, t["employee_user_id"]))
        start = (utcnow() - timedelta(days=2)).replace(minute=0, second=0, microsecond=0)
        visit = Visit(client_id=t["client"]["id"], specialist_id=t["owner"].id, business_id=t["business"]["id"],
                      date_start=start, date_end=start + timedelta(hours=1), price=100, status="completed",
                      currency_snapshot="EUR")
        db.add(visit)
        db.commit()
        t["visit_id"] = visit.id
    a["tmp"] = tmp_path
    return a, b


def _photo(client, headers, visit_id, kind="before", content=PNG, name="before.png", ctype="image/png"):
    return client.post(f"/visits/{visit_id}/work/photos", params={"kind": kind}, headers=headers,
                       files={"file": (name, io.BytesIO(content), ctype)})


def test_a_visit_keeps_its_formula_and_photos(client, world):
    a, _ = world
    url = f"/visits/{a['visit_id']}/work"
    empty = client.get(url, headers=a["headers"])
    assert empty.status_code == 200 and empty.json()["formula"] is None and empty.json()["photos"] == []
    saved = client.put(url, json={"formula": "7.1 + 6% 30 ml, 35 min"}, headers=a["headers"])
    assert saved.status_code == 200, saved.text
    assert saved.json()["formula"] == "7.1 + 6% 30 ml, 35 min" and saved.json()["updated_by_name"]
    before = _photo(client, a["headers"], a["visit_id"])
    after = _photo(client, a["headers"], a["visit_id"], kind="after", content=JPEG, name="after.jpg", ctype="image/jpeg")
    assert before.status_code == 201 and after.status_code == 201, (before.text, after.text)
    work = client.get(url, headers=a["headers"]).json()
    assert [(p["kind"], p["content_type"]) for p in work["photos"]] == [("before", "image/png"), ("after", "image/jpeg")]
    file = client.get(work["photos"][0]["url"], headers=a["headers"])
    assert file.status_code == 200 and file.content == PNG


def test_the_client_card_lists_the_history(client, db, world):
    a, _ = world
    client.put(f"/visits/{a['visit_id']}/work", json={"formula": "Mix A"}, headers=a["headers"])
    _photo(client, a["headers"], a["visit_id"])
    history = client.get(f"/clients/{a['client']['id']}/work", headers=a["headers"])
    assert history.status_code == 200, history.text
    rows = history.json()
    assert [(r["visit_id"], r["formula"], len(r["photos"])) for r in rows] == [(a["visit_id"], "Mix A", 1)]


def test_bytes_must_be_an_image_and_photos_are_limited(client, world):
    a, _ = world
    fake = _photo(client, a["headers"], a["visit_id"], content=b"%PDF-1.4 not an image", name="x.png")
    assert fake.status_code == 422
    assert _photo(client, a["headers"], a["visit_id"], kind="during").status_code == 422
    for _ in range(10):
        assert _photo(client, a["headers"], a["visit_id"]).status_code == 201
    assert _photo(client, a["headers"], a["visit_id"]).status_code == 409


def test_deleting_a_photo_removes_the_file(client, world):
    a, _ = world
    photo = _photo(client, a["headers"], a["visit_id"]).json()
    stored = [p for p in a["tmp"].rglob("*") if p.is_file()]
    assert len(stored) == 1
    assert client.delete(f"/visits/{a['visit_id']}/work/photos/{photo['id']}", headers=a["headers"]).status_code == 204
    assert [p for p in a["tmp"].rglob("*") if p.is_file()] == []
    assert client.get(photo["url"], headers=a["headers"]).status_code == 404


def test_other_salons_and_roles(client, db, world):
    a, b = world
    client.put(f"/visits/{a['visit_id']}/work", json={"formula": "secret"}, headers=a["headers"])
    photo = _photo(client, a["headers"], a["visit_id"]).json()
    assert client.get(f"/visits/{a['visit_id']}/work", headers=b["headers"]).status_code in (403, 404)
    assert client.get(photo["url"], headers=b["headers"]).status_code in (403, 404)
    assert client.put(f"/visits/{a['visit_id']}/work", json={"formula": "x"}, headers=b["headers"]).status_code in (403, 404)
    assert client.get(f"/clients/{a['client']['id']}/work", headers=b["headers"]).status_code in (403, 404)
    # staff who may see the visit read it; without the right to edit clients and not their visit, no changes
    from app.db.models.employee import Employee
    staff = db.query(Employee).filter(Employee.employee_user_id == a["employee_user_id"]).one()
    staff.permissions = {**(staff.permissions or {}), "can_edit_clients": False}
    db.commit()
    seen = client.get(f"/visits/{a['visit_id']}/work", headers=a["emp_headers"])
    if seen.status_code == 200:
        assert seen.json()["formula"] == "secret"
        assert client.put(f"/visits/{a['visit_id']}/work", json={"formula": "x"},
                          headers=a["emp_headers"]).status_code == 403


def test_formula_is_bounded(client, world):
    a, _ = world
    r = client.put(f"/visits/{a['visit_id']}/work", json={"formula": "x" * 5001}, headers=a["headers"])
    assert r.status_code == 422
