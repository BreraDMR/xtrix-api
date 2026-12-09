"""E1: the assistant's send_message - a message to named clients or to a segment, after the owner confirms.

A named client gets it where they can be reached: an open chat with the salon's bot, otherwise email.
A segment is a campaign: marketing consent and email, exactly as the campaigns screen. The preview says
to whom, how and what it costs; the run goes as the owner through the same checks.
"""
import json

import pytest
from pydantic import ValidationError

from app.ai.display import describe_plan
from app.ai.executor import execute_plan
from app.ai.plan import AssistantPlan
from app.api.core import campaign_service
from app.api.core.config import settings
from app.api.crud import crud_user
from app.db.models.campaign import Campaign
from app.db.models.conversation import Conversation, ConversationMessage
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.user import User
from tests.tenant_world import add_conversation, build_tenant


def plan(*actions):
    return AssistantPlan.model_validate_json(json.dumps({"summary": "test", "questions": [], "actions": list(actions)}))


def run(db, user, *actions):
    db.expire_all()
    return execute_plan(db, crud_user.get_active_user(db, user.id), plan(*actions), tz="UTC")


@pytest.fixture
def ab(client, make_user, headers_for, monkeypatch):
    monkeypatch.setattr(settings, "smtp_host", "smtp.invalid")
    monkeypatch.setattr(settings, "smtp_from", "notifications@example.com")
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070051")
    b = build_tenant(client, make_user, headers_for, "Beta", "+42070052")
    r = client.put("/businesses/me/notification-settings", headers=a["headers"], json={"is_enabled": True})
    assert r.status_code == 200, r.text
    return a, b


@pytest.mark.parametrize("action", [
    {"action": "send_message", "text": "Hi"},  # nobody
    {"action": "send_message", "client_id": 1, "segment": "vip", "text": "Hi"},  # both
    {"action": "send_message", "client_id": 1, "text": ""},
    {"action": "send_message", "client_id": 1, "text": "x" * 2001},
    {"action": "send_message", "client_id": 1, "text": "Hi", "channel": "pigeon"},
    {"action": "send_message", "segment": "everyone", "text": "Hi"},
])
def test_the_plan_refuses_a_loose_message(action):
    with pytest.raises(ValidationError):
        plan(action)


def test_a_named_client_without_a_chat_gets_an_email(db, ab):
    a, _ = ab
    result = run(db, a["owner"], {"action": "send_message", "client_id": a["client"]["id"],
                                  "subject": "Tomorrow", "text": "We open at 10 tomorrow."})
    assert result.ok, result.to_dict()
    assert result.results[0].data == {"channel": "email", "recipients": 1, "client_id": a["client"]["id"]}
    db.expire_all()
    [row] = db.query(NotificationOutbox).filter_by(business_id=a["business"]["id"], kind="salon_message").all()
    assert row.recipient == "alpha.client@example.com"
    from app.api.core import notification_templates
    message = notification_templates.render_outbox_notification(db, row)
    assert message.subject == "Tomorrow" and "We open at 10 tomorrow." in message.text and "Alpha Salon" in message.text


def test_a_client_with_an_open_chat_gets_it_there(db, ab):
    a, _ = ab
    add_conversation(db, a)
    chat = db.get(Conversation, a["conversation"]["id"])
    chat.client_id = a["client"]["id"]
    db.commit()
    result = run(db, a["owner"], {"action": "send_message", "client_id": a["client"]["id"], "text": "See you!"})
    assert result.ok, result.to_dict()
    assert result.results[0].data["channel"] == "telegram"
    db.expire_all()
    sent = db.query(ConversationMessage).filter_by(conversation_id=chat.id, direction="out").one()
    assert sent.text == "See you!" and sent.user_id == a["owner"].id
    assert db.query(NotificationOutbox).filter_by(kind="salon_message").count() == 0


def test_asking_for_a_channel_the_client_has_not_fails(db, ab):
    a, _ = ab
    result = run(db, a["owner"], {"action": "send_message", "client_id": a["client"]["id"], "text": "Hi",
                                  "channel": "telegram"})
    assert not result.ok
    assert result.results[0].error["code"] == "message_channel_unavailable"


def test_a_segment_is_a_campaign_with_consent(db, client, ab):
    a, _ = ab
    client.put(f"/clients/{a['client']['id']}/profile", json={"tags": ["VIP"]}, headers=a["headers"])
    campaign_service.record_consent(db, business_id=a["business"]["id"], client_id=a["client"]["id"], source="test")
    db.commit()
    result = run(db, a["owner"], {"action": "send_message", "segment": "vip", "subject": "For our VIPs",
                                  "text": "A gift is waiting for you."})
    assert result.ok, result.to_dict()
    data = result.results[0].data
    assert data["channel"] == "email" and data["recipients"] == 1 and data["campaign_id"]
    db.expire_all()
    campaign = db.get(Campaign, data["campaign_id"])
    assert campaign.business_id == a["business"]["id"] and campaign.status != "draft"
    assert campaign.audience_filters == {"segment": "vip"}
    assert db.query(NotificationOutbox).filter_by(campaign_id=campaign.id).count() == 1


def test_another_salons_client_and_staff_are_refused(db, client, ab, headers_for):
    a, b = ab
    foreign = run(db, a["owner"], {"action": "send_message", "client_id": b["client"]["id"], "text": "Hi"})
    assert not foreign.ok and foreign.results[0].error["status"] in (403, 404)

    employee = client.post("/employees/create-with-user", json={"full_name": "Msg Staff", "email": "msg.staff@example.com"},
                           headers=a["headers"]).json()
    staff = db.get(User, employee["employee_user_id"])
    refused = run(db, staff, {"action": "send_message", "client_id": a["client"]["id"], "text": "Hi"})
    assert not refused.ok and refused.results[0].error["status"] == 403
    db.expire_all()
    assert db.query(NotificationOutbox).filter_by(kind="salon_message").count() == 0


def test_the_preview_says_to_whom_how_and_what_it_costs(db, client, ab):
    a, b = ab
    client.put(f"/clients/{a['client']['id']}/profile", json={"tags": ["VIP"]}, headers=a["headers"])
    owner = crud_user.get_active_user(db, a["owner"].id)
    named, segment, foreign = describe_plan(db, owner, plan(
        {"action": "send_message", "client_id": a["client"]["id"], "text": "Hi there"},
        {"action": "send_message", "segment": "vip", "text": "Offer"},
        {"action": "send_message", "client_id": b["client"]["id"], "text": "Hi"},
    ), tz="UTC")
    assert named.client_name and named.message_text == "Hi there" and named.channel == "email"
    assert (named.recipient_count, named.excluded_count, named.estimated_cost) == (1, 0, "0")
    # one VIP, no consent yet: nobody gets it, one is left out
    assert (segment.channel, segment.recipient_count, segment.excluded_count) == ("email", 0, 1)
    assert foreign.client_name is None and foreign.recipient_count is None
