"""One big demo salon to load the system and find the slow spots (plan B7, then B9).

Usage:
    LOAD_OWNER_PASSWORD='...' DATABASE_URL=postgresql://... python scripts/seed_load_salon.py \
        --masters 100 --services 80 --per-day 10 --days 365          # staging
    ... --masters 300 --services 80 --per-day 50 --days 365          # production

Goes through the API in-process (same rules as the web app), except the salon flag and the
subscription without a visit limit, which are set directly. Safe to run again: the salon, masters,
services and clients are found by their fixed fake e-mails and names, visits by a "load:" note, and only
what is missing is added. Visits are placed around the day of the run (UTC): days before it are
completed and paid in cash, today and later are planned. Contacts are fake only (@example.com, no phones).
The owner's password comes from LOAD_OWNER_PASSWORD and is never stored here.
Prints the salon id and owner login as JSON on stdout; progress goes to stderr.
"""
import argparse
import contextlib
import json
import os
import random
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
# an in-process client counts as one IP, the limiter would only get in the way here
os.environ.setdefault("RATE_LIMIT_ENABLED", "false")

from seed_demo import Seeder  # noqa: E402

DOMAIN = "example.com"
OWNER_EMAIL = f"load.owner@{DOMAIN}"
SALON_NAME = "Load Test Salon"
FIRST_NAMES = ["Anna", "Petra", "Lucie", "Jana", "Eva", "Tereza", "Karolina", "Marie", "Olga", "Irina",
               "Tomas", "Jakub", "Martin", "Pavel", "Ivan", "Daniel"]
LAST_NAMES = ["Novak", "Svoboda", "Dvorak", "Cerny", "Prochazka", "Kucera", "Vesely", "Horak", "Nemec",
              "Pokorny", "Marek", "Ivanov", "Smirnov", "Kral"]
SERVICE_KINDS = ["Haircut", "Colouring", "Manicure", "Pedicure", "Massage", "Facial", "Brows", "Lashes",
                 "Waxing", "Makeup"]
FIRST_HOUR = 8  # UTC; 9:00 in Prague in winter
SLOT_MINUTES = 90  # longer than the longest service below, so one master's visits never overlap
SLOTS_A_DAY = 7


def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--masters", type=int, default=100)
    p.add_argument("--services", type=int, default=80)
    p.add_argument("--per-day", type=int, default=10, help="visits a day over the whole salon")
    p.add_argument("--days", type=int, default=365, help="days before and after today")
    p.add_argument("--clients", type=int, default=2000)
    args = p.parse_args(argv)
    for name in ("masters", "services", "per_day", "clients"):
        if getattr(args, name) < 1:
            p.error(f"--{name.replace('_', '-')} must be at least 1")
    if args.days < 0:
        p.error("--days must not be negative")
    # every master takes at most one visit a slot
    if args.per_day > args.masters * SLOTS_A_DAY:
        p.error(f"--per-day can be at most {args.masters * SLOTS_A_DAY} with {args.masters} masters")
    return args


def person(rng):
    return f"{rng.choice(FIRST_NAMES)} {rng.choice(LAST_NAMES)}"


class LoadSeeder(Seeder):
    def log(self, message):
        print(f"seed_load_salon: {message}", file=sys.stderr, flush=True)

    def ensure_owner(self, password):
        from app.api.core.security import get_password_hash

        owner = self.user(OWNER_EMAIL)
        if not owner:
            self.call(None, "POST", "/users/", json={"email": OWNER_EMAIL, "full_name": "Load Owner",
                                                     "password": password, "role": "business_owner"})
            owner = self.user(OWNER_EMAIL)
        owner.hashed_password = get_password_hash(password)
        owner.failed_login_attempts = 0
        owner.is_locked = False
        owner.locked_until = None
        self.db.commit()
        self.db.refresh(owner)
        return owner

    def ensure_salon(self, owner):
        from app.db.models.business import Business

        if not owner.business_id:
            self.call(owner, "POST", "/businesses/", json={"name": SALON_NAME, "business_type": "salon",
                                                           "currency": "EUR"})
            self.db.refresh(owner)
        business = self.db.get(Business, owner.business_id)
        if not business.is_demo:
            business.is_demo = True
            self.db.commit()
        return business

    def ensure_unlimited_subscription(self, owner):
        """A manual legacy plan: no monthly visit limit, so the quota never stops the seed."""
        from app.api.core.clock import utcnow
        from app.api.crud import crud_subscription
        from app.schemas.subscription import SubscriptionCreate

        if crud_subscription.get_active_subscription(self.db, owner.id):
            return
        plan = crud_subscription.get_plan_by_code(self.db, "admin_up_to_3_employees")
        crud_subscription.create_subscription(self.db, SubscriptionCreate(
            user_id=owner.id, plan_id=plan.id, provider="manual", status="active",
            current_period_end=utcnow() + timedelta(days=2 * 365)))

    def ensure_masters(self, owner, count):
        from app.db.models.user import User

        rng = random.Random(1)
        existing = {u.email: u.id for u in self.db.query(User).filter(User.email.like(f"load.master.%@{DOMAIN}"))}
        ids = []
        for i in range(1, count + 1):
            email = f"load.master.{i}@{DOMAIN}"
            name = person(rng)
            if email not in existing:
                self.call(owner, "POST", "/employees/create-with-user", json={
                    "full_name": name, "email": email, "position": "Master",
                    "base_salary": 0, "commission_percentage": 30,
                })
                existing[email] = self.user(email).id
            ids.append(existing[email])
        return ids

    def ensure_services(self, owner, count):
        from app.db.models.service import Service

        existing = {s.name: s for s in self.db.query(Service).filter(Service.specialist_id == owner.id,
                                                                    Service.deleted_at.is_(None))}
        services = []
        for i in range(1, count + 1):
            name = f"{SERVICE_KINDS[(i - 1) % len(SERVICE_KINDS)]} {i}"
            minutes = 30 + 15 * (i % 4)
            price = 20 + 5 * (i % 13)
            if name not in existing:
                self.call(owner, "POST", "/services/", json={
                    "name": name, "duration_minutes": minutes, "price": price, "specialist_id": owner.id})
                self.db.expire_all()
                existing[name] = self.db.query(Service).filter(Service.specialist_id == owner.id,
                                                               Service.name == name).first()
            services.append(existing[name])
        return services

    def ensure_clients(self, owner, count):
        from app.api.core.permissions import get_business_client_ids
        from app.db.models.client import Client

        rng = random.Random(2)
        ids_here = get_business_client_ids(self.db, owner.business_id) or set()
        existing = {c.contact_email: c.id for c in self.db.query(Client).filter(
            Client.id.in_(ids_here), Client.contact_email.like(f"load.client.%@{DOMAIN}"))}
        ids = []
        for i in range(1, count + 1):
            email = f"load.client.{i}@{DOMAIN}"
            name = person(rng)
            if email not in existing:
                existing[email] = self.call(owner, "POST", "/clients/", json={
                    "full_name": f"{name} {i}", "contact_email": email})["id"]
            ids.append(existing[email])
        return ids

    def ensure_visits(self, owner, masters, services, clients, per_day, days):
        from app.api.core.clock import utcnow
        from app.db.models.visit import Visit

        rng = random.Random(3)
        today = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
        done = {note for (note,) in self.db.query(Visit.note).filter(Visit.business_id == owner.business_id,
                                                                    Visit.note.like("load:%"))}
        added = 0
        for offset in range(-days, days + 1):
            day = today + timedelta(days=offset)
            for k in range(per_day):
                # pick the same things on every run, whether or not this visit is already there
                service = services[rng.randrange(len(services))]
                client_id = clients[rng.randrange(len(clients))]
                note = f"load:{day:%Y-%m-%d}:{k}"
                if note in done:
                    continue
                # k-th visit of the day: masters in turn, one slot later once every master has one
                master = masters[(offset * per_day + k) % len(masters)]
                start = day + timedelta(hours=FIRST_HOUR, minutes=SLOT_MINUTES * (k // len(masters)))
                body = {"client_id": client_id, "specialist_id": master, "service_id": service.id,
                        "date_start": start.isoformat(), "note": note}
                if offset < 0:
                    body.update(status="completed", price=float(service.price), payment_method="cash")
                self.call(owner, "POST", "/visits/", json=body)
                added += 1
                if added % 500 == 0:
                    self.log(f"{added} visits added")
        return added


def seed(args):
    from fastapi.testclient import TestClient

    from app.api.core.security import validate_password_strength
    from app.db.session import SessionLocal
    from app.main import app

    password = os.environ.get("LOAD_OWNER_PASSWORD", "")
    ok, why = validate_password_strength(password)
    if not ok:
        raise SystemExit(f"seed_load_salon: set LOAD_OWNER_PASSWORD to a strong password ({why})")

    db = SessionLocal()
    try:
        s = LoadSeeder(TestClient(app), db)
        owner = s.ensure_owner(password)
        business = s.ensure_salon(owner)
        s.ensure_unlimited_subscription(owner)
        masters = s.ensure_masters(owner, args.masters)
        s.log(f"{len(masters)} masters")
        services = s.ensure_services(owner, args.services)
        s.log(f"{len(services)} services")
        clients = s.ensure_clients(owner, args.clients)
        s.log(f"{len(clients)} clients")
        added = s.ensure_visits(owner, masters, services, clients, args.per_day, args.days)
        s.log(f"{added} visits added")
        return {"business_id": business.id, "business_name": business.name, "owner_email": OWNER_EMAIL,
                "masters": len(masters), "services": len(services), "clients": len(clients),
                "visits_added": added}
    finally:
        db.close()


def main(argv=None):
    args = parse_args(argv)
    # the app logs to stdout - keep stdout for the JSON only
    with contextlib.redirect_stdout(sys.stderr):
        result = seed(args)
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
