"""The internal task board (/board): two fixed logins from env, cards in a SQLite file under files_dir."""
import sqlite3

import pytest

from app.api.core.config import settings


@pytest.fixture
def board(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "files_dir", str(tmp_path))
    monkeypatch.setattr(settings, "board_damir_password", "damir-secret-password-1234")
    monkeypatch.setattr(settings, "board_alex_password", "alex-secret-password-5678")
    monkeypatch.setattr(settings, "board_dezhurny_password", "duty-secret-password-9012")
    return tmp_path


def _login(client, username="damir", password="damir-secret-password-1234"):
    r = client.post("/board/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _add(client, h, title, status="todo", topic="backend", **extra):
    r = client.post("/board/tasks", json={"title": title, "status": status, "topic": topic, **extra}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def _column(client, h, status):
    tasks = client.get("/board/tasks", headers=h).json()["tasks"]
    return [t["title"] for t in sorted((t for t in tasks if t["status"] == status), key=lambda t: t["position"])]


def test_without_passwords_in_env_the_board_does_not_exist(client, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "files_dir", str(tmp_path))
    monkeypatch.setattr(settings, "board_damir_password", "")
    monkeypatch.setattr(settings, "board_alex_password", "")
    monkeypatch.setattr(settings, "board_dezhurny_password", "")
    assert client.post("/board/login", json={"username": "damir", "password": ""}).status_code == 404
    assert client.get("/board/tasks").status_code == 404


def test_login_takes_the_right_password_only(client, board):
    assert client.post("/board/login", json={"username": "damir", "password": "wrong"}).status_code == 401
    assert client.post("/board/login", json={"username": "damir", "password": "alex-secret-password-5678"}).status_code == 401
    assert client.post("/board/login", json={"username": "root", "password": "damir-secret-password-1234"}).status_code == 401
    r = client.post("/board/login", json={"username": "alex", "password": "alex-secret-password-5678"})
    assert r.status_code == 200 and r.json()["username"] == "alex"


def test_a_login_without_its_password_in_env_is_closed(client, board, monkeypatch):
    monkeypatch.setattr(settings, "board_alex_password", "")
    assert client.post("/board/login", json={"username": "alex", "password": ""}).status_code == 401


def test_a_new_password_signs_out_everybody_who_used_the_old_one(client, board, monkeypatch):
    damir, alex = _login(client), _login(client, "alex", "alex-secret-password-5678")
    monkeypatch.setattr(settings, "board_damir_password", "another-secret-password-1234")
    assert client.get("/board/tasks", headers=damir).status_code == 401
    assert client.get("/board/tasks", headers=alex).status_code == 200


def test_tasks_need_a_board_token(client, board, auth_headers):
    assert client.get("/board/tasks").status_code == 401
    # a CRM token is not a board token
    assert client.get("/board/tasks", headers=auth_headers).status_code == 401
    assert client.get("/board/tasks", headers={"Authorization": "Bearer junk"}).status_code == 401


def test_a_board_token_is_not_a_crm_token(client, board):
    h = _login(client)
    assert client.get("/users/me", headers=h).status_code == 401


def test_add_and_edit_a_card(client, board):
    h = _login(client)
    card = _add(client, h, "Doska", details="Kolonki", assignee="alex", date="2026-12-24")
    assert card["status"] == "todo" and card["assignee"] == "alex" and card["date"] == "2026-12-24"
    assert card["details"] == "Kolonki"
    r = client.patch(f"/board/tasks/{card['id']}", json={"title": "Doska 2", "assignee": None, "date": None}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["title"] == "Doska 2" and r.json()["assignee"] is None and r.json()["date"] is None
    assert r.json()["details"] == "Kolonki"
    assert client.get("/board/tasks", headers=h).json()["tasks"][0]["title"] == "Doska 2"


def test_unknown_status_or_assignee_is_refused(client, board):
    h = _login(client)
    assert client.post("/board/tasks", json={"title": "x", "status": "later"}, headers=h).status_code == 422
    assert client.post("/board/tasks", json={"title": "x", "assignee": "bob"}, headers=h).status_code == 422
    assert client.post("/board/tasks", json={"title": " "}, headers=h).status_code == 422


def test_a_new_card_goes_to_the_top_of_its_column(client, board):
    h = _login(client)
    _add(client, h, "first")
    _add(client, h, "second")
    assert _column(client, h, "todo") == ["second", "first"]


def test_move_between_columns_keeps_the_order(client, board):
    h = _login(client)
    a, b, c = (_add(client, h, name) for name in ("a", "b", "c"))  # todo: c, b, a
    done = _add(client, h, "d", status="done")
    r = client.patch(f"/board/tasks/{b['id']}", json={"status": "done", "position": 1}, headers=h)
    assert r.status_code == 200, r.text
    assert _column(client, h, "todo") == ["c", "a"]
    assert _column(client, h, "done") == ["d", "b"]
    client.patch(f"/board/tasks/{a['id']}", json={"position": 0}, headers=h)
    assert _column(client, h, "todo") == ["a", "c"]
    client.patch(f"/board/tasks/{done['id']}", json={"position": 99}, headers=h)
    assert _column(client, h, "done") == ["b", "d"]
    assert c["id"]


def test_there_is_no_delete(client, board):
    h = _login(client)
    card = _add(client, h, "stays")
    assert client.delete(f"/board/tasks/{card['id']}", headers=h).status_code == 405
    assert _column(client, h, "todo") == ["stays"]


def test_unknown_card_is_404(client, board):
    h = _login(client)
    assert client.patch("/board/tasks/999", json={"title": "x"}, headers=h).status_code == 404


def test_cards_live_in_a_sqlite_file_under_files_dir(client, board):
    h = _login(client)
    _add(client, h, "on disk")
    with sqlite3.connect(board / "board" / "board.sqlite3") as conn:
        assert conn.execute("select title from tasks").fetchall() == [("on disk",)]


def test_a_card_keeps_its_number_wherever_it_moves(client, board):
    h = _login(client)
    first, second = _add(client, h, "one"), _add(client, h, "two")
    assert (first["number"], second["number"]) == (1, 2)
    moved = client.patch(f"/board/tasks/{first['id']}", json={"status": "done", "position": 0}, headers=h).json()
    assert moved["number"] == 1
    assert _add(client, h, "three")["number"] == 3


def test_the_next_number_follows_the_largest_one(client, board):
    h = _login(client)
    _add(client, h, "seeded")
    with sqlite3.connect(board / "board" / "board.sqlite3") as conn:
        conn.execute("update tasks set number = 994")
    assert _add(client, h, "next")["number"] == 995


def test_comments_carry_the_signed_in_author_oldest_first(client, board):
    damir, alex = _login(client), _login(client, "alex", "alex-secret-password-5678")
    card = _add(client, damir, "talk")
    r = client.post(f"/board/tasks/{card['id']}/comments", json={"body": "first", "author": "alex"}, headers=damir)
    assert r.status_code == 201, r.text
    assert r.json()["author"] == "damir" and r.json()["body"] == "first" and r.json()["created_at"]
    client.post(f"/board/tasks/{card['id']}/comments", json={"body": "second"}, headers=alex)
    comments = client.get(f"/board/tasks/{card['id']}/comments", headers=damir).json()["comments"]
    assert [(c["author"], c["body"]) for c in comments] == [("damir", "first"), ("alex", "second")]
    listed = client.get("/board/tasks", headers=damir).json()["tasks"]
    assert listed[0]["comments_count"] == 2 and "comments" not in listed[0]


def test_comments_cannot_be_edited_deleted_or_left_blank(client, board):
    h = _login(client)
    card = _add(client, h, "talk")
    comment = client.post(f"/board/tasks/{card['id']}/comments", json={"body": "stays"}, headers=h).json()
    path = f"/board/tasks/{card['id']}/comments"
    assert client.post(path, json={"body": "  "}, headers=h).status_code == 422
    assert client.delete(f"{path}/{comment['id']}", headers=h).status_code in (404, 405)
    assert client.patch(f"{path}/{comment['id']}", json={"body": "x"}, headers=h).status_code in (404, 405)
    assert client.post("/board/tasks/999/comments", json={"body": "x"}, headers=h).status_code == 404
    assert client.get(path).status_code == 401


def _duty(client):
    return _login(client, "dezhurny", "duty-secret-password-9012")


def _history(client, h, card):
    r = client.get(f"/board/tasks/{card['id']}/history", headers=h)
    assert r.status_code == 200, r.text
    return [(e["author"], e["field"], e["old"], e["new"]) for e in r.json()["events"]]


def test_a_topic_comes_from_the_fixed_list_or_is_absent(client, board):
    h = _login(client)
    card = _add(client, h, "topic", topic="legal")
    assert card["topic"] == "legal"
    assert client.post("/board/tasks", json={"title": "x", "topic": "music"}, headers=h).status_code == 422
    r = client.post("/board/tasks", json={"title": "no topic"}, headers=h)
    assert r.status_code == 201 and r.json()["topic"] is None
    r = client.patch(f"/board/tasks/{card['id']}", json={"topic": None}, headers=h)
    assert r.status_code == 200 and r.json()["topic"] is None
    assert client.patch(f"/board/tasks/{card['id']}", json={"title": "same"}, headers=h).json()["topic"] is None


def test_priority_is_medium_until_somebody_sets_it(client, board):
    h = _login(client)
    card = _add(client, h, "plain")
    assert card["priority"] == "medium"
    assert _add(client, h, "now", priority="rush")["priority"] == "rush"
    assert client.patch(f"/board/tasks/{card['id']}", json={"priority": "low"}, headers=h).json()["priority"] == "low"
    # null means "not sent" here, a card always has a priority
    assert client.patch(f"/board/tasks/{card['id']}", json={"priority": None}, headers=h).json()["priority"] == "low"
    assert client.post("/board/tasks", json={"title": "x", "priority": "asap"}, headers=h).status_code == 422


def test_history_says_who_created_moved_and_changed_a_card(client, board):
    damir, duty = _login(client), _duty(client)
    card = _add(client, damir, "log", assignee="damir")
    assert card["created_by"] == "damir"
    client.patch(f"/board/tasks/{card['id']}", json={"status": "in_progress", "position": 0}, headers=duty)
    client.patch(f"/board/tasks/{card['id']}", json={"priority": "rush", "title": "log"}, headers=damir)
    assert _history(client, damir, card) == [
        ("damir", "created", None, None),
        ("dezhurny", "status", "todo", "in_progress"),
        ("damir", "priority", "medium", "rush"),
    ]


def test_history_does_not_keep_the_old_text_of_a_card(client, board):
    # somebody may paste a password and take it out again, the log must not bring it back
    h = _login(client)
    card = _add(client, h, "text", details="password: hunter2")
    client.patch(f"/board/tasks/{card['id']}", json={"details": "clean"}, headers=h)
    assert _history(client, h, card)[-1] == ("damir", "details", None, None)


def test_a_reorder_inside_a_column_is_not_history(client, board):
    h = _login(client)
    card = _add(client, h, "a")
    _add(client, h, "b")
    client.patch(f"/board/tasks/{card['id']}", json={"position": 0}, headers=h)
    assert len(_history(client, h, card)) == 1


def test_history_needs_a_login_and_a_card(client, board):
    h = _login(client)
    card = _add(client, h, "a")
    assert client.get(f"/board/tasks/{card['id']}/history").status_code == 401
    assert client.get("/board/tasks/999/history", headers=h).status_code == 404


def test_the_duty_login_stops_at_ready_to_release(client, board):
    damir, duty = _login(client), _duty(client)
    card = _add(client, damir, "work", assignee="damir")
    for column in ("in_progress", "in_testing", "ready_to_release"):
        assert client.patch(f"/board/tasks/{card['id']}", json={"status": column}, headers=duty).status_code == 200
    for column in ("release", "done"):
        assert client.patch(f"/board/tasks/{card['id']}", json={"status": column}, headers=duty).status_code == 403
        assert client.post("/board/tasks", json={"title": "x", "status": column}, headers=duty).status_code == 403
    assert client.patch(f"/board/tasks/{card['id']}", json={"status": "release"}, headers=damir).status_code == 200
    # released is out of its hands, back included
    assert client.patch(f"/board/tasks/{card['id']}", json={"status": "todo"}, headers=duty).status_code == 403


def test_the_duty_login_leaves_alex_cards_alone_but_may_comment(client, board):
    damir, duty = _login(client), _duty(client)
    card = _add(client, damir, "for alex", assignee="alex")
    assert client.patch(f"/board/tasks/{card['id']}", json={"status": "in_progress"}, headers=duty).status_code == 403
    r = client.post(f"/board/tasks/{card['id']}/comments", json={"body": "found something"}, headers=duty)
    assert r.status_code == 201 and r.json()["author"] == "dezhurny"
    assert client.post("/board/tasks", json={"title": "x", "assignee": "dezhurny"}, headers=damir).status_code == 422


def test_a_board_file_from_before_priorities_opens_as_it_was(client, board):
    (board / "board").mkdir()
    with sqlite3.connect(board / "board" / "board.sqlite3") as conn:
        conn.execute(
            "CREATE TABLE tasks (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,"
            " details TEXT NOT NULL DEFAULT '', assignee TEXT, date TEXT, status TEXT NOT NULL,"
            " position INTEGER NOT NULL, number INTEGER NOT NULL UNIQUE, topic TEXT NOT NULL)")
        conn.execute("INSERT INTO tasks (title, assignee, status, position, number, topic)"
                     " VALUES ('old', 'alex', 'done', 0, 7, 'web')")
    h = _login(client)
    [card] = client.get("/board/tasks", headers=h).json()["tasks"]
    assert (card["title"], card["number"], card["topic"], card["priority"], card["created_by"]) == (
        "old", 7, "web", "medium", None)
    assert _history(client, h, card) == []


def test_photos_come_only_to_people_signed_in(client, board):
    h = _login(client)
    assert client.get("/board/people", headers=h).json() == {"photos": {}}
    folder = board / "board" / "photos"
    folder.mkdir(parents=True)
    (folder / "damir.jpg").write_bytes(b"jpeg")
    (folder / "stranger.jpg").write_bytes(b"no")
    assert client.get("/board/people", headers=h).json() == {"photos": {"damir": "data:image/jpeg;base64,anBlZw=="}}
    assert client.get("/board/people").status_code == 401


def _wait(client, h, card, *numbers):
    return client.patch(f"/board/tasks/{card['id']}", json={"waits_for": list(numbers)}, headers=h)


def test_a_card_waits_for_several_others_and_the_history_says_so(client, board):
    h = _login(client)
    a, b = _add(client, h, "A", assignee="alex"), _add(client, h, "B", assignee="alex")
    card = _add(client, h, "Mine", waits_for=[b["number"], a["number"], a["number"]])
    assert card["waits_for"] == [a["number"], b["number"]]
    # an edit that does not mention the links keeps them
    r = client.patch(f"/board/tasks/{card['id']}", json={"title": "Mine 2"}, headers=h)
    assert r.json()["waits_for"] == [a["number"], b["number"]]
    assert _wait(client, h, card, b["number"]).json()["waits_for"] == [b["number"]]
    assert _wait(client, h, card).json()["waits_for"] == []
    events = [e for e in client.get(f"/board/tasks/{card['id']}/history", headers=h).json()["events"]
              if e["field"] == "waits_for"]
    both = f"XT-{a['number']}, XT-{b['number']}"
    assert [(e["old"], e["new"]) for e in events] == [
        (None, both), (both, f"XT-{b['number']}"), (f"XT-{b['number']}", None)]


def test_links_refuse_unknown_cards_and_circles_and_change_nothing(client, board):
    h = _login(client)
    a, b, c = (_add(client, h, t) for t in "ABC")
    assert _wait(client, h, a, b["number"]).status_code == 200
    assert _wait(client, h, b, c["number"]).status_code == 200
    assert _wait(client, h, a, a["number"]).status_code == 409
    assert _wait(client, h, c, a["number"]).status_code == 409
    r = client.patch(f"/board/tasks/{a['id']}", json={"title": "Lost", "waits_for": [999]}, headers=h)
    assert r.status_code == 409
    cards = {t["id"]: t for t in client.get("/board/tasks", headers=h).json()["tasks"]}
    assert cards[a["id"]]["title"] == "A" and cards[a["id"]]["waits_for"] == [b["number"]]
    assert cards[c["id"]]["waits_for"] == []


def test_the_duty_agent_links_damirs_cards_only(client, board):
    h, duty = _login(client), _login(client, "dezhurny", "duty-secret-password-9012")
    mine, alex = _add(client, h, "Mine", assignee="damir"), _add(client, h, "His", assignee="alex")
    assert _wait(client, duty, mine, alex["number"]).status_code == 200
    assert _wait(client, duty, alex, mine["number"]).status_code == 403


def test_a_board_file_without_links_opens_with_its_cards(client, board):
    h = _login(client)
    card = _add(client, h, "Old")
    with sqlite3.connect(board / "board" / "board.sqlite3") as conn:
        conn.execute("DROP TABLE links")
    tasks = client.get("/board/tasks", headers=h).json()["tasks"]
    assert [(t["id"], t["title"], t["waits_for"]) for t in tasks] == [(card["id"], "Old", [])]
