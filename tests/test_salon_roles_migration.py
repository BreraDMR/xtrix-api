"""0139: salon roles and the staff member's role; rolling back refuses while someone has a role."""
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text


def test_roles_roll_back_and_forth(db, client, make_user, headers_for):
    config = Config("alembic.ini")
    owner = make_user("business_owner")
    h = headers_for(owner)
    assert client.post("/businesses/", json={"name": "Old", "business_type": "salon"}, headers=h).status_code in (200, 201)
    body = client.post("/employees/create-with-user", json={"full_name": "S", "email": "s.roles@example.com"},
                       headers=h).json()
    employee_id = body.get("employee", body)["id"]
    db.rollback()
    try:
        command.downgrade(config, "0138_business_owners")
        assert "salon_roles" not in inspect(db.get_bind()).get_table_names()
        command.upgrade(config, "head")
        db.execute(text("UPDATE employees SET role_ref = 'master' WHERE id = :id"), {"id": employee_id})
        db.commit()
        with pytest.raises(RuntimeError, match="role"):
            command.downgrade(config, "0138_business_owners")
    finally:
        db.rollback()
        command.upgrade(config, "head")
