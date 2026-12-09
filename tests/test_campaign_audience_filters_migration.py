"""Rolling back 0129 must not silently turn campaigns to a segment into something else."""
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError


def _owner(client, make_user, headers_for):
    headers = headers_for(make_user("business_owner"))
    business = client.post("/businesses/", json={"name": "Kampan", "business_type": "salon"}, headers=headers).json()
    return business["id"]


def _columns(db):
    return {column["name"] for column in inspect(db.get_bind()).get_columns("campaigns")}


def test_downgrade_refuses_while_a_campaign_goes_to_a_segment(db, client, make_user, headers_for):
    business_id = _owner(client, make_user, headers_for)
    db.execute(text("INSERT INTO campaigns (business_id, name, subject, body, segment_kind, inactive_days, status, "
                    "recipient_count, queued_count, audience_filters, created_at, updated_at) VALUES "
                    "(:b, 'Seg', 'Hi', 'Hello', 'client_filters', 90, 'draft', 0, 0, '{\"tag\": \"vip\"}', now(), now())"),
               {"b": business_id})
    db.commit()
    config = Config("alembic.ini")
    try:
        with pytest.raises(DBAPIError):
            command.downgrade(config, "0128_client_segments")
        assert "audience_filters" in _columns(db)
    finally:
        db.rollback()
        command.upgrade(config, "head")


def test_downgrade_without_segment_campaigns_goes_down_and_up(db, client, make_user, headers_for):
    _owner(client, make_user, headers_for)
    db.rollback()
    config = Config("alembic.ini")
    try:
        command.downgrade(config, "0128_client_segments")
        assert "audience_filters" not in _columns(db)
    finally:
        command.upgrade(config, "head")
    assert "audience_filters" in _columns(db)
