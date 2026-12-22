"""R4: a screen asking for data that is not there yet gets an empty answer (200, null), not a 404 in the console.

A missing or foreign object (client, employee, visit) still answers 404 or 403 as before.
"""
import pytest

from app.db.models.user import User
from tests.tenant_world import build_tenant


@pytest.fixture
def world(client, make_user, headers_for):
    return (build_tenant(client, make_user, headers_for, "Empty", "+42070071"),
            build_tenant(client, make_user, headers_for, "Other", "+42070072"))


def test_no_marketing_consent_yet_is_null(client, world):
    a, b = world
    response = client.get(f"/businesses/me/clients/{a['client']['id']}/marketing-consent", headers=a["headers"])
    assert response.status_code == 200, response.text
    assert response.json() is None
    assert client.get(f"/businesses/me/clients/{b['client']['id']}/marketing-consent",
                      headers=a["headers"]).status_code == 404


def test_no_unpaid_salary_yet_is_null(client, db, headers_for, world):
    a, b = world
    # no base salary and no visits: nothing has been counted for this one
    employee = client.post("/employees/create-with-user", json={"full_name": "Fresh Staff",
                                                                "email": "fresh.staff@example.com"},
                           headers=a["headers"]).json()
    response = client.get(f"/employees/{employee['id']}/salary/current", headers=a["headers"])
    assert response.status_code == 200, response.text
    assert response.json() is None
    staff = headers_for(db.get(User, employee["employee_user_id"]))
    mine = client.get("/employees/me/salary/current", headers=staff)
    assert mine.status_code == 200, mine.text
    assert mine.json() is None
    assert client.get(f"/employees/{b['employee']['id']}/salary/current", headers=a["headers"]).status_code == 404


def test_no_loyalty_program_yet_is_null(client, world):
    a, _b = world
    if client.get("/loyalty/program", headers=a["headers"]).status_code == 200:
        assert client.delete("/loyalty/program", headers=a["headers"]).status_code in (200, 204)
    response = client.get("/loyalty/program", headers=a["headers"])
    assert response.status_code == 200, response.text
    assert response.json() is None


def test_no_questionnaire_answers_yet_is_null(client, world):
    a, b = world
    response = client.get(f"/visits/{a['visit']['id']}/questionnaire", headers=a["headers"])
    assert response.status_code == 200, response.text
    assert response.json() is None
    assert client.get(f"/visits/{b['visit']['id']}/questionnaire", headers=a["headers"]).status_code in (403, 404)
