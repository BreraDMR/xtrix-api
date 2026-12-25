"""Internal task board for the two developers and the duty agent, behind its own logins.

Cards sit in a SQLite file under files_dir (the backed-up volume), not in the salon database:
the board is not part of the product and needs no migration. There is no delete on purpose -
finished work stays in Done. With no passwords in env the whole board answers 404.
"""
import base64
import hmac
import sqlite3
from contextlib import contextmanager
import datetime as dt
from datetime import timedelta
from pathlib import Path
from typing import Literal, Optional, get_args

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, field_validator

from app.api.core.config import settings
from app.api.middleware.rate_limit import LOGIN_LIMIT, limiter
from app.api.private_routes import NoStoreRoute
from app.api.core.clock import utcnow

Status = Literal["todo", "in_progress", "in_testing", "ready_to_release", "release", "done"]
Assignee = Literal["damir", "alex"]
# the duty agent signs its own moves and comments but owns no cards: it works on Damir's
Author = Literal["damir", "alex", "dezhurny"]
Priority = Literal["rush", "high", "medium", "low"]
_DUTY = "dezhurny"
_DUTY_STOPS_AT = ("release", "done")
# fixed list, the web keeps the labels: one topic per card or none
Topic = Literal["backend", "web", "app", "comms", "ai", "money", "legal", "infra", "business"]

_AUDIENCE = "xtrix-board"
_TOKEN_DAYS = 30
_bearer = HTTPBearer(auto_error=False)


def _passwords() -> dict[str, str]:
    return {"damir": settings.board_damir_password, "alex": settings.board_alex_password,
            _DUTY: settings.board_dezhurny_password}


def _password_mark(username: Optional[str]) -> str:
    # goes into the token, so a changed password closes the sessions opened with the old one
    password = _passwords().get(username) or ""
    return hmac.new(settings.jwt_secret.encode(), f"board:{username}:{password}".encode(), "sha256").hexdigest()[:24]


def _board_enabled() -> None:
    if not any(_passwords().values()):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")


router = APIRouter(route_class=NoStoreRoute, dependencies=[Depends(_board_enabled)])


def _db_path() -> Path:
    if not settings.files_dir:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Board storage is not configured")
    folder = Path(settings.files_dir) / "board"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "board.sqlite3"


def _add_column(conn: sqlite3.Connection, name: str, kind: str) -> None:
    try:
        conn.execute(f"ALTER TABLE tasks ADD COLUMN {name} {kind}")
    except sqlite3.OperationalError as error:
        # two first requests at once: the other one has just added it
        if "duplicate column" not in str(error):
            raise


@contextmanager
def _db():
    conn = sqlite3.connect(_db_path(), timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS tasks ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " title TEXT NOT NULL,"
            " details TEXT NOT NULL DEFAULT '',"
            " assignee TEXT,"
            " date TEXT,"
            " status TEXT NOT NULL,"
            " position INTEGER NOT NULL,"
            " number INTEGER NOT NULL UNIQUE,"
            " topic TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS comments ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " task_id INTEGER NOT NULL REFERENCES tasks(id),"
            " author TEXT NOT NULL,"
            " body TEXT NOT NULL,"
            " created_at TEXT NOT NULL)"
        )
        conn.execute("CREATE INDEX IF NOT EXISTS comments_task ON comments (task_id, id)")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS events ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " task_id INTEGER NOT NULL REFERENCES tasks(id),"
            " author TEXT NOT NULL,"
            " created_at TEXT NOT NULL,"
            " field TEXT NOT NULL,"
            " old TEXT,"
            " new TEXT)"
        )
        conn.execute("CREATE INDEX IF NOT EXISTS events_task ON events (task_id, id)")
        # "this card waits for that one", many to many
        conn.execute(
            "CREATE TABLE IF NOT EXISTS links ("
            " task_id INTEGER NOT NULL REFERENCES tasks(id),"
            " waits_for_id INTEGER NOT NULL REFERENCES tasks(id),"
            " PRIMARY KEY (task_id, waits_for_id))"
        )
        # the file on prod is older than these two
        known = {column["name"] for column in conn.execute("PRAGMA table_info(tasks)")}
        for name, kind in (("priority", "TEXT NOT NULL DEFAULT 'medium'"), ("created_by", "TEXT")):
            if name not in known:
                _add_column(conn, name, kind)
        with conn:
            yield conn
    finally:
        conn.close()


class BoardLogin(BaseModel):
    username: str = Field(max_length=50)
    password: str = Field(max_length=200)


class BoardSession(BaseModel):
    access_token: str
    username: Author


class BoardTask(BaseModel):
    id: int
    # permanent, shown as XT-<number>; seeded cards bring theirs, new ones take the next
    number: int
    title: str
    details: str
    assignee: Optional[Assignee]
    date: Optional[dt.date]
    status: Status
    topic: Optional[Topic]
    priority: Priority
    position: int
    # empty on the cards that came with the first upload
    created_by: Optional[Author]
    comments_count: int = 0
    # numbers (XT-...) of the cards this one waits for, finished ones too: the web looks at their column
    waits_for: list[int] = []


class BoardTaskList(BaseModel):
    tasks: list[BoardTask]


class BoardTaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    details: str = Field("", max_length=5000)
    assignee: Optional[Assignee] = None
    date: Optional[dt.date] = None
    status: Status = "todo"
    topic: Optional[Topic] = None
    priority: Priority = "medium"
    waits_for: list[int] = Field(default_factory=list, max_length=50)

    @field_validator("title")
    @classmethod
    def _title_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Title is required")
        return value


class BoardTaskUpdate(BaseModel):
    title: Optional[str] = Field(None, min_length=1, max_length=300)
    details: Optional[str] = Field(None, max_length=5000)
    assignee: Optional[Assignee] = None
    date: Optional[dt.date] = None
    status: Optional[Status] = None
    # null takes the topic off
    topic: Optional[Topic] = None
    priority: Optional[Priority] = None
    # the whole new list of card numbers; left out means no change
    waits_for: Optional[list[int]] = Field(None, max_length=50)
    # index inside the (new) column; past the end means last
    position: Optional[int] = Field(None, ge=0)

    @field_validator("title")
    @classmethod
    def _title_not_blank(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and not value.strip():
            raise ValueError("Title is required")
        return value.strip() if value else value


class BoardComment(BaseModel):
    id: int
    author: Author
    body: str
    created_at: dt.datetime


class BoardCommentList(BaseModel):
    comments: list[BoardComment]


class BoardPeople(BaseModel):
    # data URLs: an <img> cannot send the board token, and the faces are not for the public site or repo
    photos: dict[Assignee, str]


class BoardEvent(BaseModel):
    id: int
    author: Author
    created_at: dt.datetime
    field: Literal["created", "title", "details", "assignee", "date", "topic", "priority", "status",
                   "waits_for"]
    old: Optional[str]
    new: Optional[str]


class BoardHistory(BaseModel):
    events: list[BoardEvent]


class BoardCommentCreate(BaseModel):
    body: str = Field(min_length=1, max_length=5000)

    @field_validator("body")
    @classmethod
    def _body_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Comment is empty")
        return value


def _board_user(credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer)) -> str:
    unauthorized = HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in to the board",
                                 headers={"WWW-Authenticate": "Bearer"})
    if credentials is None:
        raise unauthorized
    try:
        payload = jwt.decode(credentials.credentials, settings.jwt_secret, algorithms=[settings.jwt_algorithm],
                             audience=_AUDIENCE, options={"require": ["exp", "aud", "sub"]})
    except jwt.InvalidTokenError:
        raise unauthorized
    username = payload.get("sub")
    # a login whose password left env is closed at once, its old tokens too
    if payload.get("type") != "board" or not _passwords().get(username):
        raise unauthorized
    if not hmac.compare_digest(str(payload.get("pwd")), _password_mark(username)):
        raise unauthorized
    return username


_SELECT_TASKS = ("SELECT tasks.*, (SELECT COUNT(*) FROM comments WHERE comments.task_id = tasks.id)"
                 " AS comments_count,"
                 " (SELECT GROUP_CONCAT(other.number) FROM links JOIN tasks AS other ON other.id = links.waits_for_id"
                 " WHERE links.task_id = tasks.id) AS waits_for FROM tasks")


def _row(row: sqlite3.Row) -> BoardTask:
    # no topic is an empty string in the file, the column was NOT NULL from the start
    return BoardTask(**{**dict(row), "topic": row["topic"] or None, "waits_for": _numbers(row)})


def _numbers(row: sqlite3.Row) -> list[int]:
    return sorted(int(n) for n in (row["waits_for"] or "").split(",") if n)


def _log(conn: sqlite3.Connection, task_id: int, author: str, field: str, old=None, new=None) -> None:
    conn.execute("INSERT INTO events (task_id, author, created_at, field, old, new) VALUES (?, ?, ?, ?, ?, ?)",
                 (task_id, author, dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), field, old, new))


def _duty_may(user: str, *columns: Optional[str], assignee: Optional[str] = None) -> None:
    if user != _DUTY:
        return
    if any(column in _DUTY_STOPS_AT for column in columns):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Release and Done are moved by Damir")
    if assignee == "alex":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This card is Alex's, leave a comment instead")


def _task(conn: sqlite3.Connection, task_id: int) -> sqlite3.Row:
    row = conn.execute(f"{_SELECT_TASKS} WHERE id = ?", (task_id,)).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    return row


def _set_links(conn: sqlite3.Connection, task: sqlite3.Row, numbers: list[int], user: str) -> None:
    old, new = _numbers(task), sorted(set(numbers))
    if old == new:
        return
    # one writer at a time, or two people could close a circle from both ends
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    ids = {}
    for number in new:
        found = conn.execute("SELECT id FROM tasks WHERE number = ?", (number,)).fetchone()
        if found is None:
            raise HTTPException(status.HTTP_409_CONFLICT, f"There is no card XT-{number}")
        ids[number] = found["id"]
    for number, other in ids.items():
        # finished cards count too: they may be taken back
        circle = conn.execute(
            "WITH RECURSIVE chain(id) AS (SELECT ? UNION SELECT links.waits_for_id FROM links JOIN chain"
            " ON links.task_id = chain.id) SELECT 1 FROM chain WHERE id = ?", (other, task["id"])).fetchone()
        if circle:
            raise HTTPException(status.HTTP_409_CONFLICT, f"XT-{number} already waits for XT-{task['number']}")
    conn.execute("DELETE FROM links WHERE task_id = ?", (task["id"],))
    conn.executemany("INSERT INTO links (task_id, waits_for_id) VALUES (?, ?)",
                     [(task["id"], other) for other in ids.values()])
    told = [", ".join(f"XT-{n}" for n in side) or None for side in (old, new)]
    _log(conn, task["id"], user, "waits_for", *told)


def _renumber(conn: sqlite3.Connection, ids: list[int]) -> None:
    conn.executemany("UPDATE tasks SET position = ? WHERE id = ?", [(i, task_id) for i, task_id in enumerate(ids)])


def _column_ids(conn: sqlite3.Connection, column: str, without: int) -> list[int]:
    rows = conn.execute("SELECT id FROM tasks WHERE status = ? AND id != ? ORDER BY position, id", (column, without))
    return [r["id"] for r in rows]


@router.post("/login", response_model=BoardSession)
@limiter.limit(LOGIN_LIMIT)
def board_login(request: Request, body: BoardLogin):
    expected = _passwords().get(body.username, "")
    # compare even for an unknown login, so timing does not tell the logins apart
    matches = hmac.compare_digest(body.password.encode(), (expected or "\0" * 32).encode())
    if not expected or not matches:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong login or password")
    token = jwt.encode(
        {"sub": body.username, "type": "board", "pwd": _password_mark(body.username), "aud": _AUDIENCE, "exp": utcnow() + timedelta(days=_TOKEN_DAYS)},
        settings.jwt_secret, algorithm=settings.jwt_algorithm,
    )
    return BoardSession(access_token=token, username=body.username)


@router.get("/people", response_model=BoardPeople)
def board_people(_: str = Depends(_board_user)):
    folder = _db_path().parent / "photos"
    found = {who: folder / f"{who}.jpg" for who in get_args(Assignee)}
    return BoardPeople(photos={who: "data:image/jpeg;base64," + base64.b64encode(path.read_bytes()).decode()
                               for who, path in found.items() if path.is_file()})


@router.get("/tasks", response_model=BoardTaskList)
def board_tasks(_: str = Depends(_board_user)):
    with _db() as conn:
        rows = conn.execute(f"{_SELECT_TASKS} ORDER BY status, position, id").fetchall()
    return BoardTaskList(tasks=[_row(r) for r in rows])


@router.post("/tasks", response_model=BoardTask, status_code=status.HTTP_201_CREATED)
def board_add_task(body: BoardTaskCreate, user: str = Depends(_board_user)):
    _duty_may(user, body.status)
    with _db() as conn:
        conn.execute("UPDATE tasks SET position = position + 1 WHERE status = ?", (body.status,))
        cursor = conn.execute(
            "INSERT INTO tasks (title, details, assignee, date, status, topic, priority, created_by, position, number)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, (SELECT COALESCE(MAX(number), 0) + 1 FROM tasks))",
            (body.title, body.details, body.assignee, body.date.isoformat() if body.date else None, body.status,
             body.topic or "", body.priority, user),
        )
        _log(conn, cursor.lastrowid, user, "created")
        _set_links(conn, _task(conn, cursor.lastrowid), body.waits_for, user)
        row = _task(conn, cursor.lastrowid)
    return _row(row)


@router.patch("/tasks/{task_id}", response_model=BoardTask)
def board_update_task(task_id: int, body: BoardTaskUpdate, user: str = Depends(_board_user)):
    changes = body.model_dump(exclude_unset=True)
    with _db() as conn:
        current = _task(conn, task_id)
        target = changes.get("status") or current["status"]
        _duty_may(user, current["status"], target, assignee=current["assignee"])
        for field in ("title", "details", "assignee", "date", "topic", "priority"):
            if field not in changes:
                continue
            value = changes[field]
            if field in ("title", "details", "priority") and value is None:
                continue
            if field == "date" and value is not None:
                value = value.isoformat()
            if field == "topic":
                value = value or ""
            if value == current[field]:
                continue
            conn.execute(f"UPDATE tasks SET {field} = ? WHERE id = ?", (value, task_id))
            # only the fact for the text: a password pasted by mistake must not live on in the log
            told = (None, None) if field == "details" else (current[field] or None, value or None)
            _log(conn, task_id, user, field, *told)
        if changes.get("waits_for") is not None:
            _set_links(conn, current, changes["waits_for"], user)
        if target != current["status"] or changes.get("position") is not None:
            old_column = _column_ids(conn, current["status"], task_id)
            new_column = old_column if target == current["status"] else _column_ids(conn, target, task_id)
            index = changes.get("position")
            new_column.insert(len(new_column) if index is None else min(index, len(new_column)), task_id)
            conn.execute("UPDATE tasks SET status = ? WHERE id = ?", (target, task_id))
            if target != current["status"]:
                _renumber(conn, old_column)
                _log(conn, task_id, user, "status", current["status"], target)
            _renumber(conn, new_column)
        row = _task(conn, task_id)
    return _row(row)


@router.get("/tasks/{task_id}/comments", response_model=BoardCommentList)
def board_task_comments(task_id: int, _: str = Depends(_board_user)):
    with _db() as conn:
        _task(conn, task_id)
        rows = conn.execute("SELECT id, author, body, created_at FROM comments WHERE task_id = ? ORDER BY id",
                            (task_id,)).fetchall()
    return BoardCommentList(comments=[BoardComment(**dict(r)) for r in rows])


@router.post("/tasks/{task_id}/comments", response_model=BoardComment, status_code=status.HTTP_201_CREATED)
def board_add_comment(task_id: int, body: BoardCommentCreate, author: str = Depends(_board_user)):
    # no edit and no delete: what was said stays, like the cards themselves
    with _db() as conn:
        _task(conn, task_id)
        created_at = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        cursor = conn.execute("INSERT INTO comments (task_id, author, body, created_at) VALUES (?, ?, ?, ?)",
                              (task_id, author, body.body, created_at))
    return BoardComment(id=cursor.lastrowid, author=author, body=body.body, created_at=created_at)


@router.get("/tasks/{task_id}/history", response_model=BoardHistory)
def board_task_history(task_id: int, _: str = Depends(_board_user)):
    with _db() as conn:
        _task(conn, task_id)
        rows = conn.execute("SELECT id, author, created_at, field, old, new FROM events WHERE task_id = ? ORDER BY id",
                            (task_id,)).fetchall()
    return BoardHistory(events=[BoardEvent(**dict(r)) for r in rows])
