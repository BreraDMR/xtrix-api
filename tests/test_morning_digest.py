"""R11 (22.12): a morning digest for the salon's owners, off by default.

At the hour the salon picked (its own time zone) owners get one message a day by e-mail or through the Xtrix
Telegram bot: today's visits and how many are not confirmed, yesterday's no-shows and revenue, products below
their minimum and messages that failed to go out. Telegram falls back to e-mail when the owner has no linked chat.
"""
from datetime import datetime, timedelta

import pytest

from app.api.core import morning_digest, notify, telegram_bot
from app.db.models.business import Business
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.product import Product
from app.db.models.visit import Visit
from tests.tenant_world import build_tenant

# 22.12.2026, Prague = UTC+1
TODAY_9 = datetime(2026, 12, 22, 8, 0)


@pytest.fixture
def world(client, make_user, headers_for, db, monkeypatch):
    a = build_tenant(client, make_user, headers_for, "Diga", "+420781")
    b = build_tenant(client, make_user, headers_for, "Digb", "+420782")
    for t in (a, b):
        db.get(Business, t["business"]["id"]).timezone = "Europe/Prague"
    biz, client_id, owner = a["business"]["id"], a["client"]["id"], a["owner"].id

    def visit(start, status, price=100, confirmed=False):
        db.add(Visit(client_id=client_id, specialist_id=owner, business_id=biz, date_start=start,
                     date_end=start + timedelta(minutes=30), price=price, status=status, currency_snapshot="EUR",
                     client_confirmed_at=start - timedelta(days=1) if confirmed else None))

    visit(TODAY_9 + timedelta(hours=1), "planned")
    visit(TODAY_9 + timedelta(hours=2), "planned", confirmed=True)
    visit(TODAY_9 + timedelta(hours=3), "cancelled")
    visit(TODAY_9 - timedelta(days=1), "completed", price=120)
    visit(TODAY_9 - timedelta(days=1, hours=-1), "completed", price=80)
    visit(TODAY_9 - timedelta(days=1, hours=-2), "no_show")
    db.add(Product(business_id=biz, name="Dye", unit="ml", quantity=10, min_quantity=50, currency="EUR"))
    db.add(NotificationOutbox(business_id=biz, event_key="digest-test-1", kind="reminder", channel="sms",
                              recipient="+420781999", payload={}, status="failed",
                              created_at=TODAY_9 - timedelta(hours=5), updated_at=TODAY_9 - timedelta(hours=5)))
    db.commit()
    mails, chats = [], []
    monkeypatch.setattr(notify, "_send_email", lambda to, subject, body, *a, **k: mails.append((to, subject, body)) or True)
    monkeypatch.setattr(telegram_bot, "queue_message", lambda db, chat_id, text, **k: chats.append((chat_id, text)))
    return a, b, mails, chats


def test_settings_are_off_by_default_and_checked(client, world):
    a, *_ = world
    url = f"/businesses/{a['business']['id']}"
    body = client.get(url, headers=a["headers"]).json()
    assert (body["morning_digest_enabled"], body["morning_digest_hour"], body["morning_digest_channel"]) == (False, 8, "email")
    r = client.put(url, json={"morning_digest_enabled": True, "morning_digest_hour": 7,
                              "morning_digest_channel": "telegram"}, headers=a["headers"])
    assert r.status_code == 200, r.text
    assert (r.json()["morning_digest_enabled"], r.json()["morning_digest_hour"]) == (True, 7)
    assert client.put(url, json={"morning_digest_hour": 24}, headers=a["headers"]).status_code == 422
    assert client.put(url, json={"morning_digest_channel": "sms"}, headers=a["headers"]).status_code == 422


def test_the_digest_counts_the_salons_day(db, world):
    a, *_ = world
    facts = morning_digest.build(db, db.get(Business, a["business"]["id"]), TODAY_9.date())
    assert facts["visits_today"] == 2 and facts["unconfirmed_today"] == 1
    assert facts["no_shows_yesterday"] == 1
    assert facts["revenue_yesterday"] == [{"currency": "EUR", "amount": "200.00"}]
    assert facts["low_stock"] == 1 and facts["undelivered"] == 1


def test_sent_once_at_the_salons_hour_and_never_when_off(db, world):
    a, b, mails, chats = world
    db.get(Business, a["business"]["id"]).morning_digest_enabled = True
    db.commit()
    assert morning_digest.run(db, now=TODAY_9 - timedelta(hours=2)) == 0     # 07:00 in Prague, before 08:00
    assert morning_digest.run(db, now=TODAY_9) == 1
    assert len(mails) == 1 and mails[0][0] == a["owner"].email
    assert "2" in mails[0][2] and "200.00 EUR" in mails[0][2]
    assert morning_digest.run(db, now=TODAY_9 + timedelta(hours=3)) == 0
    assert morning_digest.run(db, now=TODAY_9 + timedelta(days=1)) == 1      # the next day again
    assert not any(to == b["owner"].email for to, *_ in mails)


def test_telegram_when_linked_otherwise_email(db, world):
    from app.db.models.telegram_link import TelegramLink
    a, _, mails, chats = world
    business = db.get(Business, a["business"]["id"])
    business.morning_digest_enabled, business.morning_digest_channel = True, "telegram"
    db.commit()
    assert morning_digest.run(db, now=TODAY_9) == 1 and len(mails) == 1 and chats == []
    db.add(TelegramLink(user_id=a["owner"].id, chat_id=555000111))
    db.commit()
    assert morning_digest.run(db, now=TODAY_9 + timedelta(days=1)) == 1
    assert chats and chats[0][0] == 555000111 and len(mails) == 1
