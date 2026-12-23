"""R22: the salon's read-only API keys and signed outgoing webhooks.

A key reads the salon's own clients, visits and services and nothing else; a webhook gets
"visit created / changed / cancelled" with ids only, signed with its secret (HMAC-SHA256).
"""
import hashlib
import hmac
import json
from datetime import datetime, timedelta

import pytest

from app.api.core import salon_webhooks
from app.db.models.salon_api import SalonWebhookDelivery


def _ok(r, what="", code=(200, 201)):
    assert r.status_code in code, f"{what}: {r.status_code} {r.text[:400]}"
    return r.json()


@pytest.fixture
def salon(client, make_user, headers_for):
    def build(name):
        owner = make_user("business_owner")
        h = headers_for(owner)
        business = _ok(client.post("/businesses/", json={"name": name, "business_type": "salon",
                                                         "timezone": "Europe/Prague"}, headers=h))
        person = _ok(client.post("/clients/", json={"full_name": f"{name} Client", "contact_email": "c@example.com"},
                                 headers=h))
        service = _ok(client.post("/services/", json={"name": f"{name} Cut", "price": 500, "duration_minutes": 60,
                                                      "specialist_id": owner.id}, headers=h))
        return {"owner": owner, "headers": h, "business": business, "client": person, "service": service}
    return build


def _visit(client, s, **extra):
    start = (datetime.utcnow() + timedelta(days=3)).replace(hour=9, minute=0, second=0, microsecond=0)
    body = {"client_id": s["client"]["id"], "specialist_id": s["owner"].id, "service_id": s["service"]["id"],
            "date_start": start.isoformat(), "date_end": (start + timedelta(hours=1)).isoformat(), "price": 500}
    body.update(extra)
    return _ok(client.post("/visits/", json=body, headers=s["headers"]), "visit")


def test_a_key_reads_only_its_own_salon(client, salon, make_user, headers_for):
    a, b = salon("Alpha"), salon("Beta")
    visit = _visit(client, a)
    issued = _ok(client.post("/businesses/me/api-keys", json={"name": "Zapier"}, headers=a["headers"]), "key")
    raw = issued["key"]
    assert raw.startswith("xk_") and issued["prefix"] == raw[:11]
    listed = _ok(client.get("/businesses/me/api-keys", headers=a["headers"]), "list")
    assert [row["name"] for row in listed] == ["Zapier"] and "key" not in listed[0]
    assert _ok(client.get("/businesses/me/api-keys", headers=b["headers"]), "b list") == []

    key = {"X-Api-Key": raw}
    clients = _ok(client.get("/integrations/v1/clients", headers=key), "clients")
    assert [row["full_name"] for row in clients["items"]] == ["Alpha Client"]
    services = _ok(client.get("/integrations/v1/services", headers=key), "services")
    assert [row["name"] for row in services["items"]] == ["Alpha Cut"]
    day = datetime.utcnow().date()
    visits = _ok(client.get("/integrations/v1/visits", headers=key, params={
        "date_from": day.isoformat(), "date_to": (day + timedelta(days=7)).isoformat()}), "visits")
    assert [row["id"] for row in visits["items"]] == [visit["id"]]
    assert visits["items"][0]["client_id"] == a["client"]["id"]

    # read only, and only with a live key
    assert client.post("/integrations/v1/clients", headers=key, json={"full_name": "X"}).status_code == 405
    assert client.get("/integrations/v1/clients").status_code == 401
    assert client.get("/integrations/v1/clients", headers={"X-Api-Key": raw + "x"}).status_code == 401
    assert client.get("/integrations/v1/clients", headers=a["headers"]).status_code == 401
    assert client.delete(f"/businesses/me/api-keys/{issued['id']}", headers=b["headers"]).status_code == 404
    assert client.delete(f"/businesses/me/api-keys/{issued['id']}", headers=a["headers"]).status_code == 204
    assert client.get("/integrations/v1/clients", headers=key).status_code == 401


def test_staff_cannot_issue_keys_or_webhooks(client, salon, headers_for, db):
    a = salon("Gamma")
    employee = _ok(client.post("/employees/create-with-user", json={
        "full_name": "Gamma Master", "email": "gamma.master@example.com", "phone": "+420777123456",
        "position": "Stylist", "base_salary": 1000}, headers=a["headers"]), "employee")
    employee = employee.get("employee", employee)
    from app.db.models.user import User
    user_id = employee.get("employee_user_id") or employee.get("user_id")
    staff_headers = headers_for(db.query(User).filter(User.id == user_id).one())
    assert client.post("/businesses/me/api-keys", json={"name": "x"}, headers=staff_headers).status_code == 403
    assert client.post("/businesses/me/webhooks", json={"url": "https://hooks.example.com/x"},
                       headers=staff_headers).status_code == 403


@pytest.mark.parametrize("url", ["http://hooks.example.com/x", "https://10.0.0.5/x", "https://localhost/x",
                                 "https://[::1]/x", "ftp://hooks.example.com"])
def test_webhook_url_must_be_public_https(client, salon, url):
    a = salon(f"Url{abs(hash(url)) % 1000}")
    assert client.post("/businesses/me/webhooks", json={"url": url}, headers=a["headers"]).status_code == 422


def _deliveries(db, webhook_id):
    db.expire_all()
    return db.query(SalonWebhookDelivery).filter(SalonWebhookDelivery.webhook_id == webhook_id).order_by(
        SalonWebhookDelivery.id).all()


def test_visit_changes_are_queued_signed_and_retried(client, salon, db):
    a, b = salon("Delta"), salon("Epsilon")
    hook = _ok(client.post("/businesses/me/webhooks", json={"url": "https://hooks.example.com/delta"},
                           headers=a["headers"]), "hook")
    assert len(hook["secret"]) >= 32 and hook["events"] == ["visit.created", "visit.updated", "visit.cancelled"]
    assert "secret" not in _ok(client.get("/businesses/me/webhooks", headers=a["headers"]), "list")[0]
    other = _ok(client.post("/businesses/me/webhooks", json={"url": "https://hooks.example.com/eps"},
                            headers=b["headers"]), "other")

    visit = _visit(client, a)
    _ok(client.put(f"/visits/{visit['id']}", json={"price": 600}, headers=a["headers"]), "update")
    _ok(client.put(f"/visits/{visit['id']}", json={"status": "cancelled"}, headers=a["headers"]), "cancel")
    rows = _deliveries(db, hook["id"])
    assert [row.event for row in rows] == ["visit.created", "visit.updated", "visit.cancelled"]
    assert rows[0].payload["data"] == {"visit_id": visit["id"], "status": "planned"}
    assert _deliveries(db, other["id"]) == []

    sent = []

    def post(url, body, headers, address):
        sent.append((url, body, headers, address))
        return 200

    stats = salon_webhooks.deliver_pending(db, post=post, resolve=lambda host: ["93.184.216.34"])
    assert stats["sent"] == 3
    url, body, headers, address = sent[0]
    assert url == "https://hooks.example.com/delta"
    assert address == "93.184.216.34"  # the request goes to the address that was checked
    expected = hmac.new(hook["secret"].encode(), f"{headers['X-Xtrix-Timestamp']}.".encode() + body,
                        hashlib.sha256).hexdigest()
    assert headers["X-Xtrix-Signature"] == f"sha256={expected}"
    assert json.loads(body)["event"] == "visit.created"
    assert all(row.status == "sent" for row in _deliveries(db, hook["id"]))


def test_a_failing_or_private_endpoint_is_retried_then_given_up(client, salon, db):
    a = salon("Zeta")
    hook = _ok(client.post("/businesses/me/webhooks", json={"url": "https://hooks.example.com/zeta"},
                           headers=a["headers"]), "hook")
    _visit(client, a)
    stats = salon_webhooks.deliver_pending(db, post=lambda url, body, headers, address: 500,
                                           resolve=lambda host: ["93.184.216.34"])
    assert stats["retried"] == 1
    row = _deliveries(db, hook["id"])[0]
    assert row.status == "pending" and row.attempts == 1 and row.next_attempt_at > datetime.utcnow()

    # the name now points inside: no request at all, and the row gives up once out of attempts
    row.next_attempt_at = datetime.utcnow() - timedelta(seconds=1)
    row.attempts = salon_webhooks.MAX_ATTEMPTS - 1
    db.commit()
    calls = []
    stats = salon_webhooks.deliver_pending(db, post=lambda *args: calls.append(args) or 200,
                                           resolve=lambda host: ["10.1.2.3"])
    assert calls == [] and stats["failed"] == 1
    assert _deliveries(db, hook["id"])[0].status == "failed"


def test_delivery_connects_to_the_checked_address_with_the_original_name():
    import httpx

    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(204)

    code = salon_webhooks._post("https://hooks.example.com:8443/in?x=1", b"{}", {"X-Xtrix-Event": "visit.created"},
                                "93.184.216.34", transport=httpx.MockTransport(handler))
    assert code == 204
    request = seen[0]
    assert str(request.url) == "https://93.184.216.34:8443/in?x=1"
    assert request.headers["host"] == "hooks.example.com:8443"
    assert request.extensions["sni_hostname"] == "hooks.example.com"  # TLS checks the name, not the IP
    assert request.headers["x-xtrix-event"] == "visit.created"

    salon_webhooks._post("https://hooks.example.com/in", b"{}", {}, "2606:2800:220:1::1",
                         transport=httpx.MockTransport(handler))
    assert str(seen[1].url) == "https://[2606:2800:220:1::1]/in"
    assert seen[1].headers["host"] == "hooks.example.com"


def test_a_name_with_one_inside_address_among_public_ones_is_not_delivered(client, salon, db):
    a = salon("Eta")
    hook = _ok(client.post("/businesses/me/webhooks", json={"url": "https://hooks.example.com/eta"},
                           headers=a["headers"]), "hook")
    _visit(client, a)
    calls = []
    stats = salon_webhooks.deliver_pending(db, post=lambda *args: calls.append(args) or 200,
                                           resolve=lambda host: ["93.184.216.34", "127.0.0.1"])
    assert calls == [] and stats["retried"] == 1
    assert _deliveries(db, hook["id"])[0].status == "pending"
