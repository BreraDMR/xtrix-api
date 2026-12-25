"""0171 (XT-646): consents remember the version and language of the text; old opt-ins get the version
the text has had since it appeared, the language stays unknown; rolling back drops only the new columns."""
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text


def test_upgrade_marks_the_old_wording_and_downgrade_keeps_the_consents(db, client, make_user, headers_for):
    headers = headers_for(make_user("business_owner"))
    business_id = client.post("/businesses/", json={"name": "Znění", "business_type": "salon"},
                              headers=headers).json()["id"]
    a = client.post("/clients/", json={"full_name": "Wording A"}, headers=headers).json()["id"]
    db.rollback()
    config = Config("alembic.ini")
    try:
        command.downgrade(config, "0170_import_preview_currency")
        assert "wording_version" not in {c["name"] for c in inspect(db.get_bind()).get_columns("marketing_consents")}
        # the columns are gone here, so the rows go in as the old code wrote them
        db.execute(text("INSERT INTO marketing_consents (business_id, client_id, channel, status, source, subscribed_at, "
                        "created_at, updated_at) VALUES (:b, :a, 'email', 'subscribed', 'public_booking', now(), now(), "
                        "now())"), {"b": business_id, "a": a})
        db.execute(text("INSERT INTO marketing_consent_events (business_id, client_id, channel, action, source, wording, "
                        "created_at) VALUES (:b, :a, 'email', 'subscribed', 'public_booking', 'booking.marketingConsent', "
                        "now())"), {"b": business_id, "a": a})
        db.commit()
        command.upgrade(config, "head")
        row = db.execute(text("SELECT wording, wording_version, language FROM marketing_consents WHERE client_id = :a"),
                         {"a": a}).one()
        assert tuple(row) == ("booking.marketingConsent", "2026-10-20", None)
        event = db.execute(text("SELECT wording_version, language FROM marketing_consent_events WHERE client_id = :a"),
                           {"a": a}).one()
        assert tuple(event) == ("2026-10-20", None)
        db.rollback()
        command.downgrade(config, "0170_import_preview_currency")
        assert db.execute(text("SELECT count(*) FROM marketing_consents WHERE client_id = :a"), {"a": a}).scalar() == 1
    finally:
        db.rollback()
        command.upgrade(config, "head")
