"""One visit's history: staff edits from the journal, client and system steps from visit events."""
from datetime import datetime, timedelta

from app.api.core.clock import utcnow
from app.db.models.user import User
from app.db.models.visit import Visit
from app.db.models.visit_event import VisitEvent
from tests.tenant_world import build_tenant


def _history(client, visit_id, headers):
    return client.get(f"/businesses/me/audit/visits/{visit_id}", headers=headers)


def _start(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def test_owner_sees_who_changed_the_visit_and_from_where(client, db, make_user, headers_for):
    world = build_tenant(client, make_user, headers_for, "Hist", "+42070081")
    visit = world["visit"]
    start = _start(visit["date_start"]) + timedelta(hours=2)
    moved = client.put(f"/visits/{visit['id']}", json={
        "date_start": start.isoformat(), "date_end": (start + timedelta(hours=1)).isoformat(),
    }, headers=world["headers"])
    assert moved.status_code == 200, moved.text
    db.add(VisitEvent(business_id=world["business"]["id"], visit_id=visit["id"], event_type="cancelled",
                      actor="client", event_key=f"test:history:{visit['id']}:cancelled",
                      created_at=utcnow() + timedelta(minutes=1)))
    db.commit()

    response = _history(client, visit["id"], world["headers"])
    assert response.status_code == 200, response.text
    items = response.json()
    assert [item["action"] for item in items] == ["visit.cancelled", "visit.moved", "visit.created"]
    cancelled, move, created = items
    assert cancelled["source"] == "client"
    assert cancelled["actor_name"] is None
    assert move["source"] == "staff"
    assert move["actor_name"] == "Hist Owner"
    assert move["actor_role"] == "business_owner"
    assert move["changes"]["date_start"]
    assert created["source"] == "staff"
    assert "Hist visit note" not in response.text
    assert "Hist Klientka" not in response.text


def test_online_booking_without_a_journal_row_still_starts_the_history(client, db, make_user, headers_for):
    world = build_tenant(client, make_user, headers_for, "Online", "+42070082")
    when = utcnow().replace(microsecond=0) + timedelta(days=3)
    booked = Visit(client_id=world["client"]["id"], specialist_id=world["owner"].id,
                   business_id=world["business"]["id"], date_start=when, date_end=when + timedelta(hours=1),
                   status="planned", source="online", created_at=when - timedelta(days=2))
    db.add(booked)
    db.commit()

    response = _history(client, booked.id, world["headers"])
    assert response.status_code == 200, response.text
    assert response.json() == [{
        "at": (when - timedelta(days=2)).isoformat() + "Z", "source": "client", "action": "visit.created",
        "actor_name": None, "actor_role": None, "changes": None, "via": "online",
    }]


def test_history_stays_inside_the_salon_and_the_journal_rights(client, db, make_user, headers_for):
    alpha = build_tenant(client, make_user, headers_for, "Halpha", "+42070083")
    beta = build_tenant(client, make_user, headers_for, "Hbeta", "+42070084")
    visit_id = alpha["visit"]["id"]

    assert _history(client, visit_id, beta["headers"]).status_code == 404
    assert _history(client, 10_000_000, alpha["headers"]).status_code == 404
    staff = db.get(User, alpha["employee_user_id"])
    assert _history(client, visit_id, headers_for(staff)).status_code == 403
