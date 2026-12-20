"""0105 fills a salon's owner and a staff row's salon from today's data; the rollback refuses to lose more."""
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db.models.business import Business


def _world(db, make_user):
    owner = make_user("business_owner")
    staff = make_user("specialist")
    salon = Business(name="Backfill Salon", business_type="salon")
    db.add(salon)
    db.flush()
    owner.business_id = salon.id
    db.commit()
    db.execute(text("INSERT INTO employees (business_owner_id, employee_user_id, is_active, hired_at, created_at, "
                    "updated_at) VALUES (:o, :s, true, now(), now(), now())"), {"o": owner.id, "s": staff.id})
    db.commit()
    return owner, salon


def test_the_upgrade_fills_owner_and_staff_salon(db, make_user):
    owner, salon = _world(db, make_user)
    config = Config("alembic.ini")
    try:
        command.downgrade(config, "0104_telegram_join_requests")
    finally:
        command.upgrade(config, "head")
    with db.get_bind().connect() as conn:
        assert conn.execute(text("SELECT owner_user_id FROM businesses WHERE id = :b"), {"b": salon.id}).scalar_one() == owner.id
        assert conn.execute(text("SELECT business_id FROM employees WHERE business_owner_id = :o"),
                            {"o": owner.id}).scalar_one() == salon.id


def test_the_downgrade_refuses_when_an_owner_has_a_second_salon(db, make_user):
    owner, salon = _world(db, make_user)
    db.add(Business(name="Second", business_type="salon", owner_user_id=owner.id))
    db.commit()
    config = Config("alembic.ini")
    try:
        with pytest.raises(DBAPIError):
            command.downgrade(config, "0104_telegram_join_requests")
    finally:
        db.rollback()
        command.upgrade(config, "head")
