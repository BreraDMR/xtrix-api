"""A chain visit with several masters shows up under each of them, not only under the first line's master."""
from datetime import datetime, timedelta

from app.db.models.user import User
from tests.test_public_booking_acceptance import _ok, _salon


def _chain_visit(client, salon):
    person = _ok(client.post("/clients/", json={"full_name": "Chain Guest"}, headers=salon["headers"]), "client")
    start = (datetime.utcnow() + timedelta(days=2)).replace(hour=9, minute=0, second=0, microsecond=0)
    return _ok(client.post("/visits/", json={
        "client_id": person["id"], "specialist_id": salon["owner"].id, "date_start": start.isoformat(),
        "items": [{"service_id": salon["service"]["id"], "specialist_id": salon["owner"].id},
                  {"service_id": salon["service"]["id"], "specialist_id": salon["employee_id"]}],
    }, headers=salon["headers"]), "chain visit")


def _ids(response):
    body = response.json()
    rows = body["items"] if isinstance(body, dict) else body
    return [row["id"] for row in rows]


def test_the_owner_filters_by_the_second_master(client, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Chainfilter")
    visit = _chain_visit(client, salon)
    listed = client.get("/visits/", params={"specialist_id": salon["employee_id"]}, headers=salon["headers"])
    assert listed.status_code == 200, listed.text
    assert visit["id"] in _ids(listed)


def test_the_second_master_sees_the_visit_in_their_own_list(client, make_user, headers_for, db):
    salon = _salon(client, make_user, headers_for, "Chainself")
    visit = _chain_visit(client, salon)
    master = db.query(User).filter(User.id == salon["employee_id"]).one()
    listed = client.get("/visits/", headers=headers_for(master))
    assert listed.status_code == 200, listed.text
    assert visit["id"] in _ids(listed)
