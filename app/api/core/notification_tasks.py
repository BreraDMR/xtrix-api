import calendar
from datetime import date, timedelta
from typing import Optional
from sqlalchemy.orm import Session
from sqlalchemy import and_, or_, func
from app.db.session import SessionLocal
from app.api.core import client_contacts
from app.api.core.logger import logger
from app.db.models.client import Client
from app.db.models.visit import Visit
from app.db.models.business import Business
from app.api.core import campaign_service, notification_preferences, notification_templates
from app.api.core.notify import (
    send_notifications,
    send_birthday_greeting_email,
    send_birthday_greeting_sms,
    send_birthday_greeting_whatsapp,
    send_visit_followup_email,
    send_visit_followup_sms,
    send_visit_followup_whatsapp,
)
from app.api.core.loyalty_logic import award_birthday_bonus
from app.api.core.clock import utcnow
from app.api.core.sent_log import mark_sent, was_sent
def send_automatic_reminders(channel: str = "email") -> int:
    db: Session = SessionLocal()
    try:
        now = utcnow()
        horizon = now + timedelta(hours=24)
        visits = db.query(Visit).filter(
            and_(
                Visit.date_start >= now,
                Visit.date_start <= horizon,
                Visit.status == "planned",
                Visit.deleted_at.is_(None),
                Visit.archived_at.is_(None),
            )
        ).all()
        if not visits:
            logger.info("No visits to remind")
            return 0
        client_ids = {v.client_id for v in visits}
        clients = db.query(Client).filter(Client.id.in_(client_ids)).all()
        contacts = {
            c.id: {"email": client_contacts.notify_email(c), "phone": client_contacts.notify_phone(c),
                   "language": c.language, "name": c.full_name}
            for c in clients
        }
        sent = 0
        for visit in visits:
            # keyed by start time too: a moved visit deserves a fresh reminder
            key = f"{visit.id}:{visit.date_start.isoformat()}"
            if was_sent(db, f"reminder_{channel}", key):
                continue
            if send_notifications([visit], channel=channel, contacts=contacts):
                mark_sent(db, f"reminder_{channel}", key)
                sent += 1
        logger.info(f"Sent {sent} reminders via {channel}")
        return sent
    except Exception as e:
        logger.error(f"Error sending automatic reminders: {e}", exc_info=True)
        raise
    finally:
        db.close()
BIRTHDAY_SWITCH = "birthday_greetings_enabled"
FOLLOWUP_SWITCH = "visit_followups_enabled"


def _marketing_consent(db: Session, business_id: Optional[int], client_id: int, channel: str, switch: str):
    """The client's opt-in for this salon, or None if this marketing message must not go out.

    Birthday wishes and thank-you notes are marketing: the salon has to switch the type on
    and the client has to have agreed to marketing from this very salon.
    """
    if notification_preferences.message_channel(db, business_id, switch) != channel:
        return None
    return campaign_service.subscribed_consent(db, business_id, client_id, channel)


def _opt_out_footer(consent, language: Optional[str], business_name: Optional[str]) -> str:
    link = campaign_service.unsubscribe_link(consent.id)
    return notification_templates.marketing_footer(language, business_name or "Xtrix", link)


def send_birthday_greetings(channel: str = "email") -> int:
    db: Session = SessionLocal()
    try:
        today = date.today()
        birthday_today = and_(func.extract('month', Client.birth_date) == today.month,
                              func.extract('day', Client.birth_date) == today.day)
        if today.month == 2 and today.day == 28 and not calendar.isleap(today.year):
            # 29 February people get greeted on the 28th in a non-leap year, not never
            birthday_today = or_(birthday_today, and_(func.extract('month', Client.birth_date) == 2,
                                                      func.extract('day', Client.birth_date) == 29))
        clients = db.query(Client).filter(
            and_(
                Client.birth_date.isnot(None),
                birthday_today,
                Client.deleted_at.is_(None),
            )
        ).all()
        if not clients:
            logger.info("No birthdays today")
            return 0
        sent_count = 0
        for client in clients:
            try:
                from app.db.models.client_business_relation import ClientBusinessRelation
                business_relations = db.query(ClientBusinessRelation).filter(
                    ClientBusinessRelation.client_id == client.id
                ).all()
                if not business_relations:
                    continue
                for relation in business_relations:
                    greeting_key = f"{client.id}:{relation.business_id}:{today.year}"
                    if was_sent(db, f"birthday_{channel}", greeting_key):
                        continue
                    # the birthday bonus is loyalty, not a message - it doesn't wait for consent
                    try:
                        award_birthday_bonus(db, client.id, relation.business_id)
                    except Exception as e:
                        logger.warning(f"Failed to award birthday bonus for client {client.id}, business {relation.business_id}: {e}")
                    consent = _marketing_consent(db, relation.business_id, client.id, channel, BIRTHDAY_SWITCH)
                    if consent is None:
                        continue
                    business = db.query(Business).filter(Business.id == relation.business_id).first()
                    business_name = business.name if business else None
                    ok = False
                    email, phone = client_contacts.notify_email(client), client_contacts.notify_phone(client)
                    if channel == "email" and email:
                        footer = _opt_out_footer(consent, client.language, business_name)
                        ok = send_birthday_greeting_email(email, client.full_name, business_name,
                                                          language=client.language, footer=footer)
                    elif channel == "sms" and phone:
                        ok = send_birthday_greeting_sms(phone, client.full_name, business_name, language=client.language)
                    elif channel == "whatsapp" and phone:
                        ok = send_birthday_greeting_whatsapp(phone, client.full_name, business_name, language=client.language)
                    if ok:
                        sent_count += 1
                        logger.info(f"Sent birthday {channel} to client {client.id}")
                        mark_sent(db, f"birthday_{channel}", greeting_key)
            except Exception as e:
                logger.error(f"Error sending birthday greeting to client {client.id}: {e}")
                continue
        logger.info(f"Sent {sent_count} birthday greetings via {channel}")
        return sent_count
    except Exception as e:
        logger.error(f"Error sending birthday greetings: {e}", exc_info=True)
        raise
    finally:
        db.close()
def send_visit_followups(channel: str = "email", hours_after: int = 24) -> int:
    db: Session = SessionLocal()
    try:
        now = utcnow()
        cutoff_time = now - timedelta(hours=hours_after)
        start_time = cutoff_time - timedelta(hours=1)
        visits = db.query(Visit).filter(
            and_(
                Visit.status == "completed",
                Visit.date_end.isnot(None),
                Visit.date_end >= start_time,
                Visit.date_end <= cutoff_time,
                Visit.deleted_at.is_(None),
                Visit.archived_at.is_(None),
            )
        ).all()
        if not visits:
            logger.info("No visits for follow-up")
            return 0
        sent_count = 0
        for visit in visits:
            if was_sent(db, f"followup_{channel}", str(visit.id)):
                continue
            ok = False
            try:
                client = db.query(Client).filter(Client.id == visit.client_id).first()
                if not client:
                    continue
                consent = _marketing_consent(db, visit.business_id, client.id, channel, FOLLOWUP_SWITCH)
                if consent is None:
                    continue
                business = db.query(Business).filter(Business.id == visit.business_id).first()
                business_name = business.name if business else None
                service_name = visit.service_name or (visit.service.name if visit.service else str(visit.service_id))
                when = visit.date_end or visit.date_start
                email, phone = client_contacts.notify_email(client), client_contacts.notify_phone(client)
                if channel == "email" and email:
                    footer = _opt_out_footer(consent, client.language, business_name)
                    ok = send_visit_followup_email(email, client.full_name, when, service_name,
                                                   business_name, language=client.language, footer=footer)
                elif channel == "sms" and phone:
                    ok = send_visit_followup_sms(phone, client.full_name, when, service_name,
                                                 business_name, language=client.language)
                elif channel == "whatsapp" and phone:
                    ok = send_visit_followup_whatsapp(phone, client.full_name, when, service_name,
                                                      business_name, language=client.language)
                if ok:
                    sent_count += 1
                    logger.info(f"Sent follow-up {channel} for visit {visit.id} to client {client.id}")
            except Exception as e:
                logger.error(f"Error sending follow-up for visit {visit.id}: {e}")
            if ok:
                mark_sent(db, f"followup_{channel}", str(visit.id))
        logger.info(f"Sent {sent_count} follow-up messages via {channel}")
        return sent_count
    except Exception as e:
        logger.error(f"Error sending visit follow-ups: {e}", exc_info=True)
        raise
    finally:
        db.close()
def queue_review_requests() -> int:
    """D9: one review request per completed visit, by email, in salons that ask for reviews."""
    from app.api.core import visit_reviews
    db: Session = SessionLocal()
    try:
        queued = visit_reviews.queue_requests(db)
        logger.info(f"Queued {queued} review requests")
        return queued
    finally:
        db.close()


def run_all_notification_tasks(channel: str = "email") -> dict:
    results = {
        "reminders": 0,
        "birthday_greetings": 0,
        "followups": 0,
    }
    try:
        results["reminders"] = send_automatic_reminders(channel=channel)
        results["birthday_greetings"] = send_birthday_greetings(channel=channel)
        results["followups"] = send_visit_followups(channel=channel)
        logger.info(f"Notification tasks completed: {results}")
        return results
    except Exception as e:
        logger.error(f"Error running notification tasks: {e}", exc_info=True)
        raise
