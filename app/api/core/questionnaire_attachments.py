"""Private questionnaire files: server-chosen keys, bounded type and size, kept on the server disk.

Files live under settings.files_dir (a Docker volume in production, part of the backup). Nothing
is served from that folder directly: the guest uploads through the API with the questionnaire
token, staff download through the API after the visit access check. Every later action uses
the attachment id, so a storage key from a request is never trusted.
"""
import os
from pathlib import Path
from typing import BinaryIO
from uuid import uuid4

from app.api.core.config import settings

MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
MAX_ATTACHMENTS_PER_VISIT = 5
# a reservation nobody uploaded into for this long is dropped
UPLOAD_URL_TTL = 900
CHUNK = 64 * 1024

CONTENT_TYPE_EXTENSIONS = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "application/pdf": ".pdf",
}
ALLOWED_CONTENT_TYPES = frozenset(CONTENT_TYPE_EXTENSIONS)


class UploadsUnavailable(Exception):
    """No files folder configured, or the disk failed us."""


class AttachmentTooLarge(Exception):
    pass


class AttachmentInvalid(Exception):
    """The bytes are not the type that was reserved."""


def sanitize_filename(name: str) -> str:
    base = name.replace("\\", "/").rsplit("/", 1)[-1].strip()
    cleaned = "".join(char for char in base if ord(char) >= 32 and ord(char) != 127)
    return (cleaned.strip(". ") or "file")[:255]


def build_storage_key(business_id: int, visit_id: int, content_type: str) -> str:
    extension = CONTENT_TYPE_EXTENSIONS[content_type]
    return f"questionnaires/{business_id}/{visit_id}/{uuid4().hex}{extension}"


def ensure_storage() -> Path:
    """The files folder, or UploadsUnavailable when none is configured or it cannot be written."""
    if not settings.files_dir:
        raise UploadsUnavailable
    root = Path(settings.files_dir)
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError:
        raise UploadsUnavailable
    if not os.access(root, os.W_OK):
        raise UploadsUnavailable
    return root


def path_for(key: str) -> Path:
    root = ensure_storage().resolve()
    path = (root / key).resolve()
    # keys are made here, but a path never leaves the folder whatever the row says
    if root not in path.parents:
        raise UploadsUnavailable
    return path


def sniff(head: bytes) -> str | None:
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head.startswith(b"%PDF-"):
        return "application/pdf"
    return None


def store(key: str, content_type: str, source: BinaryIO) -> int:
    """Write the upload to its key; returns the size. Nothing is left behind on refusal."""
    target = path_for(key)
    tmp = target.with_name(f".{target.name}.part")
    size = 0
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp, "wb") as out:
            head = source.read(16)
            if sniff(head) != content_type:
                raise AttachmentInvalid
            while head:
                size += len(head)
                if size > MAX_ATTACHMENT_BYTES:
                    raise AttachmentTooLarge
                out.write(head)
                head = source.read(CHUNK)
        os.replace(tmp, target)
    except OSError:
        raise UploadsUnavailable
    finally:
        tmp.unlink(missing_ok=True)
    return size


def stored_path(key: str) -> Path | None:
    path = path_for(key)
    return path if path.is_file() else None


def remove(key: str) -> None:
    try:
        path_for(key).unlink(missing_ok=True)
    except (OSError, UploadsUnavailable):
        pass
