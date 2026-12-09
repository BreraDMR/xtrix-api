"""N3, first step to several salons per owner: a salon knows its owner, a staff member knows their salon.

Nothing changes for one-salon owners yet. What changes underneath: a staff member's salon comes from their
own employee row, not from wherever the owner's account points, so a later switch of the owner's active
salon can't carry the staff along.
"""
from app.api.core.permissions import get_user_business_id
from app.db.models.business import Business
from app.db.models.employee import Employee


def _ok(r):
    assert r.status_code in (200, 201), r.text[:300]
    return r.json()


def salon_with_staff(client, make_user, headers_for, name="Lotos"):
    owner = make_user("business_owner")
    headers = headers_for(owner)
    business = _ok(client.post("/businesses/", json={"name": f"{name} Salon", "business_type": "salon"},
                               headers=headers))
    body = _ok(client.post("/employees/create-with-user", json={"full_name": f"{name} Staff",
                                                                "email": f"{name.lower()}.staff@example.com"},
                           headers=headers))
    employee = body.get("employee", body)
    return owner, business["id"], employee


def test_a_new_salon_records_its_owner(client, db, make_user, headers_for):
    owner, business_id, _ = salon_with_staff(client, make_user, headers_for)
    assert db.get(Business, business_id).owner_user_id == owner.id


def test_a_hired_staff_member_belongs_to_the_owners_salon(client, db, make_user, headers_for):
    owner, business_id, employee = salon_with_staff(client, make_user, headers_for)
    assert db.get(Employee, employee["id"]).business_id == business_id


def test_the_staff_salon_does_not_follow_the_owners_account(client, db, make_user, headers_for):
    owner, business_id, employee = salon_with_staff(client, make_user, headers_for)
    other = Business(name="Second Salon", business_type="salon", owner_user_id=owner.id)
    db.add(other)
    db.flush()
    # what a later "switch the active salon" will do to the owner's account
    owner.business_id = other.id
    db.commit()

    row = db.get(Employee, employee["id"])
    staff_user = row.employee_user
    assert get_user_business_id(staff_user, db) == business_id
