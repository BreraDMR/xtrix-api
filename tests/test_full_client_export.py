"""D8: the client export carries the salon's data on each client - tags, marketing consent, loyalty - in one file.

Consent is the owner's (like the consent screen), so staff exports leave those columns out.
"""
import csv
import io
from decimal import Decimal

from openpyxl import load_workbook

from app.api.core import campaign_service
from app.db.models.client_business_relation import ClientBusinessRelation
from app.db.models.client_cashback_balance import ClientCashbackBalance
from app.db.models.loyalty_program import LoyaltyLevel, LoyaltyProgram
from app.db.models.user import User

CONSENT = ("Marketing Consent", "Marketing Consent Since")


def _salon(client, db, make_user, headers_for, name):
    owner = make_user("business_owner", full_name=f"{name} Owner", email=f"{name.lower()}.export@example.com")
    h = headers_for(owner)
    bid = client.post("/businesses/", json={"name": f"{name} Salon", "business_type": "salon"}, headers=h).json()["id"]
    ids = [client.post("/clients/", json={"full_name": f"{name} {i}"}, headers=h).json()["id"] for i in range(2)]
    client.put(f"/clients/{ids[0]}/profile", json={"tags": ["vip", "nails"]}, headers=h)
    program = LoyaltyProgram(business_id=bid, is_active=True, use_levels=True)
    db.add(program)
    db.flush()
    level = LoyaltyLevel(program_id=program.id, name="Gold", level_number=2, min_spending=1000)
    db.add(level)
    db.flush()
    relation = db.query(ClientBusinessRelation).filter_by(client_id=ids[0], business_id=bid).one()
    relation.loyalty_points, relation.loyalty_level_id = 120, level.id
    db.add(ClientCashbackBalance(business_id=bid, client_id=ids[0], currency="CZK", balance=Decimal("50.50")))
    db.add(ClientCashbackBalance(business_id=bid, client_id=ids[0], currency="EUR", balance=Decimal("2")))
    consent = campaign_service.record_consent(db, business_id=bid, client_id=ids[0], source="public_booking")
    campaign_service.record_consent(db, business_id=bid, client_id=ids[1], source="waitlist")
    campaign_service.revoke_consent(db, campaign_service.subscribed_consent(db, bid, ids[1]), source="unsubscribe_link")
    db.commit()
    return {"headers": h, "business_id": bid, "ids": ids, "since": consent.subscribed_at.date().isoformat()}


def _rows(response):
    assert response.status_code == 200, response.text
    return {row["Full Name"]: row for row in csv.DictReader(io.StringIO(response.content.decode("utf-8-sig")))}


def test_the_csv_has_tags_consent_and_loyalty(client, db, make_user, headers_for):
    salon = _salon(client, db, make_user, headers_for, "Fullexport")
    rows = _rows(client.get("/clients/export/csv", headers=salon["headers"]))
    first, second = rows["Fullexport 0"], rows["Fullexport 1"]
    assert first["Tags"] == "vip, nails"
    assert first["Marketing Consent"] == "subscribed" and first["Marketing Consent Since"].startswith(salon["since"])
    assert second["Marketing Consent"] == "unsubscribed" and second["Marketing Consent Since"]
    assert first["Loyalty Points"] == "120" and first["Loyalty Level"] == "Gold"
    assert first["Cashback"] == "50.50 CZK; 2.00 EUR"
    assert second["Tags"] == "" and second["Loyalty Level"] == "" and second["Cashback"] == ""


def test_the_excel_has_them_too(client, db, make_user, headers_for):
    salon = _salon(client, db, make_user, headers_for, "Fullexcel")
    response = client.get("/clients/export/excel", headers=salon["headers"])
    assert response.status_code == 200, response.text
    header = [cell.value for cell in load_workbook(io.BytesIO(response.content)).active[1]]
    for name in ("Tags", *CONSENT, "Loyalty Points", "Loyalty Level", "Cashback"):
        assert name in header


def test_staff_get_no_consent_columns_and_another_salon_sees_none_of_it(client, db, make_user, headers_for):
    salon = _salon(client, db, make_user, headers_for, "Fullstaff")
    employee = client.post("/employees/create-with-user", json={"full_name": "Export Staff",
                                                                "email": "export.staff@example.com"},
                           headers=salon["headers"]).json()
    staff = headers_for(db.get(User, employee["employee_user_id"]))
    response = client.get("/clients/export/csv", headers=staff)
    assert response.status_code == 200, response.text
    header = next(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
    assert "Tags" in header and not set(CONSENT) & set(header)

    other = _salon(client, db, make_user, headers_for, "Fullother")
    rows = _rows(client.get("/clients/export/csv", headers=other["headers"]))
    assert "Fullstaff 0" not in rows
