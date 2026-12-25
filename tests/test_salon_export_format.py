"""W43 (23.12): the salon export says what is inside (zhaloby-crm.md, anti-list 6: "the format is described").

README.txt explains the encoding, dates, money, JSON cells, files and what is left out; tables.json lists every
table with its columns, their types and the number of rows, so a script can read the archive without guessing.
"""
import io
import json
import zipfile

import pytest

from tests.tenant_world import build_tenant


@pytest.fixture
def archive(client, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Fmta", "+420793")
    r = client.get("/businesses/me/export", headers=a["headers"])
    assert r.status_code == 200, r.text
    return zipfile.ZipFile(io.BytesIO(r.content))


def test_readme_explains_the_format(archive):
    readme = archive.read("README.txt").decode("utf-8")
    for fact in ("UTF-8", "ISO 8601", "UTC", "tables.json", "files/", "password"):
        assert fact in readme, fact
    assert "Formát" in readme   # the Czech half for the salons it is made for


def test_tables_json_matches_the_csv_files(archive):
    manifest = json.loads(archive.read("tables.json"))
    csvs = {name[:-4] for name in archive.namelist() if name.endswith(".csv")}
    assert set(manifest["tables"]) == csvs
    visits = manifest["tables"]["visits"]
    header = archive.read("visits.csv").decode("utf-8-sig").splitlines()[0].split(",")
    assert [column["name"] for column in visits["columns"]] == header
    assert visits["rows"] == 1
    assert {"name": "date_start", "type": "datetime"} in visits["columns"]
    assert manifest["format_version"] == 1 and manifest["business_id"]
    clients = manifest["tables"]["clients"]
    assert not [c for c in clients["columns"] if "password" in c["name"] or "token" in c["name"]]
