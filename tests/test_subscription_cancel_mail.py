"""An owner who cancels gets a letter: cancelled, no more charges, and until when the account works (W14).

Saas complaint: "I cancelled and still got charged" — the letter is the proof. It goes through the outbox like the
other account letters, in the payer's language, once per cancellation.
"""
from app.api.core import notification_templates, stripe_billing
from app.api.crud import crud_subscription
from app.db.models.notification_outbox import NotificationOutbox

KIND = "subscription_cancelled"


def _letters(db, user_id):
    return db.query(NotificationOutbox).filter(NotificationOutbox.kind == KIND, NotificationOutbox.user_id == user_id).all()


def _cancel(client, sub_id, headers, at_period_end=True):
    return client.post(f"/subscriptions/{sub_id}/cancel", json={"cancel_at_period_end": at_period_end}, headers=headers)


def test_cancelling_at_the_period_end_sends_one_letter_with_the_last_day(client, db, make_user, headers_for):
    owner = make_user("business_owner")
    headers = headers_for(owner)
    assert client.put("/user-preferences/me", json={"language": "cs"}, headers=headers).status_code == 200
    sub = crud_subscription.get_active_subscription(db, owner.id)
    assert _cancel(client, sub.id, headers).status_code == 200
    # a second click changes nothing and must not send a second letter
    _cancel(client, sub.id, headers)
    [row] = _letters(db, owner.id)
    db.refresh(sub)
    assert row.recipient == owner.email and row.language == "cs" and row.business_id is None
    message = notification_templates.render_outbox_notification(db, row)
    assert "zrušen" in message.subject.lower()
    assert sub.current_period_end.strftime("%d.%m.%Y") in message.text
    assert "nebudeme" in message.text  # no more charges


def test_cancelling_now_says_the_access_ended(client, db, make_user, headers_for):
    owner = make_user("business_owner")
    headers = headers_for(owner)
    sub = crud_subscription.get_active_subscription(db, owner.id)
    assert _cancel(client, sub.id, headers, at_period_end=False).status_code == 200
    [row] = _letters(db, owner.id)
    message = notification_templates.render_outbox_notification(db, row)
    # the owner's language is Russian unless they chose another one
    assert "отменена" in message.subject and "списаний больше не будет" in message.text.lower()
    assert "доступ закрыт" in message.text.lower()


def test_a_refused_cancel_sends_nothing(client, db, make_user, headers_for):
    owner, stranger = make_user("business_owner"), make_user("business_owner")
    sub = crud_subscription.get_active_subscription(db, owner.id)
    assert _cancel(client, sub.id, headers_for(stranger)).status_code >= 400
    assert _letters(db, owner.id) == [] and _letters(db, stranger.id) == []


def test_a_stripe_plan_gets_the_letter_too(client, db, make_user, headers_for, monkeypatch):
    owner = make_user("business_owner")
    sub = crud_subscription.get_active_subscription(db, owner.id)
    sub.provider, sub.external_id = "stripe", "sub_w14"
    db.commit()

    def fake_cancel(db, sub, *, at_period_end):
        sub.cancel_at_period_end, sub.status = True, "pending_cancellation"
        db.commit()
        return sub

    monkeypatch.setattr(stripe_billing, "cancel", fake_cancel)
    assert _cancel(client, sub.id, headers_for(owner)).status_code == 200
    assert len(_letters(db, owner.id)) == 1
