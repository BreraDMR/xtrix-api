"""R15: a client asks the salon for their data, or to be forgotten (GDPR art. 15, 17, 20).

The owner downloads everything this salon keeps about one client in one zip (tables as CSV, work photos as
files) and can erase the client after typing their name. Erasure removes what is personal - notes, fields,
chats, formulas and photos (files too), consents, reviews, tasks - and anonymises the card; visits, payments and
loyalty stay as financial records without a name (decision 22.11: finance is kept 10 years). A client the
owner's other salon also serves keeps their card there; only this salon's part goes.
"""
import csv
import io
import zipfile

import pytest
from sqlalchemy import text

from app.api.core.config import settings
from app.api.core.clock import utcnow
from app.db.models.client import Client
from app.db.models.client_note import ClientNote
from app.db.models.conversation import Conversation, ConversationMessage
from app.db.models.user import User
from app.db.models.visit import Visit
from app.db.models.visit_work import VisitPhoto, VisitWorkRecord
from tests.tenant_world import build_tenant


@pytest.fixture
def world(client, make_user, headers_for, db, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "files_dir", str(tmp_path))
    a = build_tenant(client, make_user, headers_for, "Era", "+420793")
    b = build_tenant(client, make_user, headers_for, "Erb", "+420794")
    business_id, client_id, visit_id = a["business"]["id"], a["client"]["id"], a["visit"]["id"]
    db.add(ClientNote(client_id=client_id, business_id=business_id, body="Era allergic to latex"))
    db.add(VisitWorkRecord(business_id=business_id, visit_id=visit_id, client_id=client_id, formula="Era 7/1 + 6%"))
    key = f"visit-work/{business_id}/{visit_id}/before.jpg"
    (tmp_path / key).parent.mkdir(parents=True)
    (tmp_path / key).write_bytes(b"\xff\xd8\xff photo")
    db.add(VisitPhoto(business_id=business_id, visit_id=visit_id, client_id=client_id, kind="before", storage_key=key,
                      original_filename="before.jpg", content_type="image/jpeg", size_bytes=10))
    chat = Conversation(business_id=business_id, client_id=client_id, channel="telegram", external_chat_id="777",
                        title="Era chat", last_text="See you", last_message_at=utcnow(), unread=0)
    db.add(chat)
    db.flush()
    db.add(ConversationMessage(conversation_id=chat.id, direction="in", text="Era wrote this", status="received"))
    db.commit()
    a["photo_path"] = tmp_path / key
    return a, b


def _rows(archive: zipfile.ZipFile, name: str) -> list[dict]:
    return list(csv.DictReader(io.StringIO(archive.read(name).decode("utf-8-sig"))))


def test_the_owner_downloads_one_clients_data(client, world, headers_for, db):
    a, b = world
    cid = a["client"]["id"]
    r = client.get(f"/clients/{cid}/personal-data", headers=a["headers"])
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/zip"
    archive = zipfile.ZipFile(io.BytesIO(r.content))
    names = set(archive.namelist())
    assert [row["full_name"] for row in _rows(archive, "clients.csv")] == ["Era Klientka"]
    assert [row["note"] for row in _rows(archive, "visits.csv")] == ["Era visit note"]
    assert [row["body"] for row in _rows(archive, "client_notes.csv")] == ["Era allergic to latex"]
    assert [row["formula"] for row in _rows(archive, "visit_work_records.csv")] == ["Era 7/1 + 6%"]
    assert [row["text"] for row in _rows(archive, "conversation_messages.csv")] == ["Era wrote this"]
    assert "Era latex" in archive.read("client_field_values.csv").decode()
    assert archive.read(f"files/visit_photos/{a['visit']['id']}-before.jpg") == b"\xff\xd8\xff photo"
    # nothing of other clients or salons, no secrets
    everything = "".join(archive.read(name).decode("utf-8", "replace") for name in names if name.endswith(".csv"))
    assert "Era Twin" not in everything and "Erb" not in everything
    assert "access_password" not in archive.read("clients.csv").decode()
    # another salon's client is not ours to export; staff do not take client data out
    assert client.get(f"/clients/{b['client']['id']}/personal-data", headers=a["headers"]).status_code == 404
    staff = headers_for(db.get(User, a["employee_user_id"]))
    assert client.get(f"/clients/{cid}/personal-data", headers=staff).status_code == 403


def test_erasure_needs_the_clients_name(client, world):
    a, _ = world
    r = client.post(f"/clients/{a['client']['id']}/erase", headers=a["headers"], json={"confirm_name": "Somebody"})
    assert r.status_code == 409
    assert r.json()["error"]["detail"]["code"] == "client_erase_name_mismatch"


def test_erasure_forgets_the_person_and_keeps_the_money(client, world, db):
    a, b = world
    cid, vid, bid = a["client"]["id"], a["visit"]["id"], a["business"]["id"]
    r = client.post(f"/clients/{cid}/erase", headers=a["headers"], json={"confirm_name": " era klientka "})
    assert r.status_code == 200, r.text
    assert r.json() == {"client_id": cid, "anonymised": True, "files_removed": 1}

    db.expire_all()
    person = db.get(Client, cid)
    assert person.full_name == "Deleted client" and person.contact_phone is None and person.contact_email is None
    assert person.deleted_at is not None
    visit = db.get(Visit, vid)
    assert visit.client_id == cid and float(visit.price) == 500 and visit.note is None
    assert db.query(ClientNote).filter_by(client_id=cid).count() == 0
    assert db.query(VisitWorkRecord).filter_by(client_id=cid).count() == 0
    assert db.query(VisitPhoto).filter_by(client_id=cid).count() == 0
    assert db.query(Conversation).filter_by(business_id=bid).count() == 0
    assert db.execute(text("SELECT count(*) FROM client_field_values WHERE client_id = :c"), {"c": cid}).scalar() == 0
    assert db.execute(text("SELECT notes FROM product_usages WHERE client_id = :c"), {"c": cid}).scalar() is None
    assert not a["photo_path"].exists()
    # the other salon is untouched
    assert db.get(Client, b["client"]["id"]).full_name == "Erb Klientka"
    # the list no longer shows the person; asking again is a 404
    listed = client.get("/clients/", headers=a["headers"], params={"per_page": 100}).json()
    assert "Era Klientka" not in str(listed)
    assert client.post(f"/clients/{cid}/erase", headers=a["headers"],
                       json={"confirm_name": "Deleted client"}).status_code == 404


def test_a_client_shared_with_another_salon_keeps_the_card_there(client, world, db):
    a, b = world
    cid = a["client"]["id"]
    db.execute(text("INSERT INTO client_business_relations (client_id, business_id, loyalty_points, loyalty_cashback)"
                    " VALUES (:c, :b, 0, 0)"), {"c": cid, "b": b["business"]["id"]})
    db.commit()
    r = client.post(f"/clients/{cid}/erase", headers=a["headers"], json={"confirm_name": "Era Klientka"})
    assert r.status_code == 200, r.text
    assert r.json()["anonymised"] is False
    db.expire_all()
    assert db.get(Client, cid).full_name == "Era Klientka"
    assert db.query(ClientNote).filter_by(client_id=cid).count() == 0
    assert db.execute(text("SELECT count(*) FROM client_business_relations WHERE client_id = :c AND business_id = :b"),
                      {"c": cid, "b": a["business"]["id"]}).scalar() == 0
    assert client.get(f"/clients/{cid}", headers=a["headers"]).status_code in (403, 404)
    assert client.get(f"/clients/{cid}", headers=b["headers"]).status_code == 200
