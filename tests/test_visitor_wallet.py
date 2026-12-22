"""Visitor wallet: points and certificates, only where the account holds a client grant."""
from decimal import Decimal

from app.api.core import visitor_sessions
from app.db.models.client import Client
from app.db.models.client_business_relation import ClientBusinessRelation
from app.db.models.visitor_account import VisitorAccount
from tests import test_visitor_history as base
from tests.test_client_portal_certificates import _certificate

world = base.world
URL = "/visitor/wallet"


def _headers(db, account_id):
    account = db.get(VisitorAccount, account_id)
    _row, raw = visitor_sessions.create_session(db, account)
    db.commit()
    return {"X-Visitor-Token": raw}


def _salon(world, key, name):
    return {"business": {"id": world[key], "name": name}}


def _points(db, world, business, points):
    relation = db.query(ClientBusinessRelation).filter_by(
        client_id=world["client"], business_id=world[business]).one()
    relation.loyalty_points = points
    db.commit()


def test_wallet_shows_points_and_certificates_of_client_grants_only(client, db, world):
    base.grant(db, world)  # client grant in salon A
    base.grant(db, world, business="b", visit=world["b1"])  # one visit in salon B is not the client card
    db.commit()
    _points(db, world, "a", 42)
    _points(db, world, "b", 7)
    email = "shared@example.com"
    _certificate(db, _salon(world, "a", "Salon A"), recipient_email=email, spent=Decimal("25"), name="Gift A")
    _certificate(db, _salon(world, "a", "Salon A"), name="Not mine")
    _certificate(db, _salon(world, "b", "Salon B"), recipient_email=email, name="Gift B")

    response = client.get(URL, headers=_headers(db, world["one"]))
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    salons = response.json()["salons"]
    assert [salon["business_id"] for salon in salons] == [world["a"]]
    salon = salons[0]
    assert salon["business_name"] == "Salon A"
    assert salon["points"] == 42.0
    assert [item["offer_name"] for item in salon["certificates"]] == ["Gift A"]
    assert salon["certificates"][0]["money_balance"] == 75.0
    assert "code" not in salon["certificates"][0]
    assert "7" not in str([s["points"] for s in salons])


def test_wallet_skips_revoked_grants_deleted_cards_and_empty_salons(client, db, world):
    base.grant(db, world, revoked=True)
    db.commit()
    _points(db, world, "a", 5)
    assert client.get(URL, headers=_headers(db, world["one"])).json() == {"salons": []}

    base.grant(db, world, business="b")
    db.commit()
    # granted, but nothing to show there
    assert client.get(URL, headers=_headers(db, world["one"])).json() == {"salons": []}

    _points(db, world, "b", 3)
    db.get(Client, world["client"]).deleted_at = base.NOW
    db.commit()
    assert client.get(URL, headers=_headers(db, world["one"])).json() == {"salons": []}


def test_wallet_needs_a_visitor_session(client):
    assert client.get(URL).status_code == 401
    assert client.get(URL, headers={"X-Visitor-Token": "nope"}).status_code == 401
