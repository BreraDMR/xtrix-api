"""Two independent tenants built through the public API, for isolation tests.

Everything that belongs to tenant A carries the MARKER in a text field, so a leak to
tenant B shows up as the marker appearing anywhere in a B response.
"""
from datetime import datetime, timedelta

MARKER = "Alpha"


def _ok(r, what):
    assert r.status_code in (200, 201), f"{what}: {r.status_code} {r.text[:300]}"
    return r.json()


def build_tenant(client, make_user, headers_for, name, phone_prefix):
    owner = make_user("business_owner", full_name=f"{name} Owner", email=f"{name.lower()}.owner@example.com")
    h = headers_for(owner)
    t = {"owner": owner, "headers": h}
    t["business"] = _ok(client.post("/businesses/", json={"name": f"{name} Salon", "business_type": "salon"}, headers=h), "business")
    biz = t["business"]["id"]

    emp = _ok(client.post("/employees/create-with-user", json={
        "full_name": f"{name} Employee", "email": f"{name.lower()}.emp@example.com",
        "phone": f"{phone_prefix}100", "position": f"{name} masseur", "base_salary": 1000,
    }, headers=h), "employee")
    t["employee"] = emp.get("employee", emp)
    t["employee_user_id"] = t["employee"].get("employee_user_id") or t["employee"].get("user_id")

    t["client"] = _ok(client.post("/clients/", json={
        "full_name": f"{name} Klientka", "contact_phone": f"{phone_prefix}200",
        "contact_email": f"{name.lower()}.client@example.com",
    }, headers=h), "client")
    t["service"] = _ok(client.post("/services/", json={
        "name": f"{name} Massage", "price": 500, "duration_minutes": 60, "specialist_id": owner.id,
    }, headers=h), "service")
    start = (datetime.utcnow() + timedelta(days=2)).replace(hour=10, minute=0, second=0, microsecond=0)
    t["visit"] = _ok(client.post("/visits/", json={
        "client_id": t["client"]["id"], "specialist_id": owner.id, "service_id": t["service"]["id"],
        "date_start": start.isoformat(), "date_end": (start + timedelta(hours=1)).isoformat(),
        "price": 500, "note": f"{name} visit note",
    }, headers=h), "visit")
    t["product"] = _ok(client.post("/products/", json={
        "name": f"{name} Oil", "business_id": biz, "quantity": 10, "price_per_unit": 5,
    }, headers=h), "product")
    t["category"] = _ok(client.post("/expenses/categories", json={"name": f"{name} Rent", "business_id": biz}, headers=h), "category")
    t["expense"] = _ok(client.post("/expenses/", json={
        "amount": 123, "expense_date": datetime.utcnow().isoformat(), "business_id": biz,
        "category_id": t["category"]["id"], "description": f"{name} expense",
    }, headers=h), "expense")
    # schedules are specialist-only and self-only, so they hang off a separate solo specialist
    spec = make_user("specialist", full_name=f"{name} Solo", email=f"{name.lower()}.solo@example.com")
    sh = headers_for(spec)
    t["specialist"], t["specialist_headers"] = spec, sh
    t["work"] = _ok(client.post("/schedules/work", json={
        "weekday": 1, "start_time": "09:00", "end_time": "17:00", "specialist_id": spec.id,
    }, headers=sh), "work schedule")
    t["block"] = _ok(client.post("/schedules/blocks", json={
        "start": (start + timedelta(days=1)).isoformat(), "end": (start + timedelta(days=1, hours=1)).isoformat(),
        "specialist_id": spec.id, "reason": f"{name} block",
    }, headers=sh), "block")
    t["program"] = _ok(client.post("/loyalty/program", json={
        "program_type": "points", "business_id": biz, "name": f"{name} Points",
    }, headers=h), "loyalty program")
    t["level"] = _ok(client.post("/loyalty/levels", json={
        "name": f"{name} Gold", "level_number": 1, "min_spending": 0, "program_id": t["program"]["id"],
    }, headers=h), "loyalty level")
    today = datetime.utcnow().date()
    t["promotion"] = _ok(client.post("/loyalty/promotions", json={
        "name": f"{name} Promo", "promotion_type": "bonus_points", "program_id": t["program"]["id"],
        "start_date": today.isoformat(), "end_date": (today + timedelta(days=30)).isoformat(),
    }, headers=h), "promotion")
    t["usage"] = _ok(client.post("/products/usage", json={
        "product_id": t["product"]["id"], "quantity": 1, "business_id": biz,
        "client_id": t["client"]["id"], "notes": f"{name} usage",
    }, headers=h), "product usage")
    t["salary"] = _ok(client.post(f"/employees/{t['employee']['id']}/salary/calculate", json={
        "period_start": (today - timedelta(days=30)).isoformat(), "period_end": today.isoformat(),
    }, headers=h), "salary")
    sal = f"/employees/{t['employee']['id']}/salary/{t['salary']['id']}"
    t["adjustment"] = _ok(client.post(f"{sal}/adjustments", json={
        "type": "bonus", "amount": 50, "description": f"{name} bonus",
    }, headers=h), "salary adjustment")
    t["payment"] = _ok(client.post(f"{sal}/payments", json={
        "amount": 100, "payment_date": datetime.utcnow().isoformat(), "payment_method": "cash", "notes": f"{name} payment",
    }, headers=h), "salary payment")
    t["client_field"] = _ok(client.post("/businesses/me/client-fields", json={
        "label": f"{name} Allergy", "kind": "text"}, headers=h), "client field")
    _ok(client.put(f"/clients/{t['client']['id']}/fields", json={
        "values": {str(t["client_field"]["id"]): f"{name} latex"}}, headers=h), "client field value")
    t["resource"] = _ok(client.post("/businesses/me/resources", json={
        "name": f"{name} Cabinet", "quantity": 5, "service_ids": [t["service"]["id"]]}, headers=h), "resource")
    t["client_segment"] = _ok(client.post("/businesses/me/client-segments", json={
        "name": f"{name} Regulars", "filters": {"q": f"{name} Klientka"}}, headers=h), "client segment")
    twin_a = _ok(client.post("/clients/", json={"full_name": f"{name} Twin"}, headers=h), "twin")
    twin_b = _ok(client.post("/clients/", json={"full_name": f"{name} Twin copy"}, headers=h), "twin copy")
    t["client_merge"] = _ok(client.post("/businesses/me/client-duplicates/merge", json={
        "keep": twin_a["id"], "merge": twin_b["id"]}, headers=h), "client merge")
    t["money_account"] = _ok(client.post("/businesses/me/accounts", json={
        "name": f"{name} Cash desk", "kind": "cash", "payment_methods": ["cash"], "opening_balance": "100"},
        headers=h), "money account")
    t["stock_location"] = _ok(client.post("/stock/locations", json={"name": f"{name} Back room"}, headers=h),
                              "stock location")
    return t


def configure_owner_schedule(db, tenant):
    """Slot-search fixtures need explicit hours; an absent schedule is closed."""
    from datetime import time
    from app.db.models.business import Business
    from app.db.models.work_schedule import WorkSchedule
    business = db.get(Business, tenant['business']['id'])
    business.timezone = 'UTC'
    business.booking_horizon_days = 365
    db.add_all([WorkSchedule(specialist_id=tenant['owner'].id, weekday=day,
                            start_time=time(9), end_time=time(18)) for day in range(7)])
    db.commit()


def add_questionnaire_file(client, tenant, name):
    """A questionnaire file uploaded by the tenant's guest; its bytes carry the MARKER of tenant A."""
    from tests.test_questionnaires import _published_token

    guest = {"X-Questionnaire-Token": _published_token(client, tenant, name=f"{name} Intake")["token"]}
    reserved = _ok(client.post("/public/questionnaires/attachments", json={
        "filename": f"{name}.pdf", "content_type": "application/pdf", "size_bytes": 64,
    }, headers=guest), "attachment")
    _ok(client.post(reserved["upload_url"], files={
        "file": (f"{name}.pdf", f"%PDF-1.4 {name} questionnaire file".encode(), "application/pdf"),
    }, headers=guest), "attachment upload")
    tenant["attachment"] = {"id": reserved["attachment_id"]}


def add_invoice(db, tenant):
    """Invoices only come from the Stripe webhook, so tenant A gets one straight in the database."""
    from datetime import date
    from decimal import Decimal
    from app.api.crud import crud_subscription
    from app.db.models.invoice import Invoice
    from app.db.models.subscription import Subscription
    from app.db.models.transaction import Transaction
    owner = tenant["owner"]
    plan = crud_subscription.get_plan_by_code(db, "admin_up_to_3_employees")
    sub = Subscription(user_id=owner.id, plan_id=plan.id, status="active", provider="stripe", external_id=f"sub_{MARKER}")
    db.add(sub)
    db.flush()
    payment = Transaction(subscription_id=sub.id, amount=62, currency="EUR", payment_method="card", status="succeeded",
                          provider="stripe", external_transaction_id=f"in_{MARKER}")
    db.add(payment)
    db.flush()
    today = date.today()
    invoice = Invoice(user_id=owner.id, business_id=tenant["business"]["id"], transaction_id=payment.id,
                      number=f"{today.year}{owner.id:06d}", year=today.year, sequence=owner.id,
                      issued_on=today, supplied_on=today, due_on=today, currency="EUR", total=Decimal("62.00"),
                      seller={"name": "Seller", "address": "Street 1", "ico": "12345678"},
                      buyer={"name": f"{MARKER} Salon", "address": f"{MARKER} street"},
                      lines=[{"description": f"{MARKER} plan", "period": None, "total": "62.00"}], pdf=b"%PDF-" + MARKER.encode())
    db.add(invoice)
    db.commit()
    tenant["invoice"] = {"id": invoice.id}


def add_channel_account(db, tenant):
    """A's own SMTP account; the blob is never opened in the sweeps, so it needs no real key."""
    from app.db.models.business_channel_account import BusinessChannelAccount
    row = BusinessChannelAccount(business_id=tenant["business"]["id"], channel="email", provider="smtp",
                                 sender=f"{MARKER}@example.com", key_id="k1", nonce=b"\0" * 12, ciphertext=b"\0" * 32)
    db.add(row)
    db.commit()
    tenant["channel_account"] = {"id": row.id}


def add_message_template(db, tenant):
    """A's own reminder text; B must neither see it nor have its clients get it."""
    from app.db.models.message_template import MessageTemplate
    db.add(MessageTemplate(business_id=tenant["business"]["id"], kind="booking_reminder", language="en",
                           subject=f"{MARKER} reminder", body=f"{MARKER} says hi, {{name}}"))
    db.commit()


def add_conversation(db, tenant):
    """A lead writing to A's salon; B must not read it or answer it."""
    from app.db.models.conversation import Conversation, ConversationMessage
    row = Conversation(business_id=tenant["business"]["id"], channel="telegram", external_chat_id="424242",
                       title=f"{MARKER} lead", last_text=f"{MARKER} question", unread=1)
    db.add(row)
    db.flush()
    db.add(ConversationMessage(conversation_id=row.id, direction="in", text=f"{MARKER} question", status="received"))
    db.commit()
    tenant["conversation"] = {"id": row.id}


def add_salon_api(db, tenant):
    """A's API key and webhook (R22); B must neither list, revoke nor remove them."""
    from app.api.core import salon_api_keys
    from app.db.models.salon_api import SalonWebhook
    key, _raw = salon_api_keys.issue(db, tenant["business"]["id"], f"{MARKER} key", None)
    hook = SalonWebhook(business_id=tenant["business"]["id"], url=f"https://{MARKER.lower()}.example.com/hook",
                        secret="0" * 64, events=["visit.created"], is_active=True)
    db.add(hook)
    db.commit()
    tenant["api_key"] = {"id": key.id}
    tenant["webhook"] = {"id": hook.id}
