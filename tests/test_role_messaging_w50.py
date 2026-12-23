"""W50: a role that opens "campaigns" or "settings" opens their screens too.

Campaigns, message templates, the delivery log and a client's marketing consent follow "campaigns";
the salon's notification settings follow "settings". View reads, edit changes. Staff without a role keep
the old rule - these screens are the owner's. A role that hides contacts sees no e-mail in the preview.
"""
from datetime import timedelta

import pytest

from app.api.core import campaign_service
from app.api.core.clock import utcnow
from app.db.models.client_business_relation import ClientBusinessRelation
from app.db.models.user import User
from app.db.models.visit import Visit


def _ok(r):
    assert r.status_code in (200, 201), r.text[:300]
    return r.json()


@pytest.fixture
def salon(client, db, make_user, headers_for):
    owner = make_user("business_owner")
    h = headers_for(owner)
    business = _ok(client.post("/businesses/", json={"name": "Messaging Salon", "business_type": "salon"}, headers=h))
    body = _ok(client.post("/employees/create-with-user", json={
        "full_name": "Staff Three", "email": "staff.three@example.com"}, headers=h))
    employee = body.get("employee", body)
    staff = db.query(User).filter(User.email == "staff.three@example.com").one()
    return {"h": h, "owner": owner, "business": business, "employee": employee, "sh": headers_for(staff)}


def _role(client, salon, role):
    _ok(client.put(f"/employees/{salon['employee']['id']}", json={"role": role}, headers=salon["h"]))


CAMPAIGN = {"name": "Come back", "subject": "We miss you, {name}", "body": "Hello {name}, book with {business} again.",
            "segment_kind": "no_visits", "inactive_days": 60}


def _campaign(client, salon):
    return _ok(client.post("/businesses/me/campaigns", json=CAMPAIGN, headers=salon["h"]))


def _guest(client, salon):
    return _ok(client.post("/clients/", json={"full_name": "Jana Old", "contact_email": "jana.old@example.com"},
                           headers=salon["h"]))


def _codes(client, salon, campaign_id, client_id):
    sh = salon["sh"]
    template = _ok(client.get("/businesses/me/message-templates", headers=salon["h"]))["templates"][0]
    saved = {key: template[key] for key in ("kind", "language", "subject", "body")}
    return {
        "campaigns": client.get("/businesses/me/campaigns", headers=sh).status_code,
        "campaign": client.get(f"/businesses/me/campaigns/{campaign_id}", headers=sh).status_code,
        "templates": client.get("/businesses/me/message-templates", headers=sh).status_code,
        "deliveries": client.get("/businesses/me/notification-deliveries", headers=sh).status_code,
        "consent": client.get(f"/businesses/me/clients/{client_id}/marketing-consent", headers=sh).status_code,
        "settings": client.get("/businesses/me/notification-settings", headers=sh).status_code,
        "campaign_new": client.post("/businesses/me/campaigns", json=CAMPAIGN, headers=sh).status_code,
        "campaign_cancel": client.post(f"/businesses/me/campaigns/{campaign_id}/cancel", headers=sh).status_code,
        "template_save": client.put("/businesses/me/message-templates", json=saved, headers=sh).status_code,
        "settings_save": client.put("/businesses/me/notification-settings", json={"reminder_time": "09:30"},
                                    headers=sh).status_code,
    }


@pytest.fixture
def codes(client, salon):
    campaign = _campaign(client, salon)
    guest = _guest(client, salon)
    return lambda: _codes(client, salon, campaign["id"], guest["id"])


def test_without_a_role_these_stay_the_owners(client, salon, codes):
    assert set(codes().values()) == {403}


def test_a_master_gets_none_of_them(client, salon, codes):
    _role(client, salon, "master")
    assert set(codes().values()) == {403}


def test_an_administrator_runs_campaigns_and_notification_settings(client, salon, codes):
    _role(client, salon, "admin")
    got = codes()
    assert all(got[key] == 200 for key in ("campaigns", "campaign", "templates", "deliveries", "consent", "settings"))
    assert got["campaign_new"] == 201 and got["template_save"] == 200
    assert got["campaign_cancel"] == 200 and got["settings_save"] == 200
    assert client.get("/businesses/me/notification-settings", headers=salon["h"]).json()["reminder_time"].startswith("09:30")


def test_read_only_reads_but_changes_nothing(client, salon, codes):
    _role(client, salon, "readonly")
    got = codes()
    assert all(got[key] == 200 for key in ("campaigns", "campaign", "templates", "deliveries", "consent", "settings"))
    assert all(got[key] == 403 for key in ("campaign_new", "campaign_cancel", "template_save", "settings_save"))


def test_each_section_opens_only_its_own_screens(client, salon, codes):
    role = _ok(client.post("/businesses/me/roles", json={
        "name": "Settings only", "sections": {"settings": "edit", "visits": "edit"}}, headers=salon["h"]))
    _role(client, salon, role["ref"])
    got = codes()
    assert got["settings"] == 200 and got["settings_save"] == 200
    assert all(got[key] == 403 for key in ("campaigns", "templates", "deliveries", "consent", "campaign_new"))


def test_hidden_contacts_hide_the_preview_emails(client, db, salon):
    guest = _guest(client, salon)
    business_id = salon["business"]["id"]
    relation = db.query(ClientBusinessRelation).filter(ClientBusinessRelation.business_id == business_id,
                                                       ClientBusinessRelation.client_id == guest["id"]).one()
    relation.created_at = utcnow() - timedelta(days=200)
    start = utcnow() - timedelta(days=100)
    db.add(Visit(client_id=guest["id"], specialist_id=salon["owner"].id, business_id=business_id,
                 date_start=start, date_end=start + timedelta(hours=1), price=50, status="completed"))
    campaign_service.record_consent(db, business_id=business_id, client_id=guest["id"], source="test")
    db.commit()
    campaign = _campaign(client, salon)
    owner_view = _ok(client.get(f"/businesses/me/campaigns/{campaign['id']}/preview", headers=salon["h"]))
    assert owner_view["recipients"] and "@example.com" in owner_view["recipients"][0]["email"]

    role = _ok(client.post("/businesses/me/roles", json={
        "name": "Quiet campaigns", "sections": {"campaigns": "view", "clients": "view"}, "hide_contacts": True},
        headers=salon["h"]))
    _role(client, salon, role["ref"])
    staff_view = _ok(client.get(f"/businesses/me/campaigns/{campaign['id']}/preview", headers=salon["sh"]))
    assert staff_view["recipient_count"] == owner_view["recipient_count"]
    assert all("@" not in item["email"] for item in staff_view["recipients"])
