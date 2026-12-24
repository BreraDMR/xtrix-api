"""Platform statistics for platform admins: every salon with its load - visits, messages, AI requests,
stored files, errors. Nobody else sees it, and it never returns client data, only counts."""
from datetime import timedelta

from app.api.core.clock import utcnow
from app.db.models.ai_usage import AIUsage
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.subscription import Subscription
from tests.tenant_world import build_tenant


def _outbox(db, business_id, status, n, *, days_ago=0):
    for i in range(n):
        db.add(NotificationOutbox(business_id=business_id, event_key=f"stats:{business_id}:{status}:{days_ago}:{i}",
                                  kind="visit_reminder", channel="email", recipient="x@example.com", status=status,
                                  payload={}, scheduled_at=utcnow(), created_at=utcnow() - timedelta(days=days_ago)))


def _ai(db, business_id, n, *, succeeded=True, days_ago=0):
    for _ in range(n):
        db.add(AIUsage(business_id=business_id, provider="p", model="m", succeeded=succeeded,
                       created_at=utcnow() - timedelta(days=days_ago)))


def test_only_platform_admins_see_the_statistics(client, make_user, headers_for):
    for role in ("business_owner", "specialist", "employee"):
        assert client.get("/platform/stats", headers=headers_for(make_user(role))).status_code == 403
    assert client.get("/platform/stats").status_code == 401
    assert client.get("/platform/stats", headers=headers_for(make_user("admin"))).status_code == 200


def test_a_platform_admin_needs_no_subscription_for_the_platform_pages(client, db, make_user, headers_for):
    admin, owner = make_user("admin"), make_user("business_owner")
    db.query(Subscription).filter(Subscription.user_id.in_([admin.id, owner.id])).delete()
    db.commit()
    assert client.get("/platform/stats", headers=headers_for(admin)).status_code == 200
    assert client.get("/platform/invoices/unpaid", headers=headers_for(admin)).status_code == 200
    # only these pages: salon data still asks for a subscription, and an owner gets nothing new
    assert client.get("/visits/", headers=headers_for(admin)).status_code == 403
    assert client.get("/platform/stats", headers=headers_for(owner)).status_code == 403


def test_every_salon_with_its_load_for_the_period(client, db, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070011")
    b = build_tenant(client, make_user, headers_for, "Bravo", "+42070022")
    a_id, b_id = a["business"]["id"], b["business"]["id"]
    _outbox(db, a_id, "sent", 3)
    _outbox(db, a_id, "failed", 2)
    _outbox(db, a_id, "sent", 4, days_ago=40)  # outside a 30-day window
    _ai(db, a_id, 5)
    _ai(db, a_id, 1, succeeded=False)
    _ai(db, b_id, 2, days_ago=40)
    db.commit()

    r = client.get("/platform/stats", params={"days": 30}, headers=headers_for(make_user("admin")))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["days"] == 30
    rows = {row["business_id"]: row for row in body["items"]}
    assert set(rows) == {a_id, b_id}

    alpha = rows[a_id]
    assert alpha["name"] == "Alpha Salon" and alpha["is_demo"] is False
    assert alpha["owner_email"] == "alpha.owner@example.com"
    assert alpha["visits_period"] >= 1 and alpha["visits_total"] >= alpha["visits_period"]
    assert alpha["staff"] >= 1 and alpha["clients"] >= 1
    assert (alpha["messages_sent"], alpha["messages_failed"]) == (3, 2)
    assert (alpha["ai_requests"], alpha["ai_failed"]) == (6, 1)
    assert alpha["errors"] == 3  # failed messages + failed AI requests
    assert alpha["files"] >= 0 and alpha["file_bytes"] >= 0

    bravo = rows[b_id]
    assert (bravo["messages_sent"], bravo["ai_requests"]) == (0, 0)

    totals = body["totals"]
    assert totals["businesses"] == 2
    assert totals["messages_sent"] == 3 and totals["ai_requests"] == 6 and totals["errors"] == 3
    # only counts: no client names, phones or addresses anywhere
    assert "Alpha Client" not in r.text and "@example.com" not in r.text.replace("alpha.owner@example.com", "").replace("bravo.owner@example.com", "")


def test_salons_are_sorted_by_load_and_paged(client, db, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070011")
    b = build_tenant(client, make_user, headers_for, "Bravo", "+42070022")
    _ai(db, b["business"]["id"], 7)
    db.commit()
    admin = headers_for(make_user("admin"))

    first = client.get("/platform/stats", params={"sort": "ai_requests", "per_page": 1}, headers=admin).json()
    assert first["total"] == 2 and first["pages"] == 2
    assert [row["business_id"] for row in first["items"]] == [b["business"]["id"]]
    second = client.get("/platform/stats", params={"sort": "ai_requests", "per_page": 1, "page": 2}, headers=admin).json()
    assert [row["business_id"] for row in second["items"]] == [a["business"]["id"]]

    assert client.get("/platform/stats", params={"sort": "name; drop"}, headers=admin).status_code == 422
    assert client.get("/platform/stats", params={"days": 0}, headers=admin).status_code == 422
    assert client.get("/platform/stats", params={"days": 400}, headers=admin).status_code == 422
