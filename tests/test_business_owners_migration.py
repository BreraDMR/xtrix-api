"""0138: every salon's recorded owner becomes its first owner row; rolling back refuses to lose co-owners."""
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text


def _tables(db):
    return set(inspect(db.get_bind()).get_table_names())


def test_owners_are_filled_from_the_recorded_owner_and_roll_back(db, make_user):
    config = Config("alembic.ini")
    owner = make_user("business_owner")
    partner = make_user("business_owner")
    business_id = db.execute(text("INSERT INTO businesses (name, business_type, currency, owner_user_id) "
                                  "VALUES ('Old Salon', 'salon', 'EUR', :o) RETURNING id"), {"o": owner.id}).scalar_one()
    db.commit()
    try:
        command.downgrade(config, "0137_group_classes")
        assert "business_owners", "salon_roles" not in _tables(db)
        command.upgrade(config, "head")
        rows = db.execute(text("SELECT user_id FROM business_owners WHERE business_id = :b"), {"b": business_id}).all()
        assert [row[0] for row in rows] == [owner.id]

        db.execute(text("INSERT INTO business_owners (business_id, user_id) VALUES (:b, :u)"),
                   {"b": business_id, "u": partner.id})
        db.commit()
        with pytest.raises(RuntimeError, match="co-owners"):
            command.downgrade(config, "0137_group_classes")
        assert "business_owners", "salon_roles" in _tables(db)
    finally:
        db.rollback()
        command.upgrade(config, "head")
