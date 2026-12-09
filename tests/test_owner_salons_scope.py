"""N3, second step: a salon keeps its owner and its staff while the owner's account points at another salon.

The switch itself comes later; here the owner's account is pointed at a second salon by hand, as the switch
will do, and salon A must still book with its staff, keep its subscription and speak its owner's language,
while the owner, working in salon B, no longer sees A's staff.
"""
import pytest

from app.api.core.client_language import salon_language
from app.api.core.subscription_access import enforce_business_access
from app.api.crud.crud_public_booking import business_specialist_ids
from app.db.models.business import Business
from app.db.models.employee import Employee
from app.db.models.user_preferences import UserPreferences


def _ok(r):
    assert r.status_code in (200, 201), r.text[:300]
    return r.json()


@pytest.fixture
def switched(client, db, make_user, headers_for):
    owner = make_user("business_owner")
    headers = headers_for(owner)
    salon_a = _ok(client.post("/businesses/", json={"name": "Salon A", "business_type": "salon"}, headers=headers))["id"]
    body = _ok(client.post("/employees/create-with-user", json={"full_name": "A Staff", "email": "a.staff@example.com"},
                           headers=headers))
    employee = body.get("employee", body)
    db.add(UserPreferences(user_id=owner.id, language="cs"))
    salon_b = Business(name="Salon B", business_type="salon", owner_user_id=owner.id)
    db.add(salon_b)
    db.flush()
    owner.business_id = salon_b.id
    db.commit()
    return {"owner": owner, "headers": headers, "a": salon_a, "b": salon_b.id, "employee": employee}


def test_salon_a_still_books_with_its_staff(db, switched):
    staff_user_id = db.get(Employee, switched["employee"]["id"]).employee_user_id
    assert staff_user_id in business_specialist_ids(db, switched["a"])
    assert staff_user_id not in business_specialist_ids(db, switched["b"])


def test_salon_a_keeps_its_owners_subscription(db, switched):
    enforce_business_access(db, switched["a"])  # the owner's trial covers both salons


def test_salon_a_speaks_its_owners_language(db, switched):
    assert salon_language(db, switched["a"]) == "cs"


def test_the_owner_sees_only_the_staff_of_the_salon_they_work_in(client, db, switched):
    employee_id = switched["employee"]["id"]
    listed = _ok(client.get("/employees/", headers=switched["headers"]))
    rows = listed if isinstance(listed, list) else listed.get("items", [])
    assert employee_id not in [row["id"] for row in rows]
    assert client.get(f"/employees/{employee_id}", headers=switched["headers"]).status_code == 404

    switched["owner"].business_id = switched["a"]
    db.commit()
    listed = _ok(client.get("/employees/", headers=switched["headers"]))
    rows = listed if isinstance(listed, list) else listed.get("items", [])
    assert employee_id in [row["id"] for row in rows]
