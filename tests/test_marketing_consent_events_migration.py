"""0131 carries today's consents into the journal; rolling back drops only the journal."""
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text


def test_upgrade_journals_existing_consents_and_downgrade_keeps_them(db, client, make_user, headers_for):
    headers = headers_for(make_user("business_owner"))
    business_id = client.post("/businesses/", json={"name": "Souhlas", "business_type": "salon"},
                              headers=headers).json()["id"]
    a = client.post("/clients/", json={"full_name": "Consent A"}, headers=headers).json()["id"]
    b = client.post("/clients/", json={"full_name": "Consent B"}, headers=headers).json()["id"]
    db.rollback()
    config = Config("alembic.ini")
    try:
        command.downgrade(config, "0130_client_merges")
        assert "marketing_consent_events" not in inspect(db.get_bind()).get_table_names()
        db.execute(text("INSERT INTO marketing_consents (business_id, client_id, channel, status, source, source_ref, "
                        "subscribed_at, created_at, updated_at) VALUES (:b, :a, 'email', 'subscribed', 'public_booking', "
                        "'5', now() - interval '3 days', now(), now())"), {"b": business_id, "a": a})
        db.execute(text("INSERT INTO marketing_consents (business_id, client_id, channel, status, source, subscribed_at, "
                        "revoked_at, revoked_source, created_at, updated_at) VALUES (:b, :c, 'email', 'unsubscribed', "
                        "'waitlist', now() - interval '9 days', now() - interval '1 day', 'unsubscribe_link', now(), now())"),
                   {"b": business_id, "c": b})
        db.commit()
        command.upgrade(config, "head")
        rows = db.execute(text("SELECT client_id, action, source, source_ref FROM marketing_consent_events "
                               "WHERE business_id = :b ORDER BY client_id, created_at"), {"b": business_id}).all()
        assert [tuple(row) for row in rows] == [
            (a, "subscribed", "public_booking", "5"),
            (b, "subscribed", "waitlist", None), (b, "unsubscribed", "unsubscribe_link", None)]
        db.rollback()  # the read above holds a lock the table drop would wait for
        command.downgrade(config, "0130_client_merges")
        assert db.execute(text("SELECT count(*) FROM marketing_consents WHERE business_id = :b"),
                          {"b": business_id}).scalar() == 2
    finally:
        db.rollback()
        command.upgrade(config, "head")
