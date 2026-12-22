"""R7 (22.12): tasks for the salon's people.

A task has a title, an assignee from the salon, an optional due time and an optional client. Owners and admins see
and manage every task of the salon; staff see the tasks given to them and may only give tasks to themselves.
A segment action makes one task per client of the segment (the rest of D4). Salons never see each other's tasks.
"""
from datetime import timedelta

import pytest

from app.api.core.clock import utcnow
from app.db.models.user import User
from tests.tenant_world import build_tenant


@pytest.fixture
def world(client, make_user, headers_for, db):
    a = build_tenant(client, make_user, headers_for, "Taska", "+420731")
    b = build_tenant(client, make_user, headers_for, "Taskb", "+420732")
    for t in (a, b):
        t["emp_headers"] = headers_for(db.get(User, t["employee_user_id"]))
        t["client_id"] = t["client"]["id"]
    return a, b


def _task(client, headers, **body):
    return client.post("/tasks/", json=body, headers=headers)


def test_owner_gives_a_task_with_assignee_due_and_client(client, world):
    a, _ = world
    due = (utcnow() + timedelta(days=1)).replace(microsecond=0)
    r = _task(client, a["headers"], title="Call about the colour", assignee_id=a["employee_user_id"],
              client_id=a["client_id"], due_at=due.isoformat(), description="She asked for a warmer tone")
    assert r.status_code == 201, r.text
    task = r.json()
    assert task["status"] == "open" and task["completed_at"] is None
    assert task["assignee_id"] == a["employee_user_id"] and task["assignee_name"] == "Taska Employee"
    assert task["client_id"] == a["client_id"] and task["client_name"] == "Taska Klientka"
    assert task["due_at"].startswith(due.isoformat()[:16])
    assert task["created_by_id"] == a["owner"].id


def test_mine_and_all(client, world):
    a, _ = world
    _task(client, a["headers"], title="For the employee", assignee_id=a["employee_user_id"])
    _task(client, a["headers"], title="For the owner", assignee_id=a["owner"].id)
    mine = client.get("/tasks/?scope=mine", headers=a["headers"]).json()
    every = client.get("/tasks/?scope=all", headers=a["headers"]).json()
    assert [t["title"] for t in mine["items"]] == ["For the owner"]
    assert sorted(t["title"] for t in every["items"]) == ["For the employee", "For the owner"]
    staff = client.get("/tasks/?scope=mine", headers=a["emp_headers"]).json()
    assert [t["title"] for t in staff["items"]] == ["For the employee"]
    assert client.get("/tasks/?scope=all", headers=a["emp_headers"]).status_code == 403


def test_open_tasks_come_first_by_due_time(client, world):
    a, _ = world
    now = utcnow().replace(microsecond=0)
    for title, days in [("Later", 3), ("Sooner", 1), ("Whenever", None)]:
        body = {"title": title, "assignee_id": a["owner"].id}
        if days:
            body["due_at"] = (now + timedelta(days=days)).isoformat()
        _task(client, a["headers"], **body)
    done = _task(client, a["headers"], title="Done already", assignee_id=a["owner"].id).json()
    assert client.patch(f"/tasks/{done['id']}", json={"status": "done"}, headers=a["headers"]).status_code == 200
    listed = client.get("/tasks/?scope=mine", headers=a["headers"]).json()["items"]
    assert [t["title"] for t in listed] == ["Sooner", "Later", "Whenever", "Done already"]
    only_open = client.get("/tasks/?scope=mine&status=open", headers=a["headers"]).json()["items"]
    assert "Done already" not in [t["title"] for t in only_open]


def test_staff_close_their_own_task_and_nobody_elses(client, world):
    a, _ = world
    mine = _task(client, a["headers"], title="Mine", assignee_id=a["employee_user_id"]).json()
    owners = _task(client, a["headers"], title="Owner's", assignee_id=a["owner"].id).json()
    r = client.patch(f"/tasks/{mine['id']}", json={"status": "done"}, headers=a["emp_headers"])
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "done" and r.json()["completed_at"]
    reopened = client.patch(f"/tasks/{mine['id']}", json={"status": "open"}, headers=a["emp_headers"]).json()
    assert reopened["status"] == "open" and reopened["completed_at"] is None
    assert client.patch(f"/tasks/{owners['id']}", json={"status": "done"}, headers=a["emp_headers"]).status_code == 404
    assert client.delete(f"/tasks/{owners['id']}", headers=a["emp_headers"]).status_code == 404


def test_staff_give_tasks_only_to_themselves(client, world):
    a, _ = world
    assert _task(client, a["emp_headers"], title="Note to self", assignee_id=a["employee_user_id"]).status_code == 201
    assert _task(client, a["emp_headers"], title="Boss, do it", assignee_id=a["owner"].id).status_code == 403
    mine = _task(client, a["emp_headers"], title="Pass it on", assignee_id=a["employee_user_id"]).json()
    r = client.patch(f"/tasks/{mine['id']}", json={"assignee_id": a["owner"].id}, headers=a["emp_headers"])
    assert r.status_code == 403


def test_salons_never_mix(client, world):
    a, b = world
    assert _task(client, a["headers"], title="Other salon's employee",
                 assignee_id=b["employee_user_id"]).status_code == 422
    assert _task(client, a["headers"], title="Other salon's client", assignee_id=a["owner"].id,
                 client_id=b["client_id"]).status_code == 404
    theirs = _task(client, b["headers"], title="B only", assignee_id=b["owner"].id).json()
    assert client.get("/tasks/?scope=all", headers=a["headers"]).json()["items"] == []
    assert client.patch(f"/tasks/{theirs['id']}", json={"status": "done"}, headers=a["headers"]).status_code == 404
    assert client.delete(f"/tasks/{theirs['id']}", headers=a["headers"]).status_code == 404
    assert client.get(f"/tasks/?scope=all&client_id={b['client_id']}", headers=a["headers"]).json()["items"] == []


def test_owner_deletes_and_the_client_card_lists_its_tasks(client, world):
    a, _ = world
    first = _task(client, a["headers"], title="About her", assignee_id=a["owner"].id, client_id=a["client_id"]).json()
    _task(client, a["headers"], title="Not about her", assignee_id=a["owner"].id)
    about = client.get(f"/tasks/?scope=all&client_id={a['client_id']}", headers=a["headers"]).json()["items"]
    assert [t["title"] for t in about] == ["About her"]
    assert client.delete(f"/tasks/{first['id']}", headers=a["headers"]).status_code == 204
    assert client.get(f"/tasks/?scope=all&client_id={a['client_id']}", headers=a["headers"]).json()["items"] == []


def test_title_is_required_and_bounded(client, world):
    a, _ = world
    assert _task(client, a["headers"], title="  ", assignee_id=a["owner"].id).status_code == 422
    assert _task(client, a["headers"], title="x" * 201, assignee_id=a["owner"].id).status_code == 422


def test_a_task_for_every_client_of_a_segment(client, world):
    a, _ = world
    first = client.post("/clients/", json={"full_name": "Yearly First"}, headers=a["headers"]).json()["id"]
    second = client.post("/clients/", json={"full_name": "Yearly Second"}, headers=a["headers"]).json()["id"]
    r = client.post("/tasks/for-clients", json={"title": "Wish a happy new year", "assignee_id": a["employee_user_id"],
                                                "filters": {"q": "Yearly"}}, headers=a["headers"])
    assert r.status_code == 200, r.text
    assert r.json() == {"created": 2}
    staff = client.get("/tasks/?scope=mine", headers=a["emp_headers"]).json()["items"]
    assert sorted(t["client_id"] for t in staff) == sorted([first, second])
    ticked = client.post("/tasks/for-clients", json={"title": "Ticked", "assignee_id": a["owner"].id,
                                                     "client_ids": [second]}, headers=a["headers"])
    assert ticked.json() == {"created": 1}


def test_segment_tasks_stay_in_the_salon(client, world):
    a, b = world
    r = client.post("/tasks/for-clients", json={"title": "Sneaky", "assignee_id": a["owner"].id,
                                                "client_ids": [b["client_id"]]}, headers=a["headers"])
    assert r.status_code == 404
    both = client.post("/tasks/for-clients", json={"title": "Both", "assignee_id": a["owner"].id,
                                                   "client_ids": [a["client_id"]], "filters": {}}, headers=a["headers"])
    assert both.status_code == 422
