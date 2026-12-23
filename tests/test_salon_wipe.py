"""R16: a salon that left loses its people's personal data - since 23.12 only when its owner asks in writing.

Decision 23.12: after 90 days the salon is archived, not erased; nothing in the schedule destroys data. An erasure
is run by hand (scripts/erase_salon.py) and forgets the clients the way R15 does for one client (cards anonymised
unless another salon serves them too), removes chats with leads, questionnaires and the files; visits and money
stay (finance is kept 10 years). The salon export carries the files too.
"""
import io
import zipfile
from datetime import timedelta

import pytest
from sqlalchemy import text

from app.api.core import salon_exit
from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.db.models.business import Business
from app.db.models.client import Client
from app.db.models.client_note import ClientNote
from app.db.models.conversation import Conversation
from app.db.models.visit import Visit
from app.db.models.visit_work import VisitPhoto
from tests.tenant_world import build_tenant


@pytest.fixture
def world(client, make_user, headers_for, db, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "files_dir", str(tmp_path))
    a = build_tenant(client, make_user, headers_for, "Wpa", "+420795")
    b = build_tenant(client, make_user, headers_for, "Wpb", "+420796")
    for tenant in (a, b):
        bid, cid, vid = tenant["business"]["id"], tenant["client"]["id"], tenant["visit"]["id"]
        db.add(ClientNote(client_id=cid, business_id=bid, body="private note"))
        key = f"visit-work/{bid}/{vid}/after.jpg"
        (tmp_path / key).parent.mkdir(parents=True)
        (tmp_path / key).write_bytes(b"\xff\xd8\xff after")
        db.add(VisitPhoto(business_id=bid, visit_id=vid, client_id=cid, kind="after", storage_key=key,
                          original_filename="after.jpg", content_type="image/jpeg", size_bytes=9))
        # a lead: somebody wrote to the salon and never became a client
        db.add(Conversation(business_id=bid, channel="telegram", external_chat_id="999", title="Lead Olga",
                            last_text="Hi", last_message_at=utcnow(), unread=1))
        tenant["photo_path"] = tmp_path / key
    db.commit()
    return a, b


def test_the_salon_export_carries_the_files(client, world):
    a, _ = world
    archive = zipfile.ZipFile(io.BytesIO(client.get("/businesses/me/export", headers=a["headers"]).content))
    assert archive.read(f"files/visit_photos/{a['visit']['id']}-after.jpg") == b"\xff\xd8\xff after"


def test_the_job_archives_the_salon_and_keeps_everything(client, world, db):
    a, _ = world
    bid = a["business"]["id"]
    assert client.post("/businesses/me/deletion", json={"confirm_name": "Wpa Salon"},
                       headers=a["headers"]).status_code == 200
    assert salon_exit.run(db, utcnow() + timedelta(days=91)) == 1
    db.expire_all()
    assert db.get(Business, bid).deleted_at is not None
    assert db.get(Client, a["client"]["id"]).full_name == "Wpa Klientka"
    assert db.query(ClientNote).filter_by(business_id=bid).count() == 1
    assert db.query(VisitPhoto).filter_by(business_id=bid).count() == 1
    assert db.query(Conversation).filter_by(business_id=bid).count() == 1
    assert a["photo_path"].exists()


@pytest.mark.parametrize("archived", [False, True])
def test_an_erasure_on_request_forgets_the_people_and_keeps_the_money(client, world, db, archived):
    a, b = world
    bid, cid = a["business"]["id"], a["client"]["id"]
    if archived:
        client.post("/businesses/me/deletion", json={"confirm_name": "Wpa Salon"}, headers=a["headers"])
        assert salon_exit.run(db, utcnow() + timedelta(days=91)) == 1
    with pytest.raises(ValueError):
        salon_exit.erase_now(db, bid, "Wpb Salon")
    assert db.get(Client, cid).full_name == "Wpa Klientka"
    assert salon_exit.erase_now(db, bid, "Wpa Salon") == 1
    db.expire_all()
    assert db.get(Business, bid).deleted_at is not None
    person = db.get(Client, cid)
    assert person.full_name == "Deleted client" and person.contact_phone is None
    twins = db.execute(text("SELECT full_name FROM clients c JOIN client_business_relations r ON r.client_id = c.id "
                            "WHERE r.business_id = :b"), {"b": bid}).scalars().all()
    assert twins and set(twins) == {"Deleted client"}
    assert db.query(ClientNote).filter_by(business_id=bid).count() == 0
    assert db.query(VisitPhoto).filter_by(business_id=bid).count() == 0
    assert db.query(Conversation).filter_by(business_id=bid).count() == 0
    assert not a["photo_path"].exists()
    visit = db.get(Visit, a["visit"]["id"])
    assert float(visit.price) == 500 and visit.note is None
    # the other salon is untouched
    assert db.get(Client, b["client"]["id"]).full_name == "Wpb Klientka"
    assert db.query(ClientNote).filter_by(business_id=b["business"]["id"]).count() == 1
    assert db.query(Conversation).filter_by(business_id=b["business"]["id"]).count() == 1
    assert b["photo_path"].exists()


def test_an_admin_deleted_salon_is_not_wiped_by_the_job(client, world, db):
    a, _ = world
    business = db.get(Business, a["business"]["id"])
    business.deleted_at = utcnow()
    db.commit()
    assert salon_exit.run(db, utcnow() + timedelta(days=91)) == 0
    db.expire_all()
    assert db.get(Client, a["client"]["id"]).full_name == "Wpa Klientka"
    assert a["photo_path"].exists()
