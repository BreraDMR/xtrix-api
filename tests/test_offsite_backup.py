"""XT-1000 (B4): a nightly copy of the database outside the server, through the Xtrix Telegram bot.

The dump holds the salons' clients, so it leaves only encrypted to a public key (the server never holds the key that
opens it), in parts under the Bot API's 50 MB file limit. Without the bot token, the chat or the public key nothing is
made or sent. A failed copy is told through the existing platform alert (no second alert mechanism). The copy is
restored from the encrypted parts into a fresh database to prove it."""
import subprocess
from datetime import datetime
from urllib.parse import urlparse

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import create_engine, text

from app.api.core import offsite_backup, telegram_bot
from app.api.core.config import settings


@pytest.fixture
def keys():
    return offsite_backup.generate_keypair()


@pytest.fixture
def configured(monkeypatch, keys):
    monkeypatch.setattr(settings, "telegram_bot_token", SecretStr("123:test-token"))
    monkeypatch.setattr(settings, "backup_telegram_chat_id", "-100500")
    monkeypatch.setattr(settings, "backup_public_key", keys[1])
    return keys


class FakeTelegram:
    def __init__(self, status=200):
        self.status = status
        self.documents = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/bot123:test-token/sendDocument"
        self.documents.append(request.read())
        return httpx.Response(self.status, json={"ok": self.status == 200})


def test_the_copy_opens_only_with_the_private_key(keys):
    private, public = keys
    blob = offsite_backup.encrypt(b"clients of the salon", public)
    assert b"clients of the salon" not in blob
    assert offsite_backup.decrypt(blob, private) == b"clients of the salon"
    other_private, _ = offsite_backup.generate_keypair()
    with pytest.raises(offsite_backup.BackupError):
        offsite_backup.decrypt(blob, other_private)
    with pytest.raises(offsite_backup.BackupError):
        offsite_backup.decrypt(blob[:-1] + bytes([blob[-1] ^ 1]), private)


def test_parts_stay_under_the_limit_and_join_back():
    data = bytes(range(256)) * 1000
    parts = offsite_backup.split(data, 10_000)
    assert all(len(part) <= 10_000 for part in parts) and len(parts) == 26
    assert b"".join(parts) == data


def test_nothing_is_made_without_the_bot_the_chat_or_the_key(monkeypatch, keys):
    monkeypatch.setattr(offsite_backup, "dump", lambda url: pytest.fail("dumped while off"))
    for token, chat, key in (("", "-1", keys[1]), ("1:t", "", keys[1]), ("1:t", "-1", "")):
        monkeypatch.setattr(settings, "telegram_bot_token", SecretStr(token))
        monkeypatch.setattr(settings, "backup_telegram_chat_id", chat)
        monkeypatch.setattr(settings, "backup_public_key", key)
        assert offsite_backup.run_backup() == {"status": "disabled"}


def test_the_encrypted_parts_go_to_the_chat_and_restore_into_a_fresh_database(db, configured, monkeypatch, tmp_path):
    private, _ = configured
    db.execute(text("CREATE TABLE IF NOT EXISTS xt1000_probe (id serial primary key, note text)"))
    db.execute(text("INSERT INTO xt1000_probe (note) VALUES ('Jana Novakova, allergy'), ('Petr')"))
    db.commit()
    monkeypatch.setattr(settings, "backup_part_mb", 1)
    fake = FakeTelegram()
    result = offsite_backup.run_backup(transport=httpx.MockTransport(fake), now=datetime(2026, 12, 25, 2, 0))
    assert result["status"] == "sent" and result["parts"] == len(fake.documents) >= 1
    assert all(b"Jana Novakova" not in body for body in fake.documents)

    # what arrived in the chat, back into one file, decrypted and restored
    parts = [offsite_backup.document_bytes(body) for body in fake.documents]
    dump = offsite_backup.decrypt(b"".join(parts), private)
    engine_url = settings.database_url
    admin = create_engine(engine_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text("DROP DATABASE IF EXISTS xt1000_restore"))
        conn.execute(text("CREATE DATABASE xt1000_restore"))
    target_engine_url = urlparse(engine_url)._replace(path="/xt1000_restore").geturl()
    target = target_engine_url.replace("postgresql+psycopg2://", "postgresql://")
    (tmp_path / "copy.dump").write_bytes(dump)
    done = subprocess.run(["pg_restore", "--no-owner", "--no-privileges", "-d", target, str(tmp_path / "copy.dump")],
                          check=False, capture_output=True)
    assert b"transaction_timeout" in done.stderr or done.returncode == 0, done.stderr[-500:]
    restored = create_engine(target_engine_url)
    with restored.connect() as conn:
        assert conn.execute(text("SELECT note FROM xt1000_probe ORDER BY id")).scalars().all() == ["Jana Novakova, allergy", "Petr"]
        assert conn.execute(text("SELECT count(*) FROM users")).scalar() == db.execute(text("SELECT count(*) FROM users")).scalar()
    restored.dispose()
    with admin.connect() as conn:
        conn.execute(text("DROP DATABASE xt1000_restore"))
    admin.dispose()
    db.execute(text("DROP TABLE xt1000_probe"))
    db.commit()


def test_once_a_night_and_a_failure_is_told_by_the_platform_alert(db, configured, monkeypatch):
    monkeypatch.setattr(settings, "backup_hour_utc", 2)
    monkeypatch.setattr(offsite_backup, "dump", lambda url: b"dump")
    told = []
    monkeypatch.setattr(telegram_bot, "queue_platform_alert", lambda db_, text_, key: told.append((text_, key)) or 1)
    before = datetime(2026, 12, 26, 1, 59)
    assert offsite_backup.run_scheduled(now=before, transport=httpx.MockTransport(FakeTelegram()))["status"] == "not_yet"
    night = datetime(2026, 12, 26, 2, 5)
    failed = offsite_backup.run_scheduled(now=night, transport=httpx.MockTransport(FakeTelegram(status=500)))
    assert failed["status"] == "failed" and told and told[0][1] == "offsite_backup:2026-12-26"
    assert offsite_backup.run_scheduled(now=night, transport=httpx.MockTransport(FakeTelegram()))["status"] == "sent"
    assert offsite_backup.run_scheduled(now=night, transport=httpx.MockTransport(FakeTelegram()))["status"] == "done_today"


def test_the_script_joins_the_downloaded_parts_and_decrypts(tmp_path, keys):
    import importlib.util
    spec = importlib.util.spec_from_file_location("offsite_cli", "scripts/offsite_backup.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    private, public = keys
    blob = offsite_backup.encrypt(b"pg dump bytes" * 100, public)
    for number, part in enumerate(offsite_backup.split(blob, 300), 1):
        (tmp_path / f"copy.enc.{number:03d}").write_bytes(part)
    (tmp_path / "private.key").write_text(private + "\n")
    parts = sorted(str(p) for p in tmp_path.glob("copy.enc.*"))
    assert cli.main(["decrypt", "--key-file", str(tmp_path / "private.key"), "-o", str(tmp_path / "out.dump"), *parts]) == 0
    assert (tmp_path / "out.dump").read_bytes() == b"pg dump bytes" * 100
