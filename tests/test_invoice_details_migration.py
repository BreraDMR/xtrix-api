"""Rolling back 0107 must not drop invoice details a salon filled in."""
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect
from sqlalchemy.exc import DBAPIError

from app.db.models.business import Business


def test_downgrade_refuses_while_a_salon_has_details(db):
    db.add(Business(name="Billing Salon", business_type="salon", ico="12345678"))
    db.commit()
    config = Config("alembic.ini")
    try:
        with pytest.raises(DBAPIError):
            command.downgrade(config, "0106_business_share_clients")
    finally:
        db.rollback()
        command.upgrade(config, "head")


def test_downgrade_without_details_goes_down_and_up(db):
    config = Config("alembic.ini")
    try:
        command.downgrade(config, "0106_business_share_clients")
        assert "ico" not in {c["name"] for c in inspect(db.get_bind()).get_columns("businesses")}
    finally:
        command.upgrade(config, "head")
