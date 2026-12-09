"""0134 adds the calendar links; rolling back drops only them."""
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect


def test_calendar_feeds_roll_back_and_forth(db):
    config = Config("alembic.ini")
    db.rollback()
    try:
        command.downgrade(config, "0133_visit_series")
        assert "calendar_feeds" not in inspect(db.get_bind()).get_table_names()
        command.upgrade(config, "head")
        assert "calendar_feeds" in inspect(db.get_bind()).get_table_names()
    finally:
        db.rollback()
        command.upgrade(config, "head")
