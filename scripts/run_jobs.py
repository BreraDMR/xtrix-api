"""Scheduled jobs: freed-slot matching, reminders, follow-ups, birthdays, subscriptions, low stock, monthly archive.

Nothing in the app runs these on its own, so either:
  python -m app.worker                       # long-running worker (docker-compose "worker" service)
  python scripts/run_jobs.py reminders ...   # one-off, e.g. from cron or the GitHub Actions job
  python scripts/run_jobs.py --loop          # the old simple loop, kept for compatibility

Reminders are materialized in the notification outbox and delivered through the configured
transport; the old direct reminder path is no longer scheduled. Greetings and follow-ups keep
their own sent log. Every job is safe to run as often as you like: outbox event keys and the
sent log stop duplicates, and a failed delivery is retried on a later run.

Env: JOBS_CHANNEL (email|sms|whatsapp, default email) for greetings/follow-ups,
JOBS_EVERY_MINUTES (default 15), JOBS_DAILY_HOUR (UTC hour from which the daily ones may go
out, default 8). NOTIFICATION_TRANSPORT=capture keeps outbox messages in memory for local checks.
"""
import argparse
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.api.core import delivery_alerts, expo_receipts, finance_tasks, import_service, notification_jobs, notification_tasks, subscription_tasks  # noqa: E402
from app.api.core import auto_export, morning_digest, offsite_backup, released_slot_queue, retention, salon_exit, visitor_proof_mail  # noqa: E402
from app.api.core import channel_chain, google_calendar, salon_webhooks, sms_alerts, subscription_prices  # noqa: E402
from app.api.core.clock import utcnow  # noqa: E402
from app.api.core.logger import logger  # noqa: E402

CHANNEL = os.environ.get("JOBS_CHANNEL", "email")


def _ai_admin():
    # imported when it runs, like in app/worker.py: a broken AI setup must not stop the other jobs
    from app.ai import chat_admin
    return chat_admin.run_scheduled()


FREQUENT = {
    "import_sources": import_service.purge_expired_sources,
    # visitor register/reset/email-change links that didn't go out right away
    "visitor_mail": visitor_proof_mail.run_scheduled,
    # before reminders, so waitlist offers made from freed slots go out in the same round
    "released_slots": released_slot_queue.run_scheduled,
    "reminders": notification_jobs.sync_and_deliver,
    # every round: each salon's own hour in its own time zone, once a day (R11)
    "morning_digest": morning_digest.run_scheduled,
    # D10: each salon's interval slot, once; sends nothing while AUTO_EXPORT_DELIVERY_ENABLED is off
    "auto_export": auto_export.run_scheduled,
    "campaigns": notification_jobs.deliver_campaigns,
    "followups": lambda: notification_tasks.send_visit_followups(CHANNEL),
    # queued here, delivered by the next reminders run with the rest of the outbox
    "review_requests": notification_tasks.queue_review_requests,
    # after reminders, so this round's failures are already in the outbox
    "delivery_alerts": delivery_alerts.run_scheduled,
    # receipts of pushes sent at least 15 minutes ago
    "expo_receipts": expo_receipts.run_scheduled,
    # C4: visit messages that reached nobody go on to the salon's next channel; the next round delivers them
    "channel_chain": channel_chain.run_scheduled,
    # XT-1230: the owner hears that the prepaid SMS run out; parts a dead worker left behind come back
    "sms_balance": sms_alerts.run_scheduled,
    # R22: visit webhooks of the salons that set them up
    "salon_webhooks": salon_webhooks.run_scheduled,
    # H3: masters' visits into their own Google Calendar; nothing to do without the OAuth client
    "google_calendar": google_calendar.run_scheduled,
    # C10: chat messages waiting for the AI administrator, only in salons that have it
    "ai_admin": _ai_admin,
    # B4: the nightly encrypted copy outside the server; off without the bot, the chat and the key
    "offsite_backup": offsite_backup.run_scheduled,
}
DAILY = {
    "birthdays": lambda: notification_tasks.send_birthday_greetings(CHANNEL),
    "subscriptions": subscription_tasks.run_all_subscription_tasks,
    # R23: a told price reaches Stripe a few days before the renewal that brings it
    "subscription_prices": subscription_prices.run_scheduled,
    "low_stock": subscription_tasks.process_product_notifications,
    "finance_archive": finance_tasks.check_and_run_monthly_archive,
    # salons whose owner asked to close them 90 days ago go to the archive, nothing is erased (R12)
    "salon_deletion": salon_exit.run_scheduled,
    # LEGAL-06: erases nothing while every RETENTION_*_DAYS is 0
    "retention": retention.run_scheduled,
}
JOBS = {**FREQUENT, **DAILY}


def run(names) -> bool:
    ok = True
    for name in names:
        try:
            result = JOBS[name]()
            logger.info(f"job {name}: {result}")
        except Exception as e:
            # one broken job must not stop the others
            ok = False
            logger.error(f"job {name} failed: {e}", exc_info=True)
    return ok


def loop() -> None:
    every = int(os.environ.get("JOBS_EVERY_MINUTES", "15")) * 60
    daily_hour = int(os.environ.get("JOBS_DAILY_HOUR", "8"))
    logger.info(f"jobs worker started: every {every // 60} min, daily jobs from {daily_hour}:00 UTC, greeting channel {CHANNEL}")
    while True:
        names = list(FREQUENT)
        # daily ones are idempotent too, the hour just keeps birthday wishes from arriving at 3 a.m.
        if utcnow().hour >= daily_hour:
            names += list(DAILY)
        run(names)
        time.sleep(every)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("jobs", nargs="*", choices=[*JOBS, "all"], help="jobs to run once")
    parser.add_argument("--loop", action="store_true", help="keep running as a worker")
    args = parser.parse_args()
    if args.loop:
        loop()
        return 0
    names = list(JOBS) if not args.jobs or "all" in args.jobs else args.jobs
    return 0 if run(names) else 1


if __name__ == "__main__":
    sys.exit(main())
