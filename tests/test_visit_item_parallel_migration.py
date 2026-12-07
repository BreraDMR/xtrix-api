"""0135 adds the "four hands" flag to visit items; rolling back drops only the flag."""
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect


def _columns(db):
    return {column["name"] for column in inspect(db.get_bind()).get_columns("visit_items")}


def test_visit_item_parallel_rolls_back_and_forth(db):
    config = Config("alembic.ini")
    db.rollback()
    try:
        command.downgrade(config, "0134_calendar_feeds")
        assert "parallel" not in _columns(db)
        command.upgrade(config, "head")
        assert "parallel" in _columns(db)
    finally:
        db.rollback()
        command.upgrade(config, "head")
