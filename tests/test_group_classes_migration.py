"""0137: seats and group sessions; rolling back restores the strict per-visit rule."""
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect


def _columns(db, table):
    return {column["name"] for column in inspect(db.get_bind()).get_columns(table)}


def test_group_classes_roll_back_and_forth(db):
    config = Config("alembic.ini")
    db.rollback()
    try:
        command.downgrade(config, "0136_resources")
        assert "group_key" not in _columns(db, "visit_items") and "capacity" not in _columns(db, "services")
        command.upgrade(config, "head")
        assert "group_key" in _columns(db, "visit_items") and "capacity" in _columns(db, "services")
    finally:
        db.rollback()
        command.upgrade(config, "head")
