"""0136 adds resources and their service links; rolling back drops only them."""
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect


def test_resources_roll_back_and_forth(db):
    config = Config("alembic.ini")
    db.rollback()
    try:
        command.downgrade(config, "0135_visit_item_parallel")
        tables = inspect(db.get_bind()).get_table_names()
        assert "resources" not in tables and "service_resources", "business_owners", "salon_roles" not in tables
        command.upgrade(config, "head")
        tables = inspect(db.get_bind()).get_table_names()
        assert "resources" in tables and "service_resources", "business_owners", "salon_roles" in tables
    finally:
        db.rollback()
        command.upgrade(config, "head")
