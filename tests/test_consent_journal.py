"""D6: a journal of marketing consent - every opt-in and opt-out with when, where from, the wording and the campaign.

The consent row keeps only the current state; the journal keeps the history the salon has to be able to show.
"""
from app.api.core import campaign_service
from app.db.models.marketing_consent_event import MarketingConsentEvent
from app.db.models.user import User


def _salon(client, make_user, headers_for, name):
    owner = make_user("business_owner", full_name=f"{name} Owner", email=f"{name.lower()}.consent@example.com")
    headers = headers_for(owner)
    business = client.post("/businesses/", json={"name": f"{name} Salon", "business_type": "salon"}, headers=headers)
    assert business.status_code == 200, business.text
    row = client.post("/clients/", json={"full_name": f"{name} Client", "contact_email": f"{name.lower()}@example.com"},
                      headers=headers).json()
    return {"headers": headers, "business_id": business.json()["id"], "client_id": row["id"]}


def test_every_opt_in_and_opt_out_is_journaled(client, db, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Journal")
    bid, cid = salon["business_id"], salon["client_id"]
    consent = campaign_service.record_consent(db, business_id=bid, client_id=cid, source="public_booking", source_ref="17")
    db.commit()
    campaign_service.revoke_consent(db, consent, source="unsubscribe_link", campaign_id=None)
    db.commit()
    campaign_service.record_consent(db, business_id=bid, client_id=cid, source="waitlist", source_ref="3")
    db.commit()

    history = client.get(f"/businesses/me/clients/{cid}/marketing-consent/history", headers=salon["headers"])
    assert history.status_code == 200, history.text
    events = [(e["action"], e["source"], e["source_ref"]) for e in history.json()]
    # newest first
    assert events == [("subscribed", "waitlist", "3"), ("unsubscribed", "unsubscribe_link", None),
                      ("subscribed", "public_booking", "17")]
    first = history.json()[-1]
    assert first["channel"] == "email" and first["wording"] == "booking.marketingConsent" and first["created_at"]


def test_the_wording_version_and_language_are_kept_and_a_new_opt_in_updates_them(client, db, make_user, headers_for):
    # LEGAL-02 (XT-646): which text, in which version and language, the client agreed to
    salon = _salon(client, make_user, headers_for, "Journalwording")
    bid, cid = salon["business_id"], salon["client_id"]
    version = campaign_service.MARKETING_CONSENT_VERSION
    consent = campaign_service.record_consent(db, business_id=bid, client_id=cid, source="public_booking",
                                              source_ref="1", language="cs")
    db.commit()
    assert (consent.wording, consent.wording_version, consent.language) == ("booking.marketingConsent", version, "cs")
    campaign_service.revoke_consent(db, consent, source="unsubscribe_link")
    db.commit()
    consent = campaign_service.record_consent(db, business_id=bid, client_id=cid, source="waitlist", source_ref="2",
                                              language="de")
    db.commit()
    db.refresh(consent)
    assert (consent.wording_version, consent.language) == (version, "de")
    history = client.get(f"/businesses/me/clients/{cid}/marketing-consent/history", headers=salon["headers"]).json()
    assert [(e["action"], e["wording_version"], e["language"]) for e in history] == [
        ("subscribed", version, "de"), ("unsubscribed", None, None), ("subscribed", version, "cs")]


def test_owner_revocation_is_journaled_too(client, db, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Journalowner")
    campaign_service.record_consent(db, business_id=salon["business_id"], client_id=salon["client_id"], source="test")
    db.commit()
    revoked = client.post(f"/businesses/me/clients/{salon['client_id']}/marketing-consent/revoke", headers=salon["headers"])
    assert revoked.status_code == 200, revoked.text
    history = client.get(f"/businesses/me/clients/{salon['client_id']}/marketing-consent/history", headers=salon["headers"]).json()
    assert [(e["action"], e["source"]) for e in history] == [("unsubscribed", "owner_request"), ("subscribed", "test")]
    # nothing changes - nothing is journaled
    client.post(f"/businesses/me/clients/{salon['client_id']}/marketing-consent/revoke", headers=salon["headers"])
    assert len(client.get(f"/businesses/me/clients/{salon['client_id']}/marketing-consent/history",
                          headers=salon["headers"]).json()) == 2


def test_the_journal_stays_in_its_salon(client, db, make_user, headers_for):
    first = _salon(client, make_user, headers_for, "Journalfirst")
    other = _salon(client, make_user, headers_for, "Journalother")
    campaign_service.record_consent(db, business_id=first["business_id"], client_id=first["client_id"], source="test")
    db.commit()
    assert client.get(f"/businesses/me/clients/{first['client_id']}/marketing-consent/history",
                      headers=other["headers"]).status_code == 404
    assert db.query(MarketingConsentEvent).filter_by(business_id=other["business_id"]).count() == 0

    employee = client.post("/employees/create-with-user", json={"full_name": "Consent Staff", "email": "consent.staff@example.com"},
                           headers=first["headers"]).json()
    staff = headers_for(db.get(User, employee["employee_user_id"]))
    # as the consent itself: the owner's
    assert client.get(f"/businesses/me/clients/{first['client_id']}/marketing-consent/history", headers=staff).status_code == 403


def test_merging_a_duplicate_moves_its_consent_history_and_undo_puts_it_back(client, db, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Journalmerge")
    h, bid, keep = salon["headers"], salon["business_id"], salon["client_id"]
    dup = client.post("/clients/", json={"full_name": "Journalmerge Client", "contact_email": "journalmerge2@example.com"},
                      headers=h).json()["id"]
    consent = campaign_service.record_consent(db, business_id=bid, client_id=dup, source="public_booking", source_ref="8")
    campaign_service.revoke_consent(db, consent, source="unsubscribe_link")
    db.commit()

    merged = client.post("/businesses/me/client-duplicates/merge", json={"keep": keep, "merge": dup}, headers=h)
    assert merged.status_code == 200, merged.text
    history = client.get(f"/businesses/me/clients/{keep}/marketing-consent/history", headers=h).json()
    assert [(e["action"], e["source"]) for e in history] == [("unsubscribed", "unsubscribe_link"),
                                                             ("subscribed", "public_booking")]

    undone = client.post(f"/businesses/me/client-duplicates/merges/{merged.json()['id']}/undo", headers=h)
    assert undone.status_code == 200, undone.text
    db.expire_all()
    assert db.query(MarketingConsentEvent).filter_by(business_id=bid, client_id=dup).count() == 2
    assert db.query(MarketingConsentEvent).filter_by(business_id=bid, client_id=keep).count() == 0
