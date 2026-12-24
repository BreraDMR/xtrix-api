"""A questionnaire signature: drawn by the guest, stored as a small PNG data URL."""
import base64
import random
import struct
import zlib

from app.db.models.questionnaire_response import QuestionnaireResponse
from tests.test_questionnaires import _guest, _ok, _salon

TEMPLATES = "/businesses/me/questionnaires/"
ANSWERS_URL = "/public/questionnaires/answers"


def _png(width=40, height=20, noise=0) -> bytes:
    # noise=0 is a flat, tiny image; any other seed is incompressible, like a busy drawing
    rows = random.Random(noise)
    raw = b"".join(b"\x00" + (rows.randbytes(width) if noise else bytes(width)) for _ in range(height))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def _data_url(data: bytes, kind="image/png") -> str:
    return f"data:{kind};base64,{base64.b64encode(data).decode()}"


def _form(client, salon, fields):
    template = _ok(client.post(TEMPLATES, json={"name": "Consent", "fields": fields}, headers=salon["headers"]), "t")
    _ok(client.post(f"{TEMPLATES}{template['id']}/publish", json={"service_id": salon["service"]["id"]},
                    headers=salon["headers"]), "publish")
    token = _ok(client.post(f"/visits/{salon['visit']['id']}/questionnaire-token", headers=salon["headers"]), "tok")
    return _guest(token["token"])


def test_signature_field_is_a_template_type(client, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Sign")
    fields = [{"key": "signature", "label": "Signature", "type": "signature", "required": True}]
    template = _ok(client.post(TEMPLATES, json={"name": "Consent", "fields": fields}, headers=salon["headers"]), "t")
    assert template["fields"][0]["type"] == "signature"


def test_signature_answer_must_be_a_bounded_png(client, db, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Sign")
    guest = _form(client, salon, [
        {"key": "notes", "label": "Notes", "type": "text"},
        {"key": "signature", "label": "Signature", "type": "signature", "required": True},
    ])
    png = _png()
    cases = [
        (None, "required"),
        ("", "required"),
        ("hello", "invalid_signature"),
        (True, "invalid_signature"),
        (_data_url(png, "image/jpeg"), "invalid_signature"),
        (_data_url(b"not a png at all"), "invalid_signature"),
        ("data:image/png;base64,***", "invalid_signature"),
        (_data_url(_png(400, 300, noise=1)), "signature_too_large"),
    ]
    for value, code in cases:
        response = client.post(ANSWERS_URL, json={"health_consent": True, "answers": {"signature": value}}, headers=guest)
        assert response.status_code == 422, (code, response.text[:200])
        assert response.json()["error"]["detail"]["fields"]["signature"] == code, code

    # a real drawing is far above the 20 000 character text budget and still fits
    big = _png(200, 120, noise=3)
    assert len(_data_url(big)) > 20_000
    answers = {"notes": "ok", "signature": _data_url(big)}
    _ok(client.post(ANSWERS_URL, json={"health_consent": True, "answers": answers}, headers=guest), "answers")
    db.expire_all()
    stored = db.query(QuestionnaireResponse).filter_by(visit_id=salon["visit"]["id"]).one()
    assert stored.answers["signature"] == _data_url(big)

    staff = _ok(client.get(f"/visits/{salon['visit']['id']}/questionnaire", headers=salon["headers"]), "staff")
    assert staff["answers"]["signature"].startswith("data:image/png;base64,")
