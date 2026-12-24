"""The internal task board (/board): two fixed logins from env, cards in a SQLite file under files_dir."""
import sqlite3

import pytest

from app.api.core.config import settings


@pytest.fixture
def board(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "files_dir", str(tmp_path))
    monkeypatch.setattr(settings, "board_damir_password", "damir-secret-password-1234")
    monkeypatch.setattr(settings, "board_alex_password", "alex-secret-password-5678")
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


def test_a_card_has_exactly_one_topic_from_the_fixed_list(client, board):
    h = _login(client)
    card = _add(client, h, "topic", topic="legal")
    assert card["topic"] == "legal"
    assert client.post("/board/tasks", json={"title": "x"}, headers=h).status_code == 422
    assert client.post("/board/tasks", json={"title": "x", "topic": "music"}, headers=h).status_code == 422
    r = client.patch(f"/board/tasks/{card['id']}", json={"topic": "infra"}, headers=h)
    assert r.status_code == 200 and r.json()["topic"] == "infra"
    assert client.patch(f"/board/tasks/{card['id']}", json={"topic": None}, headers=h).status_code == 422
