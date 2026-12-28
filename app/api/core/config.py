from decimal import Decimal
from typing import Literal
from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
PLACEHOLDER_JWT_SECRETS = {
    "change-me-minimum-32-characters-long",
    "test-secret-key-minimum-32-characters-long-for-testing",
    "put-a-random-string-of-at-least-32-chars-here",
}
class Settings(BaseSettings):
    database_url: str = Field(
        ...,
        description="SQLAlchemy DSN (postgresql://user:password@host:port/dbname)",
    )
    @field_validator("database_url")
    @classmethod
    def use_psycopg2_driver(cls, v: str) -> str:
        # SQLAlchemy 2.1 maps a bare postgresql:// to psycopg 3, but we ship psycopg2.
        # Railway & co hand out bare URLs, so pin the driver here once for everyone.
        for prefix in ("postgres://", "postgresql://"):
            if v.startswith(prefix):
                return "postgresql+psycopg2://" + v[len(prefix):]
        return v
    # SQLAlchemy pool per process (api and worker each get their own). The default 5+10 ran out
    # on a busy salon calendar, so the self-hosted stack sets these higher in .env.
    db_pool_size: int = Field(5, ge=1, description="Connections kept open in the pool")
    db_max_overflow: int = Field(10, ge=0, description="Extra connections allowed on top of the pool when it's busy")
    db_pool_timeout: int = Field(30, ge=1, description="Seconds to wait for a free connection before giving up")
    redis_url: str = Field("redis://localhost:6379/0")
    jwt_secret: str = Field(
        ...,
        min_length=32,
        description="JWT secret key for token signing (at least 32 chars)",
    )
    jwt_algorithm: str = "HS256"
    # short on purpose: a leaked access token is good for half an hour, the client refreshes
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 30
    crm_trial_duration_days: int = Field(
        default=7,
        description="Duration in days for new CRM payer trials without credit card (D02 policy)",
    )
    pilot_mode_enabled: bool = Field(False, description="Enforce the invite-only seven-day pilot and disable checkout")
    pilot_invited_emails: str = Field("", description="Comma-separated exact email addresses invited to register in pilot mode")
    pilot_open_signup: bool = Field(False, description="Let any verified Google account register in pilot mode, the invite list is skipped")
    max_login_attempts: int = Field(
        default=5,
        description="Failed logins per (account, IP) before that pair is refused",
    )
    lockout_duration_minutes: int = Field(
        default=30,
        description="Window for max_login_attempts per (account, IP) - that pair is refused for it",
    )
    login_account_failure_limit: str = Field(
        default="50/hour",
        description="Failed logins per account from all IPs; past it only IPs with no failures may try",
    )
    # questionnaire files; a Docker volume in production, part of the backup. Empty = uploads off
    files_dir: str = Field("")
    # LEGAL-03 (XT-647): versions of the published texts accepted at sign-up; empty = not published, nothing asked
    legal_terms_version: str = Field("", description="Terms of use (VOP) for salons and specialists")
    legal_dpa_version: str = Field("", description="Data processing agreement, accepted with the terms")
    legal_visitor_terms_version: str = Field("", description="Terms of the visitor account")
    # XT-1195: the pages of those texts the sign-up checkbox links to; offered only with a published version
    legal_terms_url: str = Field("", description="Page of the terms of use")
    legal_dpa_url: str = Field("", description="Page of the data processing agreement")
    legal_visitor_terms_url: str = Field("", description="Page of the visitor account terms")
    # XT-1208: «Write to us» in the CRM help panel e-mails here; empty = the form is off
    support_email: str = Field("", description="Support address for messages from the help panel")
    # XT-1209: keep the «up to N employees» of the plan when hiring and changing plans; off until switched on
    plan_employee_limits_enabled: bool = False
    # LEGAL-06 (XT-648): days to keep, then erase for good; 0 = keep (the default until the periods are agreed)
    retention_outbox_days: int = Field(0, ge=0, description="Delivered or given-up outbox rows")
    retention_audit_days: int = Field(0, ge=0, description="Security journal (audit_logs)")
    retention_assistant_days: int = Field(0, ge=0, description="Assistant chats, counted from the last change")
    retention_questionnaire_days: int = Field(0, ge=0, description="Questionnaire answers and their files")
    # C4: visit messages falling back to the salon's WhatsApp / SMS write to real people at the salon's cost
    channel_chain_delivery_enabled: bool = Field(False, description="Let salons' channel chains send (C4)")
    # XT-1229: the platform's own BulkGate application for salons without an SMS account; both empty = none
    bulkgate_application_id: str = Field("")
    bulkgate_application_token: SecretStr = SecretStr("")
    bulkgate_sender: str = Field("", description="Empty - BulkGate's system number, +420... - our own, else a text sender")
    # internal task board at /board: its two logins; both empty = the board answers 404
    board_damir_password: str = Field("")
    board_alex_password: str = Field("")
    board_dezhurny_password: str = Field("")
    stripe_api_key: str = Field("")
    stripe_webhook_secret: str = Field("")
    # Environments that share one Stripe account tell their objects apart by metadata.env.
    # Empty: the frontend host (xtrix.cz, xtrix-crm.vercel.app), which already differs per environment.
    stripe_env: str = Field("")
    # Objects made before the tag existed belong to nobody unless this is on
    stripe_accept_untagged: bool = Field(False)
    # service deposits use their own provider namespace; empty means deposits stay off.
    # only the sandbox adapter ships in this release - live merchant onboarding is D04.
    service_payment_provider: str = Field("")
    service_payment_merchant: str = Field("xtrix-service-sandbox")
    # the platform's legal entity on our invoices; without name, address and ICO no invoice is issued
    invoice_seller_name: str = Field("")
    invoice_seller_address: str = Field("")
    invoice_seller_ico: str = Field("")
    invoice_seller_dic: str = Field("")
    invoice_seller_registry: str = Field("", description="Commercial register line, e.g. the court and file number")
    invoice_seller_vat_payer: bool = Field(False)
    invoice_vat_rate: Decimal = Field(Decimal("21"), ge=0, le=100)
    invoice_timezone: str = Field("Europe/Prague", description="Dates on invoices are the seller's local dates")
    # paying the subscription by bank transfer (I3); empty account = only cards
    invoice_bank_account: str = Field("", description="The platform's account printed on bank transfer invoices")
    invoice_transfer_days: int = Field(14, ge=1, le=60, description="Days to pay a bank transfer invoice")
    service_payment_webhook_secret: str = Field("")
    # signing secret of the Stripe endpoint that receives Checkout events for client deposits (G3)
    stripe_connect_webhook_secret: str = Field("")
    apple_shared_secret: str = Field("")
    apple_webhook_token: str = Field("")
    google_service_account_json: str = Field("")
    google_client_id: str = Field("", description="Google Identity Services web client ID; empty disables Google login")
    # W55: native OAuth client ids of the visitor app; both empty keep Google sign-in in the app off
    google_app_client_id_android: str = Field("", description="Google OAuth client ID of the visitor app on Android")
    google_app_client_id_ios: str = Field("", description="Google OAuth client ID of the visitor app on iOS")
    google_webhook_token: str = Field("")
    # H3: the OAuth client for writing masters' visits into their Google Calendar (scope calendar.app.created);
    # empty client id or secret = the feature is off. The redirect URI is the web page that hands the code back.
    google_calendar_client_id: str = Field("")
    google_calendar_client_secret: SecretStr = SecretStr("")
    google_calendar_redirect_uri: str = Field("")
    erl_webhook_token: str = Field("")
    smtp_host: str = Field("")
    smtp_port: int = Field(587)
    smtp_user: str = Field("")
    smtp_password: str = Field("")
    smtp_from: str = Field("")
    email_provider: Literal["smtp", "gmail"] = "smtp"
    gmail_from: str = ""
    gmail_oauth_client_id: str = ""
    gmail_oauth_client_secret: SecretStr = SecretStr("")
    gmail_refresh_token: SecretStr = SecretStr("")
    gmail_delivery_enabled: bool = False
    gmail_allowed_recipients: str = ""
    # staging: real mail only to these, whatever the provider ("a@x.cz,@team.cz"; empty = everyone)
    email_allowed_recipients: str = ""
    pilot_email_delivery_enabled: bool = False
    # XT-1231: the same for SMS only; visit messages also need CHANNEL_CHAIN_DELIVERY_ENABLED
    pilot_sms_delivery_enabled: bool = False
    # D10: scheduled salon exports really leave only with this on; the salon's own switch alone sends nothing
    auto_export_delivery_enabled: bool = False
    # live = encrypted durable jobs delivered through the notification transport (any environment)
    visitor_auth_mail_mode: Literal["disabled", "capture", "live"] = "disabled"
    # "key_id:base64url-32-bytes[,older_id:key...]" - the first one encrypts, all of them decrypt
    visitor_proof_mail_keys: SecretStr = SecretStr("")
    # visit reminders on the visitor's phone; off until someone decides real phones may get them
    push_notifications_enabled: bool = False
    # optional: Expo accepts unauthenticated sends unless "enhanced security" is on for the project
    expo_push_access_token: SecretStr = SecretStr("")
    # C10: the AI administrator in chats on Claude Opus; empty - it works on the LLM_* pool instead
    ai_admin_anthropic_api_key: SecretStr = SecretStr("")
    # the Xtrix service bot (one for the platform); without a token nothing is sent, without a secret no webhook
    telegram_bot_token: SecretStr = SecretStr("")
    telegram_bot_username: str = ""
    telegram_webhook_secret: SecretStr = SecretStr("")
    # XT-1000 (B4): nightly encrypted database copy to this chat through the bot above; off without chat or key
    backup_telegram_chat_id: str = ""
    backup_public_key: str = Field("", description="base64 X25519 public key; the private one stays off the server")
    backup_part_mb: int = Field(45, ge=1, le=49, description="Part size under the Bot API's 50 MB file limit")
    backup_hour_utc: int = Field(2, ge=0, le=23)
    # where Telegram reaches this API (https://api.xtrix.cz); salons' bots get their webhook here (C2)
    public_api_url: str = ""
    # production never messages these (decision 22.11): extra domains and phone prefixes, comma-separated,
    # on top of the reserved ones in notification_transport
    test_contact_domains: str = ""
    test_contact_phone_prefixes: str = ""
    # salons' own channel keys (C1), same format as VISITOR_PROOF_MAIL_KEYS; empty = salons can't save keys
    channel_account_keys: SecretStr = SecretStr("")

    @property
    def email_provider_configured(self) -> bool:
        if self.email_provider == "gmail":
            return bool(self.gmail_from and self.gmail_oauth_client_id
                        and self.gmail_oauth_client_secret.get_secret_value()
                        and self.gmail_refresh_token.get_secret_value())
        return bool(self.smtp_host and self.smtp_from)

    def email_recipient_allowed(self, address: str) -> bool:
        allowed = {item.strip().casefold() for item in self.email_allowed_recipients.split(",") if item.strip()}
        if not allowed:
            return True
        address = address.strip().casefold()
        return address in allowed or "@" + address.rpartition("@")[2] in allowed

    def channel_open(self, channel: str) -> bool:
        """The one rule of the pilot: every channel is closed, e-mail and SMS open by their own switch."""
        if not self.pilot_mode_enabled:
            return True
        return {"email": self.pilot_email_delivery_enabled, "sms": self.pilot_sms_delivery_enabled}.get(channel, False)

    @property
    def email_delivery_available(self) -> bool:
        return (self.email_provider_configured
                and (self.email_provider != "gmail" or self.gmail_delivery_enabled)
                and self.channel_open("email"))

    notification_transport: str = Field(
        "",
        description="Notification transport: empty/live uses configured providers, capture stores messages in memory without sending",
    )
    notification_immediate_delivery: bool = Field(
        True,
        description="Try password resets and booking confirmations right after the request instead of waiting for the worker",
    )
    capture_mail_file: str = Field(
        "",
        description="Optional JSONL file for messages caught by the capture transport; local checks only",
    )
    twilio_sid: str = Field("")
    twilio_token: str = Field("")
    twilio_from: str = Field("")
    twilio_whatsapp_from: str = Field("", description="Twilio WhatsApp sender (format: whatsapp:+1234567890)")
    sms_plain_latin: bool = Field(
        True, description="SMS without the diacritics the GSM alphabet lacks: 160 characters a part instead of 70 (W67)")
    sendpulse_client_id: str = Field("", description="SendPulse API Client ID")
    sendpulse_client_secret: str = Field("", description="SendPulse API Client Secret")
    sendpulse_address_book_id: int = Field(0, description="SendPulse Address Book ID for contacts")
    sendpulse_from_email: str = Field("", description="SendPulse sender email address")
    sendpulse_from_name: str = Field("", description="SendPulse sender name")
    sendpulse_sms_sender: str = Field("", description="SendPulse SMS sender name")
    # one SendPulse address book would hold the clients of every salon together, so the
    # contact sync stays off until there is a per-salon setup and a decision to use it
    sendpulse_contact_sync_enabled: bool = Field(False, description="Allow syncing clients and users to SendPulse")
    cors_origins: str = Field(
        default="",
        description="Allowed CORS origins (comma-separated)",
    )
    def get_cors_origins_list(self) -> list[str]:
        if not self.cors_origins:
            return []
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]
    environment: str = Field(
        default="development",
        description="Environment: development, staging, production",
    )
    rate_limit_enabled: bool = Field(
        default=True,
        description="Enable rate limiting",
    )
    rate_limit_default: str = Field(
        default="1000/hour",
        description="Default rate limit (e.g., '1000/hour', '100/minute')",
    )
    rate_limit_login: str = Field(
        default="10/minute",
        description="Per-IP rate limit for login (a salon's staff often share one IP; per-account protection is separate)",
    )
    rate_limit_signup: str = Field(
        default="5/minute;30/hour",
        description="Per-IP rate limit for public signup",
    )
    log_level: str = Field(
        default="INFO",
        description="Logging level: DEBUG, INFO, WARNING, ERROR, CRITICAL",
    )
    log_file: str = Field(
        default="logs/app.log",
        description="Path to log file",
    )
    log_errors_file: str = Field(
        default="logs/errors.log",
        description="Path to errors log file",
    )
    trust_proxy: bool = Field(False, description="Behind our own proxy (Render etc.): take the client IP from the last X-Forwarded-For hop")
    trusted_proxy_hops: int = Field(1, ge=1, le=5, description="How many proxies of ours append to X-Forwarded-For; the client is that many hops from the right")
    docs_username: str = Field("", description="HTTP Basic login for /docs in production (empty = docs off)")
    docs_password: str = Field("", description="HTTP Basic password for /docs in production")
    csp_policy: str = Field(
        default="",
        description="Content-Security-Policy header value (empty for default)",
    )
    enable_hsts: bool = Field(
        default=True,
        description="Enable HSTS header (only for HTTPS)",
    )
    detailed_errors: bool = Field(
        default=False,
        description="Enable detailed error messages (recommended for development only)",
    )
    frontend_url: str = Field(
        default="http://localhost:3000",
        description="Frontend URL for generating QR code access links",
    )
    @model_validator(mode="after")
    def no_placeholder_secret_in_production(self):
        # these strings are public (repo, compose, CI) - a token signed with them can be forged by anyone
        if self.environment == "production" and self.jwt_secret in PLACEHOLDER_JWT_SECRETS:
            raise ValueError("JWT_SECRET is a public placeholder, set a real random secret in production")
        # the sandbox adapter is a local check tool, never a live money path
        if self.environment == "production" and self.service_payment_provider:
            raise ValueError("SERVICE_PAYMENT_PROVIDER is sandbox-only; live providers need D04 approval")
        return self
    # .env also holds keys read elsewhere (LLM_* for app/ai) - ignore them instead of refusing to start
    model_config = SettingsConfigDict(env_file=".env", case_sensitive=False, populate_by_name=True, extra="ignore")
settings = Settings()
