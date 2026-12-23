"""A filled questionnaire as a PDF for the salon: same access as reading the answers."""
from tests.test_questionnaire_signature import ANSWERS_URL, _data_url, _form, _png
from tests.test_questionnaires import _ok, _salon

FIELDS = [
    {"key": "allergy", "label": "Allergie na latex", "type": "text"},
    {"key": "skin", "label": "Typ pleti", "type": "single_choice",
     "options": [{"value": "dry", "label": "Suchá"}, {"value": "oily", "label": "Mastná"}]},
    {"key": "agree", "label": "Souhlasím", "type": "boolean", "required": True},
    {"key": "signature", "label": "Podpis", "type": "signature", "required": True},
]


def _pdf_text(content: bytes) -> str:
    """Uncompressed PDFs keep the text in plain streams; good enough to look for words."""
    return content.decode("latin-1")


def test_owner_downloads_the_filled_questionnaire_as_pdf(client, make_user, headers_for, monkeypatch):
    from app.api.core import questionnaire_pdf
    monkeypatch.setattr(questionnaire_pdf, "COMPRESS", False)
    salon = _salon(client, make_user, headers_for, "Pdf")
    guest = _form(client, salon, FIELDS)
    _ok(client.post(ANSWERS_URL, json={"health_consent": True, "answers": {
        "allergy": "ano", "skin": "dry", "agree": True, "signature": _data_url(_png(120, 40, noise=5)),
    }}, headers=guest), "answers")

    response = client.get(f"/visits/{salon['visit']['id']}/questionnaire/pdf", headers=salon["headers"])
    assert response.status_code == 200, response.text[:300]
    assert response.headers["content-type"] == "application/pdf"
    assert "attachment" in response.headers["content-disposition"]
    assert response.headers["cache-control"] == "no-store"
    assert response.content.startswith(b"%PDF")
    text = _pdf_text(response.content)
    assert "/Subtype /Image" in text  # the drawn signature is embedded as a picture


def test_pdf_follows_the_answers_access(client, make_user, headers_for):
    alpha = _salon(client, make_user, headers_for, "Alpha")
    beta = _salon(client, make_user, headers_for, "Beta")
    url = f"/visits/{alpha['visit']['id']}/questionnaire/pdf"
    # nothing answered yet
    assert client.get(url, headers=alpha["headers"]).status_code == 404
    guest = _form(client, alpha, FIELDS[:3])
    _ok(client.post(ANSWERS_URL, json={"health_consent": True, "answers": {"agree": False}}, headers=guest), "answers")
    assert client.get(url, headers=alpha["headers"]).status_code == 200
    assert client.get(url, headers=beta["headers"]).status_code in (403, 404)
    assert client.get(url).status_code == 401


def test_answers_are_written_as_people_read_them():
    from app.api.core.questionnaire_pdf import answer_rows
    rows = answer_rows(FIELDS, {"allergy": "ano", "skin": "dry", "agree": True, "signature": "data:image/png;base64,AA=="}, "cs")
    assert rows == [
        ("Allergie na latex", "ano", None),
        ("Typ pleti", "Suchá", None),
        ("Souhlasím", "Ano", None),
        ("Podpis", "", "data:image/png;base64,AA=="),
    ]
    blank = answer_rows(FIELDS, {"agree": False}, "en")
    assert blank[0] == ("Allergie na latex", "—", None)
    assert blank[2] == ("Souhlasím", "No", None)
    assert blank[3] == ("Podpis", "—", None)
