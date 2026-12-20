"""Rolling back 0130 must not drop the journal of merges that can still be undone."""
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect
from sqlalchemy.exc import DBAPIError


def _salon_with_merge(client, make_user, headers_for, undo):
    headers = headers_for(make_user("business_owner"))
    client.post("/businesses/", json={"name": "Slouceni", "business_type": "salon"}, headers=headers)
    a = client.post("/clients/", json={"full_name": "Merge A"}, headers=headers).json()["id"]
    b = client.post("/clients/", json={"full_name": "Merge B"}, headers=headers).json()["id"]
    record = client.post("/businesses/me/client-duplicates/merge", json={"keep": a, "merge": b}, headers=headers).json()
    if undo:
        assert client.post(f"/businesses/me/client-duplicates/merges/{record['id']}/undo",
                           headers=headers).status_code == 200


def test_downgrade_refuses_while_a_merge_can_be_undone(db, client, make_user, headers_for):
    _salon_with_merge(client, make_user, headers_for, undo=False)
    db.rollback()
    config = Config("alembic.ini")
    try:
        with pytest.raises(DBAPIError):
            command.downgrade(config, "0129_campaign_audience_filters")
        assert "client_merges" in inspect(db.get_bind()).get_table_names()
    finally:
        db.rollback()
        command.upgrade(config, "head")


def test_downgrade_after_undo_goes_down_and_up(db, client, make_user, headers_for):
    _salon_with_merge(client, make_user, headers_for, undo=True)
    db.rollback()
    config = Config("alembic.ini")
    try:
        command.downgrade(config, "0129_campaign_audience_filters")
        assert "client_merges" not in inspect(db.get_bind()).get_table_names()
    finally:
        command.upgrade(config, "head")
    assert "client_merges" in inspect(db.get_bind()).get_table_names()
