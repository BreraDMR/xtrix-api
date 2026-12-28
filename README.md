# Xtrix API

Backend for Xtrix, a business management platform: clients, visits, services, staff, salaries,
inventory, expenses, loyalty and analytics.

The web client lives in a separate repo: [BreraDMR/xtrix-web](https://github.com/BreraDMR/xtrix-web).

## Stack

FastAPI, SQLAlchemy, PostgreSQL, Alembic, Redis (optional, for rate limiting).

## Local setup

1. Copy `.env.example` to `.env` and fill in your values.
2. `pip install -r requirements.txt`
3. `alembic upgrade head`
4. `uvicorn app.main:app --reload`

Or just `docker compose up` for the API with Postgres and Redis.

In production set at least `DATABASE_URL`, `JWT_SECRET` and `CORS_ORIGINS` (comma-separated web client
origins) - nothing about the hosting is hardcoded.

## Deploying for free (test environment)

- **Database:** [Neon](https://neon.com) free plan (limits and sleep policy: see the Neon console). Copy the
  connection string, keep `?sslmode=require`.
- **API:** [Render](https://render.com) - "New Blueprint" on this repo picks up `render.yaml` (free Docker
  web service; sleeps after 15 min idle, ~1 min to wake). Fill in `DATABASE_URL`, `CORS_ORIGINS` and,
  if you want `/docs`, `DOCS_USERNAME`/`DOCS_PASSWORD`. Migrations run on every start; a failed
  migration stops the deploy.
- **Scheduled jobs:** `.github/workflows/jobs.yml` runs them every 15 minutes once the repo secrets
  `JOBS_DATABASE_URL` and `JOBS_JWT_SECRET` (plus `SMTP_*` for e-mail) are set.

Render's own free Postgres is deleted after 30 days, so it isn't used.

The demo frontend runs on Vercel. Set `VITE_API_URL` to the Render HTTPS origin, then set both
`FRONTEND_URL` and `CORS_ORIGINS` on the API to the Vercel HTTPS origin. Use the same European region
for Render and Neon. The free demo uses one API worker and in-memory fallback for Redis; unconfirmed
assistant plans are temporary and do not survive a restart. Add shared Redis before scaling workers.

Use Stripe test keys for the demo. Keep all credentials in hosting environment variables; `.env*`
files are excluded from Docker builds.

## Scheduled jobs

Reminders, follow-ups, birthday greetings, subscription expiry, low-stock e-mails and the monthly
finance archive don't run by themselves. The preferred way is the long-running worker
(`docker compose up worker`, or `python -m app.worker`): it drains the notification outbox every
few seconds in batches (`SELECT ... FOR UPDATE SKIP LOCKED`, so several workers are fine), backs off
when the database is unavailable, runs the frequent jobs every `JOBS_EVERY_MINUTES` and the daily
ones once a day from `JOBS_DAILY_HOUR` UTC, and stops cleanly on SIGTERM. Password reset e-mails and
public booking confirmations are also tried right after the request
(`NOTIFICATION_IMMEDIATE_DELIVERY`, on by default); whatever fails there stays in the outbox.
Without a worker, call the jobs from cron, e.g.

    */15 * * * *  python scripts/run_jobs.py visitor_mail released_slots reminders followups
    0 8 * * *     python scripts/run_jobs.py birthdays subscriptions low_stock finance_archive

Message jobs record sent messages in `notification_log`. Birthday greetings and thank-you notes
are marketing: they go only to clients with marketing consent for that salon, only when the salon
turned the type on in its notification settings (off by default), and carry an unsubscribe link.
Visits created, moved or cancelled by staff in the CRM send the client the same booking messages
as online bookings (salon switch, on by default; never for visits in the past).
SendPulse contact sync is off unless `SENDPULSE_CONTACT_SYNC_ENABLED=true`: the installation has
one address book, so syncing would put the clients of every salon into one list.
Messages to clients use the client's own `language`, e-mails to staff use their UI language
from preferences.

Monthly financial archives save one immutable document per business and month, with exact currency
slices and visit counts from one SQL snapshot. They describe quoted service values minus explicit
expenses, not cash receipts. Unfinished business/month jobs remain in Postgres and retry on later
runs, including after a month rollover. Repeating a run reuses saved documents; it does not reprice
history or backfill older months. Archive migrations refuse rollback while documents or jobs exist.

## Stripe checkout

Checkout reuses the user's open session for the same product. Choosing another plan expires that product's old session before creating
its replacement. `stripe_checkout_state` keeps the customer binding and the exact idempotent request
across network failures and e-mail changes; run migrations before deploying this code.

An unresolved attempt older than 23 hours returns 409 until it is reconciled with Stripe. It is never
blindly submitted again after Stripe's idempotency retention window. Subscription changes use cancel
and undo-cancellation; a paid tariff change needs a separate billing flow.

## API reference

`/docs` serves a [Scalar](https://scalar.com) page built from the same OpenAPI schema (Swagger UI and
ReDoc are off). In production it's behind HTTP Basic: set `DOCS_USERNAME` and `DOCS_PASSWORD`, or
leave them empty and there are no docs at all.

## API contract

`openapi.json` in the repo root is the contract the web client builds its types from
(`npx openapi-typescript openapi.json -o src/api/schema.ts` on the web side). After changing
endpoints or schemas run `python scripts/export_openapi.py` and commit the file; `check.sh`
fails if it's stale. Breaking changes get a `breaking:` prefix in the commit message.

What changed for the web app since 25.10.2026 (visitor cabinet, price corrections, balance due,
money by currency, cashback wallets, payroll currencies), with examples, error codes and UI notes:
[docs/web-handoff-2026-11.md](docs/web-handoff-2026-11.md).

What a native iPhone app for visitors can use today and what the API still lacks (account deletion,
push tokens, native sign-in, deep links, versioning), with sizes: [docs/mobile-app-api-gaps.md](docs/mobile-app-api-gaps.md).

## Checks

`./scripts/check.sh` - lint for real errors and the whole test suite against a throwaway Postgres
in Docker (or against `DATABASE_URL` if you set one; its name must contain `test`). CI runs the same
script.

## License

Proprietary. All rights reserved.

## Release branches

Work in `feature/*` branches, integrate into `develop`, then promote checked commits to `staging`.
The public demo (Render API, Neon database and Vercel web client) follows `staging` and uses Stripe sandbox;
every push to `staging` deploys it. `main` is production: it only takes a PR from `staging` with a green
`check`, and the API is deployed from it by hand. Promote the API first, then the web client, so each web
branch can validate against the API contract on the same branch. Production never shares a database or
keys with the demo.


### Released-slot matching retries

Migration `0089_released_slot_jobs` stores each released segment in the same transaction as visitor, guest and CRM cancellations or moves. Jobs contain only the old business/service/master/time and an internal release key; they contain no client contacts or booking tokens. Existing post-commit matching remains an accelerator, while the saved work survives an outage or restart.

`app.api.core.released_slot_queue.run_pending` processes the queue. Matching, offer creation, notification outbox rows and completion commit together; failures retain bounded retries until the slot starts. Concurrent runners skip claimed rows. The scheduled worker runs it as the `released_slots` job, right before `reminders`, which is what actually delivers the outbox. Deleting a visit (soft or hard) enqueues every freed segment in the same commit as the delete. Downgrade refuses to discard any stored jobs.

### Price corrections on settled visits

Once a visit has a payment, a gift redemption or bonus activity on it, `PUT /visits/{id}/price` refuses to change the quote. `POST /visits/{id}/price-corrections` is the explicit way to do it, e.g. 1000 CZK → 40 EUR. The old payments, refunds, gifts and bonuses are left exactly as they were, in their own currency. The visit gets the new quote, and migration `0090_visit_price_corrections` keeps an append-only row with the old and new quote, the settlement facts right before the change, the reason, who did it, and whether the old money should be refunded (`refund_due`) or kept (`retained`).

Nothing is converted: there is no FX anywhere. Refunding the old money is a separate step and is not triggered by the correction. The settlement projection reports money recorded under a replaced currency as `prior_currency_settlements`, per currency, and keeps flagging it until it is refunded. Retrying with the same `idempotency_key` and body returns the saved correction; the same key with other details is a conflict. Downgrade refuses to drop stored corrections.

### Visit reminders on the visitor's phone (Expo Push)

The mobile app registers its Expo push token with `PUT /visitor/push-tokens` (`X-Visitor-Token`, body `{token, platform}`) and drops it with `DELETE /visitor/push-tokens/{token}`. A token belongs to one visitor session: logout, logout-all, a password reset and account deletion remove the phone and erase its token from queued and sent reminder rows.

With `PUSH_NOTIFICATIONS_ENABLED=true` the reminder sweep adds one `notification_outbox` row per phone that can see the visit (`channel=push`, key `<reminder key>:push:<device id>`), at the same local time as the email reminder. It does not depend on the salon's email reminder switch: the visitor turned it on by allowing notifications. Right before sending the worker checks again that the session is live and the grant still stands. The text has the service, salon and time, never a manage link; `data.visit_id` lets the app open the visit. `DeviceNotRegistered` from Expo forgets the token instead of retrying. Pilot mode and the `capture` transport never send pushes. Push rows are not shown in the salon's delivery log.

### Visitor proof mail (register, password reset, email change)

`VISITOR_AUTH_MAIL_MODE` is `disabled` by default. `capture` keeps links in process memory for local checks (development/test only). `live` sends them through the normal email transport (SMTP or Gmail, same settings as salon notifications) in any environment.

In `live` mode the request stores the challenge and a `visitor_proof_mail_jobs` row in one transaction, tries to send right after commit and answers 202 either way; whatever didn't go out is retried by the `visitor_mail` job until the link expires (5 attempts). The raw link token is AES-GCM encrypted and bound to its challenge row; it is wiped once the job is sent, expired, cancelled or failed. A used, expired or deleted challenge is never mailed.

`VISITOR_PROOF_MAIL_KEYS` holds `key_id:base64url-32-bytes`, comma-separated; the first key encrypts, all of them decrypt. Generate one with `python -c "import os,base64;print('k1:'+base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip('='))"`. Keep an old key until its queued jobs are done. Live mode without a valid key answers 503 and writes nothing. Delivery is at-least-once: a crash between the provider accepting a mail and the job being marked can send the same link twice.

### Test contacts

In production the transport refuses (`skipped`, `test_contact`) any message to a known fake contact, for the platform sender and salon keys alike: reserved domains (`example.com/.org/.net`, `*.example`, `*.test`, `*.invalid`, `*.localhost`), the demo seed's `+420700900…` and Twilio's `+1500555…` numbers, plus `TEST_CONTACT_DOMAINS` and `TEST_CONTACT_PHONE_PREFIXES` (comma-separated). Other environments send to them as before.

### BulkGate SMS

A salon can plug in its own BulkGate application for SMS (`sms` / `bulkgate`, keys `application_id` and `application_token`). The sender is the salon's registered name (3–11 letters, digits or spaces, sent as `gText`) or its own verified number (`+420…`, sent as `gOwn`). Messages go to the Simple transactional API; text outside ASCII goes as Unicode. BulkGate's error `type` is kept (`bulkgate:invalid_phone_number` is final, others are retried). SMS to clients still need the SMS channel turned on (decision 21.10); until then only the owner's test SMS uses it.

Delivery reports: with `PUBLIC_API_URL` set, `GET /channels/accounts` shows `delivery_report_url` for a BulkGate account (`/public/bulkgate/{id}/{token}`, the token an HMAC of the id with `JWT_SECRET`, never stored); the owner pastes it into the application's "URL delivery reports". Status 1 marks the salon's outbox row `delivery_status=delivered` (with `delivered_at`), 3 `undelivered`, 2 and 13 change nothing; status 10 (an incoming SMS) lands in the inbox, attached to the salon's client with that phone if there is one. Changing `JWT_SECRET` changes the address.

### WhatsApp through Twilio

A salon plugs in its own Twilio account for WhatsApp (`whatsapp` / `twilio`, keys `account_sid` and `auth_token`, sender its WhatsApp number `+420…`; decision 06.12). Messages go to Twilio's Messages API from `whatsapp:<sender>`. With `PUBLIC_API_URL` set, `GET /channels/accounts` shows `delivery_report_url` for a Twilio account (`/public/twilio/{id}/{token}`, the token an HMAC of the id with `JWT_SECRET`); the owner pastes it into the WhatsApp sender's "When a message comes in" in Twilio, and every salon message asks for status callbacks to the same address. Each request must carry `X-Twilio-Signature` made with the salon's auth token over that address and the posted fields — otherwise 403; another `AccountSid` is ignored. `read` and `delivered` mark the outbox row `delivered`, `failed` and `undelivered` `undelivered`; an incoming message lands in the inbox (attached to the salon's client with that phone). The answer is empty TwiML (no automatic reply). Business-initiated messages outside WhatsApp's 24-hour window need approved templates — not here yet.

### Salon Telegram bot

A salon plugs in its own bot (`telegram` / `telegram_bot` channel account). The owner's test calls `getMe` (the username must match the sender) and `setWebhook` to `PUBLIC_API_URL/public/telegram/salons/{id}/webhook` with a fresh secret; only its sha256 is stored, and without `PUBLIC_API_URL` the bot stays unchecked. Capture mode and the pilot make no Telegram call. `POST /public/booking-management/telegram` (`X-Booking-Token`) gives the guest a one-time `t.me/<bot>?start=<token>` link (7 days); `/start <token>` in that bot ties the chat to the client of that salon only, and the reply goes back in the webhook answer.

Once a client has linked their chat, every visit message (created, moved, cancelled, reminder) is also queued for that chat (`channel=telegram`, key `<email key>:tg`), and only there for a client without an email. It leaves through the salon's bot only; without a working bot the row is `skipped` with `salon_bot_unavailable`, never sent by the Xtrix service bot (a Telegram user id is the same for every bot). Capture and the pilot apply as for every channel.

The Telegram reminder carries two buttons: "Confirm" (`confirm:<visit id>`) and "Manage booking" (the booking page link). A press confirms the visit only from the client's own linked chat, for their visit in this salon, and only while it can still be confirmed (same rule as the booking page); the bot's webhook gets `callback_query` updates for that.

### Inbox

Text messages to a salon's bot (anything that isn't a command) land in `conversations` / `conversation_messages`: one conversation per salon, channel and chat, attached to the client whose chat is linked, otherwise a lead titled with the sender's Telegram name until the chat gets linked. `GET /inbox/conversations` lists them newest first with the unread count, `GET /inbox/conversations/{id}/messages` returns the last 200 and marks the conversation read, `POST /inbox/conversations/{id}/messages` sends an answer right away through the salon's own bot and keeps it with its status (`sent`, `captured`, `skipped`, `failed`); without a working bot it is `skipped`, never sent by the Xtrix bot. Access is the same as the notification settings.

### Message templates

The owner rewrites the four visit messages (`booking_created`, `booking_reminder`, `booking_changed`, `booking_cancelled`) per language with `PUT /businesses/me/message-templates` (`kind`, `language`, `subject`, `body`), resets them with `DELETE ?kind=&language=` and previews them with `POST /businesses/me/message-templates/preview`. Only `{name}`, `{when}`, `{service}`, `{team}`, `{link}` and `{sign}` are accepted, and they are filled by plain substitution. Every visit message ends with "Sent from Xtrix" in the client's language, added by the renderer after the salon's text.

### Salon channel accounts

A salon owner plugs in the salon's own SMTP, Twilio number (SMS, WhatsApp) or Telegram bot with `PUT /channels/accounts`; `GET /channels/providers` lists the keys each provider needs and what its channel allows (`can_start_conversation`, `reply_window_hours`, `needs_template`, `max_length`). The keys are write-only: they are stored as one AES-GCM blob bound to the salon, channel and provider, and the API only returns which fields are set. `CHANNEL_ACCOUNT_KEYS` has the same format as `VISITOR_PROOF_MAIL_KEYS` and its own keys; without it the save answers 503 and nothing is written. Keep an old key in the list while accounts saved with it exist. `POST /channels/accounts/{id}/test` sends a test message to the owner's own email or phone; only a real send marks the account `verified` (a failure marks it `failed` with the error code, capture and the pilot change nothing). Once verified, what the salon says to its clients (visit messages, campaigns, waitlist offers, portal login) on email, SMS and WhatsApp leaves through the salon's account; everything else, unverified accounts and a key that no longer opens fall back to the platform sender. Capture mode and the pilot gate apply first, exactly as for the platform sender.


### Message routes and prepaid SMS

The owner picks a route for each client message with `PUT /businesses/me/message-routes`: `free` (e-mail and the salon's bot), `sms_backup` / `whatsapp_backup` (the same, and the paid channel when they did not reach the client), `sms` / `whatsapp` (the paid channel first, the free ones when it did not get there) or `off`. A route whose paid channel can't send right now behaves like `free`. Salons with the older `PUT /businesses/me/channel-chain` keep it for the messages they never picked a route for. SMS texts are short, open with the salon's name and fit one part where the language allows it (`app/api/core/sms_templates.py`).

SMS leave through the salon's own verified account or, without one, through the platform's BulkGate application (`BULKGATE_APPLICATION_ID`, `BULKGATE_APPLICATION_TOKEN`, `BULKGATE_SENDER`), paid from the salon's prepaid parts. Parts are taken before the send and given back when the message did not leave or came back undelivered; every change is a row of the append-only `sms_ledger`. For the refunds of undelivered messages paste the address printed by `python scripts/bulkgate_report_url.py` into BulkGate as the application's delivery report URL. `python scripts/grant_sms.py <business id> <parts> <note>` shows what a manual grant would do, `--apply` does it.

Parts come from packs bought once through Stripe Checkout (`GET /businesses/me/sms`, `POST /businesses/me/sms/checkout`; the prices are in `app/api/core/sms_packs.py`), credited by the signed webhook only: the Stripe endpoint needs `checkout.session.completed` and `checkout.session.async_payment_succeeded`. The first paid CRM invoice brings 50 parts. The `sms_balance` job warns the owner at a fifth of the last top-up's level and at zero, once per top-up.

Nothing is sent by SMS or WhatsApp until `CHANNEL_CHAIN_DELIVERY_ENABLED` is on; in the pilot SMS also need `PILOT_SMS_DELIVERY_ENABLED`, and WhatsApp stays closed.

### Old visits without a currency

Visits saved before visits kept their own currency have `currency_snapshot = NULL`, and money reports don't add them up: the salon's current currency is not proof of what they were. The owner can say it on purpose: `GET /businesses/me/legacy-visit-currency` shows how many such visits there are, and `POST /businesses/me/legacy-visit-currency/confirm` with `{"currency": "CZK", "expected_count": <that number>}` labels exactly those rows and writes an audit entry. A changed count is refused, rows that already have a currency are never touched, and staff can't do it.
