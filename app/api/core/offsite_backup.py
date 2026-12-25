"""XT-1000 (B4): a nightly copy of the database outside the server, through the Xtrix Telegram bot.

pg_dump (custom format, already compressed) -> encrypted to BACKUP_PUBLIC_KEY (X25519 + HKDF-SHA256 + AES-256-GCM;
the private key that opens it is kept by Damir and Alex, never on the server) -> parts of BACKUP_PART_MB (45 MB by
default, under the Bot API's 50 MB file limit) -> sendDocument to BACKUP_TELEGRAM_CHAT_ID with TELEGRAM_BOT_TOKEN.
Without the token, the chat or the public key nothing is made or sent. Once a night from BACKUP_HOUR_UTC; a failed
copy is retried on the next worker round and told once a day through the existing platform alert.

Restore: download every part of one night, then `python scripts/offsite_backup.py decrypt --key-file KEY part...
-o copy.dump` and `pg_restore --no-owner --no-privileges -d <database> copy.dump`.
"""
import base64
import hashlib
import os
import subprocess
from datetime import datetime
from typing import Optional
from urllib.parse import unquote, urlparse

import httpx
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.api.core.logger import logger

MAGIC = b"XTBK1\n"
KIND = "offsite_backup"
RAW = dict(encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw)


class BackupError(Exception):
    pass


# --- keys and encryption -------------------------------------------------------------------------

def generate_keypair() -> tuple[str, str]:
    """(private, public), base64 of the raw X25519 keys. The private one never goes to the server."""
    private = X25519PrivateKey.generate()
    raw_private = private.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                        serialization.NoEncryption())
    return base64.b64encode(raw_private).decode(), base64.b64encode(private.public_key().public_bytes(**RAW)).decode()


def _key(shared: bytes, ephemeral: bytes, recipient: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                info=b"xtrix-backup-v1" + ephemeral + recipient).derive(shared)


def encrypt(data: bytes, public_key_b64: str) -> bytes:
    try:
        recipient = base64.b64decode(public_key_b64.strip(), validate=True)
        recipient_key = X25519PublicKey.from_public_bytes(recipient)
    except ValueError as exc:
        raise BackupError("BACKUP_PUBLIC_KEY is not a base64 X25519 public key") from exc
    ephemeral = X25519PrivateKey.generate()
    ephemeral_public = ephemeral.public_key().public_bytes(**RAW)
    nonce = os.urandom(12)
    sealed = AESGCM(_key(ephemeral.exchange(recipient_key), ephemeral_public, recipient)).encrypt(nonce, data, MAGIC)
    return MAGIC + ephemeral_public + nonce + sealed


def decrypt(blob: bytes, private_key_b64: str) -> bytes:
    if not blob.startswith(MAGIC) or len(blob) < len(MAGIC) + 32 + 12 + 16:
        raise BackupError("not an Xtrix backup")
    try:
        private = X25519PrivateKey.from_private_bytes(base64.b64decode(private_key_b64.strip(), validate=True))
    except ValueError as exc:
        raise BackupError("the key is not a base64 X25519 private key") from exc
    start = len(MAGIC)
    ephemeral_public, nonce, sealed = blob[start:start + 32], blob[start + 32:start + 44], blob[start + 44:]
    recipient = private.public_key().public_bytes(**RAW)
    shared = private.exchange(X25519PublicKey.from_public_bytes(ephemeral_public))
    try:
        return AESGCM(_key(shared, ephemeral_public, recipient)).decrypt(nonce, sealed, MAGIC)
    except InvalidTag as exc:
        raise BackupError("wrong key or a damaged copy") from exc


def split(data: bytes, part_bytes: int) -> list[bytes]:
    return [data[i:i + part_bytes] for i in range(0, len(data), part_bytes)] or [b""]


# --- dump and delivery ---------------------------------------------------------------------------

def dump(database_url: str) -> bytes:
    """pg_dump in custom format; the password goes through the environment, never on the command line."""
    url = urlparse(database_url.replace("postgresql+psycopg2://", "postgresql://"))
    env = {**os.environ, "PGPASSWORD": unquote(url.password or "")}
    bare = url._replace(netloc=f"{unquote(url.username or '')}@{url.hostname}:{url.port or 5432}").geturl()
    done = subprocess.run(["pg_dump", "--format=custom", "--no-owner", "--no-privileges", f"--dbname={bare}"],
                          capture_output=True, env=env, timeout=1800)
    if done.returncode != 0:
        raise BackupError(f"pg_dump failed: {done.stderr.decode(errors='replace')[-300:]}")
    return done.stdout


def configured() -> bool:
    return bool(settings.telegram_bot_token.get_secret_value().strip() and settings.backup_telegram_chat_id.strip()
                and settings.backup_public_key.strip())


def _send(parts: list[bytes], stamp: str, digest: str, total: int, transport=None) -> None:
    token = settings.telegram_bot_token.get_secret_value().strip()
    with httpx.Client(transport=transport, timeout=300) as client:
        for number, part in enumerate(parts, 1):
            caption = (f"Xtrix backup {stamp} UTC · part {number}/{len(parts)} · {total} bytes · "
                       f"sha256 {digest[:16]} · encrypted")
            response = client.post(f"https://api.telegram.org/bot{token}/sendDocument",
                                   data={"chat_id": settings.backup_telegram_chat_id.strip(), "caption": caption},
                                   files={"document": (f"xtrix-{stamp.replace(' ', '-').replace(':', '')}.dump.enc"
                                                       f".{number:03d}", part, "application/octet-stream")})
            body = response.json() if response.headers.get("content-type", "").startswith("application/json") else {}
            if response.status_code != 200 or not body.get("ok"):
                raise BackupError(f"Telegram refused part {number}: HTTP {response.status_code}")


def document_bytes(request_body: bytes) -> bytes:
    """The file inside a sendDocument multipart body (for checks; a real restore downloads the parts)."""
    boundary = request_body.split(b"\r\n", 1)[0]
    for chunk in request_body.split(boundary):
        head, _, rest = chunk.partition(b"\r\n\r\n")
        if b'name="document"' in head:
            return rest[:-2] if rest.endswith(b"\r\n") else rest
    raise BackupError("no document in the request")


def run_backup(*, transport=None, now: Optional[datetime] = None) -> dict:
    if not configured():
        return {"status": "disabled"}
    stamp = (now or utcnow()).strftime("%Y-%m-%d %H:%M")
    blob = encrypt(dump(settings.database_url), settings.backup_public_key)
    parts = split(blob, settings.backup_part_mb * 1024 * 1024)
    _send(parts, stamp, hashlib.sha256(blob).hexdigest(), len(blob), transport)
    return {"status": "sent", "parts": len(parts), "bytes": len(blob)}


def run_scheduled(*, now: Optional[datetime] = None, transport=None) -> dict:
    """Worker job: once a night from BACKUP_HOUR_UTC, retried each round until it goes through."""
    if not configured():
        return {"status": "disabled"}
    now = now or utcnow()
    if now.hour < settings.backup_hour_utc:
        return {"status": "not_yet"}
    from app.api.core import telegram_bot
    from app.api.core.sent_log import mark_sent, was_sent
    from app.db.session import SessionLocal
    day = now.date().isoformat()
    db = SessionLocal()
    try:
        if was_sent(db, KIND, day):
            return {"status": "done_today"}
        try:
            result = run_backup(transport=transport, now=now)
        except Exception as exc:
            logger.error(f"Offsite backup failed: {exc}")
            db.rollback()
            telegram_bot.queue_platform_alert(db, f"Xtrix: the nightly backup copy failed ({day}): {exc}"[:500],
                                              key=f"{KIND}:{day}")
            db.commit()
            return {"status": "failed", "error": str(exc)[:300]}
        mark_sent(db, KIND, day)
        return result
    finally:
        db.close()
