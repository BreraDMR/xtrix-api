"""I5a: where a visit came from - online booking (with the UTM of its link), the CRM, an import - and a report.

Old visits have no source (null = unknown); the report shows them as their own row, never guessed.
"""
from datetime import datetime, timedelta
from decimal import Decimal

from app.db.models.visit import Visit
from tests.test_public_booking_acceptance import _body, _book, _local_utc, _ok, _salon


def _report(client, salon, **params):
    day = datetime.utcnow().date()
    params = {"date_from": (day - timedelta(days=30)).isoformat(), "date_to": (day + timedelta(days=30)).isoformat(),
              **params}
    return client.get("/analytics/sources", params=params, headers=salon["headers"])


def test_online_bookings_keep_their_utm_and_crm_visits_are_staff(client, make_user, headers_for, db):
    salon = _salon(client, make_user, headers_for, "Sourced")
    noon, _ = _local_utc(hour=12)
    two, _ = _local_utc(hour=14)
    first = _ok(_book(client, salon, _body(salon, noon, "source-one-1", utm_source="instagram", utm_medium="social",
                                           utm_campaign="spring")), "utm booking")
    _ok(_book(client, salon, _body(salon, two, "source-two-2", email="plain@example.com")), "plain booking")
    start = (datetime.utcnow() - timedelta(days=1)).replace(microsecond=0)
    crm = _ok(client.post("/visits/", json={
        "client_id": db.query(Visit).filter(Visit.id == first["id"]).one().client_id,
        "specialist_id": salon["owner"].id, "date_start": start.isoformat(),
        "date_end": (start + timedelta(hours=1)).isoformat(), "service_name": "Cut", "price": 400,
        "status": "completed"}, headers=salon["headers"]), "crm visit")
    db.expire_all()
    online = db.query(Visit).filter(Visit.id == first["id"]).one()
    assert (online.source, online.utm_source, online.utm_medium, online.utm_campaign) == \
        ("online", "instagram", "social", "spring")
    assert db.query(Visit).filter(Visit.id == crm["id"]).one().source == "staff"


def test_utm_values_are_bounded(client, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Bounded")
    noon, _ = _local_utc(hour=12)
    too_long = _book(client, salon, _body(salon, noon, "source-long-1", utm_campaign="x" * 101))
    assert too_long.status_code == 422


def test_the_report_counts_visits_and_revenue_by_source_and_campaign(client, make_user, headers_for, db):
    salon = _salon(client, make_user, headers_for, "Report")
    noon, _ = _local_utc(hour=12)
    booked = _ok(_book(client, salon, _body(salon, noon, "report-one-1", utm_source="google", utm_campaign="brand")), "b")
    visit = db.query(Visit).filter(Visit.id == booked["id"]).one()
    visit.status, visit.price, visit.currency_snapshot = "completed", 650, "EUR"
    legacy = Visit(client_id=visit.client_id, specialist_id=salon["owner"].id, business_id=visit.business_id,
                   date_start=visit.date_start - timedelta(days=1), status="completed", price=100,
                   currency_snapshot="EUR")
    db.add(legacy)
    db.commit()
    body = _ok(_report(client, salon), "report")
    rows = {(row["source"], row["utm_source"], row["utm_campaign"]): row for row in body["rows"]}
    google = rows[("online", "google", "brand")]
    assert google["visits"] == 1 and google["completed"] == 1
    assert [(item["currency"], Decimal(str(item["amount"]))) for item in google["revenue"]] == [("EUR", Decimal("650"))]
    unknown = rows[(None, None, None)]
    assert unknown["visits"] == 1 and Decimal(str(unknown["revenue"][0]["amount"])) == Decimal("100")


def test_the_report_is_for_those_who_see_finances(client, make_user, headers_for, db):
    salon = _salon(client, make_user, headers_for, "Private")
    from app.db.models.user import User
    staff = db.query(User).filter(User.id == salon["employee_id"]).one()
    assert client.get("/analytics/sources", headers=headers_for(staff)).status_code == 403
    other = make_user("business_owner")
    _ok(client.post("/businesses/", json={"name": "Other", "business_type": "salon"}, headers=headers_for(other)), "other")
    assert _ok(client.get("/analytics/sources", headers=headers_for(other)), "other report")["rows"] == []
