"""D4: bulk actions on a segment - a campaign to the segment and a tag for everyone in it.

Before sending the owner sees how many are in the segment, how many will get it and how many are left out because
they have no marketing consent or no email, and what it costs (email is free).
"""
from datetime import timedelta

from app.api.core import campaign_service
from app.api.core.clock import utcnow
from app.db.models.campaign import Campaign
from app.db.models.user import User
from app.db.models.visit import Visit
import pytest

from tests.tenant_world import build_tenant


@pytest.fixture
def world(client, make_user, headers_for, monkeypatch):
    from app.api.core.config import settings

    # as in test_campaigns: a configured (unreachable) mailbox, so notifications can be switched on
    monkeypatch.setattr(settings, "frontend_url", "http://localhost:3170")
    monkeypatch.setattr(settings, "smtp_host", "smtp.invalid")
    monkeypatch.setattr(settings, "smtp_from", "notifications@example.com")
    tenant = build_tenant(client, make_user, headers_for, "Delta", "+42070041")
    response = client.put("/businesses/me/notification-settings", json={
        "channel": "email", "is_enabled": True, "reminder_time": "10:00"}, headers=tenant["headers"])
    assert response.status_code == 200, response.text
    return tenant


def _client(client, world, name, email=None, tags=()):
    body = {"full_name": name}
    if email:
        body["contact_email"] = email
    row = client.post("/clients/", json=body, headers=world["headers"]).json()
    if tags:
        client.put(f"/clients/{row['id']}/profile", json={"tags": list(tags)}, headers=world["headers"])
    return row["id"]


def _consent(db, world, client_id):
    campaign_service.record_consent(db, business_id=world["business"]["id"], client_id=client_id, source="test")
    db.commit()


def _people(client, db, world):
    p = {
        "yes": _client(client, world, "Blond Yes", "blond.yes@example.com", tags=["blonde"]),
        "no_consent": _client(client, world, "Blond Noconsent", "blond.no@example.com", tags=["blonde"]),
        "no_email": _client(client, world, "Blond Noemail", tags=["blonde"]),
        "dark": _client(client, world, "Dark Yes", "dark.yes@example.com"),
    }
    for key in ("yes", "no_email", "dark"):
        _consent(db, world, p[key])
    return p


def test_campaign_to_a_segment_says_who_gets_it_and_who_is_left_out(client, db, world):
    p = _people(client, db, world)
    created = client.post("/businesses/me/campaigns", json={
        "name": "Blondes", "subject": "Hi {name}", "body": "New colour for you, {name}.",
        "segment_kind": "client_filters", "audience_filters": {"tag": "blonde"}}, headers=world["headers"])
    assert created.status_code in (200, 201), created.text
    campaign = created.json()
    assert campaign["segment_kind"] == "client_filters"
    assert campaign["audience_filters"] == {"tag": "blonde"}

    preview = client.get(f"/businesses/me/campaigns/{campaign['id']}/preview", headers=world["headers"])
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["segment_count"] == 3
    assert body["recipient_count"] == 1
    assert body["excluded_count"] == 2
    assert [item["client_id"] for item in body["recipients"]] == [p["yes"]]
    assert body["channel"] == "email" and body["estimated_cost"] == "0"

    confirmed = client.post(f"/businesses/me/campaigns/{campaign['id']}/confirm", json={
        "audience_hash": body["audience_hash"], "content_hash": body["content_hash"]}, headers=world["headers"])
    assert confirmed.status_code == 200, confirmed.text
    stored = db.get(Campaign, campaign["id"])
    db.refresh(stored)
    assert [item["client_id"] for item in stored.audience_snapshot] == [p["yes"]]


def test_a_ready_made_segment_can_be_the_audience(client, db, world):
    lost = _client(client, world, "Lost Lena", "lost.lena@example.com")
    _consent(db, world, lost)
    start = utcnow() - timedelta(days=100)
    db.add(Visit(client_id=lost, specialist_id=world["owner"].id, business_id=world["business"]["id"],
                 date_start=start, date_end=start + timedelta(minutes=30), price=10, status="completed"))
    db.commit()
    campaign = client.post("/businesses/me/campaigns", json={
        "name": "Lost", "subject": "Hi", "body": "Come back, {name}.", "segment_kind": "client_filters",
        "audience_filters": {"segment": "lost"}}, headers=world["headers"]).json()
    preview = client.get(f"/businesses/me/campaigns/{campaign['id']}/preview", headers=world["headers"]).json()
    assert [item["client_id"] for item in preview["recipients"]] == [lost]


def test_the_old_inactivity_audience_still_works_and_filters_are_checked(client, db, world):
    old = client.post("/businesses/me/campaigns", json={
        "name": "Old", "subject": "Hi", "body": "Hello {name}.", "segment_kind": "no_visits", "inactive_days": 60},
        headers=world["headers"])
    assert old.status_code in (200, 201), old.text
    preview = client.get(f"/businesses/me/campaigns/{old.json()['id']}/preview", headers=world["headers"]).json()
    assert preview["segment_count"] is None and preview["channel"] == "email"

    missing = client.post("/businesses/me/campaigns", json={
        "name": "X", "subject": "Hi", "body": "Hello.", "segment_kind": "client_filters"}, headers=world["headers"])
    assert missing.status_code == 422, missing.text
    bad = client.post("/businesses/me/campaigns", json={
        "name": "X", "subject": "Hi", "body": "Hello.", "segment_kind": "client_filters",
        "audience_filters": {"owner_id": 1}}, headers=world["headers"])
    assert bad.status_code == 422, bad.text


def test_tag_everyone_in_a_segment(client, db, world):
    p = _people(client, db, world)
    applied = client.post("/businesses/me/client-tags/apply", json={
        "filters": {"tag": "blonde"}, "add": ["autumn"]}, headers=world["headers"])
    assert applied.status_code == 200, applied.text
    assert applied.json() == {"changed": 3}
    tags = lambda cid: client.get(f"/clients/{cid}/profile", headers=world["headers"]).json()["tags"]  # noqa: E731
    assert "autumn" in tags(p["yes"]) and "autumn" not in tags(p["dark"])

    both = client.post("/businesses/me/client-tags/apply", json={
        "client_ids": [p["yes"]], "filters": {"tag": "blonde"}, "add": ["x"]}, headers=world["headers"])
    assert both.status_code == 422
    neither = client.post("/businesses/me/client-tags/apply", json={"add": ["x"]}, headers=world["headers"])
    assert neither.status_code == 422


def test_tagging_a_segment_touches_only_the_clients_the_staff_member_sees(client, db, world, headers_for):
    p = _people(client, db, world)
    employee = client.post("/employees/create-with-user", json={"full_name": "D4 Staff", "email": "d4.staff@example.com"},
                           headers=world["headers"]).json()
    client.put(f"/employees/{employee['id']}", json={"permissions": {
        "can_edit_clients": True, "assigned_client_ids": [p["yes"]]}}, headers=world["headers"])
    staff = headers_for(db.get(User, employee["employee_user_id"]))
    applied = client.post("/businesses/me/client-tags/apply", json={"filters": {"tag": "blonde"}, "add": ["mine"]},
                          headers=staff)
    assert applied.json() == {"changed": 1}
    profile = client.get(f"/clients/{p['no_consent']}/profile", headers=world["headers"]).json()
    assert "mine" not in profile["tags"]
