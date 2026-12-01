"""B7: scripts/seed_load_salon.py builds one load-test salon with the given size, twice without duplicating,
with fake contacts only and the salon flagged as a demo."""
import json
import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import func

from app.api.core.clock import utcnow
from app.api.core.permissions import get_business_client_ids

from app.db.models.business import Business
from app.db.models.client import Client
from app.db.models.employee import Employee
from app.db.models.service import Service
from app.db.models.user import User
from app.db.models.visit import Visit

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "seed_load_salon.py"
ARGS = ["--masters", "3", "--services", "4", "--per-day", "4", "--days", "2", "--clients", "6"]


def _run(*extra, password="Load!Owner-2026x"):
    env = dict(os.environ, LOAD_OWNER_PASSWORD=password)
    r = subprocess.run([sys.executable, str(SCRIPT), *ARGS, *extra], env=env, capture_output=True, text=True,
                       timeout=300, cwd=SCRIPT.parent.parent)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout)


def _counts(db, business_id):
    db.expire_all()
    return {
        "masters": db.query(func.count(Employee.id)).join(User, Employee.business_owner_id == User.id)
        .filter(User.business_id == business_id).scalar(),
        "services": db.query(func.count(Service.id)).join(User, Service.specialist_id == User.id)
        .filter(User.business_id == business_id).scalar(),
        "clients": len(get_business_client_ids(db, business_id) or ()),
        "visits": db.query(func.count(Visit.id)).filter(Visit.business_id == business_id).scalar(),
    }


def test_load_salon_has_the_asked_size_and_a_rerun_adds_nothing(client, db):
    first = _run()
    business_id = first["business_id"]
    counts = _counts(db, business_id)
    # visits: 4 a day over 2 days back, today and 2 days ahead
    assert counts == {"masters": 3, "services": 4, "clients": 6, "visits": 4 * 5}
    assert db.get(Business, business_id).is_demo is True

    second = _run()
    assert second["business_id"] == business_id
    assert _counts(db, business_id) == counts

    # the owner logs in with the given password; nobody else is flagged as a demo
    login = client.post("/users/login", json={"email": first["owner_email"], "password": "Load!Owner-2026x"})
    assert login.status_code == 200, login.text
    assert db.query(Business).filter(Business.is_demo.is_(True)).count() == 1


def test_load_salon_uses_fake_contacts_only_and_past_visits_are_done(db):
    business_id = _run()["business_id"]
    db.expire_all()
    client_ids = get_business_client_ids(db, business_id)
    emails = [e for (e,) in db.query(Client.contact_email).filter(Client.id.in_(client_ids))]
    emails += [e for (e,) in db.query(User.email).filter(User.business_id == business_id)]
    assert emails and all(e.endswith("@example.com") for e in emails)
    assert db.query(Client).filter(Client.id.in_(client_ids), Client.contact_phone.isnot(None)).count() == 0
    visits = db.query(Visit).filter(Visit.business_id == business_id).all()
    today = utcnow().date()
    assert {v.status for v in visits if v.date_start.date() < today} == {"completed"}
    assert {v.status for v in visits if v.date_start.date() >= today} == {"planned"}


def test_more_visits_a_day_spread_over_more_hours_not_on_top_of_each_other(db):
    business_id = _run("--per-day", "7")["business_id"]
    db.expire_all()
    starts = [(v.specialist_id, v.date_start) for v in db.query(Visit).filter(Visit.business_id == business_id)]
    assert len(starts) == len(set(starts))
