"""The same file again after an import that left rows out.

A salon moving in loads its clients, then its visits. With "skip the row" for known people every visit of theirs is
left out, and the file could not be uploaded again: their history was stuck outside. Now the second upload opens the
finished import for the rows that did not come in; the ones that did stay as they are.
"""
import io

from openpyxl import Workbook

from app.db.models.visit import Visit
from tests.tenant_world import build_tenant
from tests.test_import_altegio import VISIT_HEADERS, _upload
from tests.test_imports import _confirm


def _visits_file(rows):
    workbook = Workbook()
    workbook.active.append(VISIT_HEADERS)
    for start, phone, name in rows:
        workbook.active.append([start, 11, phone, name, "Alpha Owner", 3600, 5, "Manikúra", 800, 0, None, 1, 1, 800])
    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()


# one person three times: the first row makes the card, the other two are "known" already
ROWS = [("04.01.2026 10:30", 420777100401, "Iva Častá"), ("04.02.2026 10:30", 420777100401, "Iva Častá"),
        ("04.03.2026 10:30", 420777100401, "Iva Častá")]


def _run(client, headers, body, policy):
    url = f"/businesses/me/imports/{body['id']}"
    assert client.put(f"{url}/mapping", json={"mapping": body["mapping"] or body["suggested_mapping"]},
                      headers=headers).status_code == 200
    preview = client.post(f"{url}/preview", json={"duplicate_policy": policy}, headers=headers)
    assert preview.status_code == 200, preview.text
    confirmed = _confirm(client, headers, preview.json())
    assert confirmed.status_code == 200, confirmed.text
    return preview.json(), client.get(url, headers=headers).json()


def test_the_skipped_history_comes_in_with_the_same_file(client, db, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070091")
    h, content = a["headers"], _visits_file(ROWS)
    imported = lambda: db.query(Visit).filter(Visit.business_id == a["business"]["id"], Visit.source == "import").count()  # noqa: E731
    first = _upload(client, h, content).json()
    _preview, done = _run(client, h, first, "skip")
    assert (done["created_count"], done["skipped_count"], imported()) == (1, 2, 1)

    again = _upload(client, h, content)
    assert again.status_code in (200, 201), again.text
    assert again.json()["id"] == first["id"]
    preview, done = _run(client, h, again.json(), "update")
    # the row that is in already is not offered again
    assert (preview["create_count"], preview["update_count"], preview["skip_count"]) == (0, 2, 0)
    assert done["status"] == "completed", client.get(f"/businesses/me/imports/{first['id']}/rows", headers=h).json()
    assert imported() == 3


def test_a_file_that_came_in_whole_is_still_refused(client, db, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070092")
    h, content = a["headers"], _visits_file(ROWS)
    _run(client, h, _upload(client, h, content).json(), "update")
    assert _upload(client, h, content).status_code == 409


def test_another_salon_does_not_reopen_it(client, db, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070093")
    b = build_tenant(client, make_user, headers_for, "Bravo", "+42070094")
    content = _visits_file(ROWS)
    first = _upload(client, a["headers"], content).json()
    _run(client, a["headers"], first, "skip")
    assert _upload(client, b["headers"], content).json()["id"] != first["id"]
