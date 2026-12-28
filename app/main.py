from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from slowapi.errors import RateLimitExceeded
from sqlalchemy.exc import SQLAlchemyError
import time
from app.api.core.config import settings
from app.api.core.logger import logger
from app.api.middleware.security_headers import SecurityHeadersMiddleware
from app.api.v1.endpoints import (
    clients, client_notes, client_overview, metrics, services, users, visits, subscriptions, schedules, 
    analytics, audit, archiving, specialist_profiles, client_relations, employees, businesses, products, expenses, loyalty, user_preferences,
    assistant, assistant_conversations, offers, onboarding, public_booking, questionnaires,
    questionnaire_answers, questionnaire_attachments, public_booking_manage, service_payments,
    notification_settings, notification_deliveries, business_features, payroll_settings, payroll_rules, password_reset, client_portal, waitlist, gifts,
    campaigns, reviews, visit_series, calendar_feed, google_calendar, promo_codes, referrals, business_audit, business_imports, google_login, visitor_account, visitor_history, visitor_push, visitor_wallet, telegram, platform, payment_connect,
    channel_accounts, message_templates, salon_telegram, inbox, bulkgate_reports, client_fields, resources, business_owners, salon_roles, money_accounts, stock, salon_plan, client_tags, salon_api, client_segments, client_duplicates,
    twilio_webhooks, tasks, visit_work, salon_exit, leave_requests, auto_export, web_analytics, instagram_webhooks, channel_chain, message_routes, sms, visitor_questionnaire, board,
)
from app.api.v1.endpoints import visitor_review
from app.api.v1.endpoints import public_legal
from app.api.v1.endpoints import support
from app.api.core import error_handlers
from app.api.core.features import require_feature
from app.api.core.section_access import require_section
from app.api.middleware.rate_limit import DefaultRateLimitMiddleware, limiter, rate_limit_exceeded_handler
from app.api.middleware.trailing_slash import TrailingSlashMiddleware
app = FastAPI(
    title="Xtrix API",
    version="1.0.0",
    redirect_slashes=False,  # TrailingSlashMiddleware below takes both spellings, no 307
    docs_url=None,  # /docs is the Scalar page below
    redoc_url=None,
)
app.add_exception_handler(RequestValidationError, error_handlers.validation_exception_handler)
app.add_exception_handler(SQLAlchemyError, error_handlers.database_exception_handler)
# starlette's class, so the router's own 404/405 come out in our format too (FastAPI's is a subclass)
app.add_exception_handler(StarletteHTTPException, error_handlers.http_exception_handler)
app.add_exception_handler(Exception, error_handlers.general_exception_handler)
DOCS_PATHS = ("/docs", "/openapi.json")
@app.middleware("http")
async def protect_docs(request: Request, call_next):
    # in production the API reference sits behind HTTP Basic (a browser can't send a Bearer
    # header when you just open a page); no DOCS_USERNAME/DOCS_PASSWORD configured = no docs at all
    if request.url.path in DOCS_PATHS and settings.environment == "production":
        from fastapi.responses import JSONResponse, Response
        if not (settings.docs_username and settings.docs_password):
            return JSONResponse(status_code=404, content={"detail": "Not Found"})
        if not _docs_credentials_ok(request.headers.get("Authorization", "")):
            return Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="Xtrix API docs"'})
    return await call_next(request)
def _docs_credentials_ok(header: str) -> bool:
    import base64
    import hmac
    if not header.startswith("Basic "):
        return False
    try:
        user, _, password = base64.b64decode(header[6:]).decode("utf-8").partition(":")
    except Exception:
        return False
    return hmac.compare_digest(user, settings.docs_username) & hmac.compare_digest(password, settings.docs_password)
@app.get("/docs", include_in_schema=False)
def api_reference():
    # Scalar instead of Swagger UI / ReDoc
    from scalar_fastapi import get_scalar_api_reference
    return get_scalar_api_reference(openapi_url=app.openapi_url, title="Xtrix API")
@app.middleware("http")
async def fix_proxy_headers(request: Request, call_next):
    if request.headers.get("X-Forwarded-Proto") == "https":
        request.scope["scheme"] = "https"
    elif request.headers.get("X-Forwarded-Ssl") == "on":
        request.scope["scheme"] = "https"
    response = await call_next(request)
    return response
# the default limiter sits inside the security headers, so its own 429 gets them too
# (added before = wrapped by everything added after)
app.add_middleware(DefaultRateLimitMiddleware)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(TrailingSlashMiddleware, router=app.router)
@app.middleware("http")
async def log_requests(request: Request, call_next):
    start_time = time.time()
    logger.info(
        f"Request: {request.method} {request.url.path} - "
        f"Client: {request.client.host if request.client else 'unknown'}"
    )
    try:
        response = await call_next(request)
        process_time = time.time() - start_time
        from app.api.core.monitoring import metrics_collector
        metrics_collector.record_request(
            request.method,
            request.url.path,
            response.status_code,
            process_time
        )
        logger.info(
            f"Response: {request.method} {request.url.path} - "
            f"Status: {response.status_code} - "
            f"Time: {process_time:.3f}s"
        )
        return response
    except Exception as e:
        process_time = time.time() - start_time
        from app.api.core.monitoring import metrics_collector
        metrics_collector.record_request(
            request.method,
            request.url.path,
            500,
            process_time
        )
        logger.error(
            f"Error: {request.method} {request.url.path} - "
            f"Exception: {str(e)} - "
            f"Time: {process_time:.3f}s",
            exc_info=True,
        )
        raise
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, rate_limit_exceeded_handler)
def get_cors_origins():
    dev_origins = [
        "http://localhost:3000",
        "http://localhost:5173",
        "http://127.0.0.1:3000",
        "http://127.0.0.1:5173",
    ]
    env_origins = settings.get_cors_origins_list()
    if settings.environment == "production":
        # production origins come only from CORS_ORIGINS - hosting isn't hardcoded anymore
        return env_origins
    else:
        return list(set(dev_origins + env_origins))  
if settings.environment == "production":
    app.add_middleware(
        CORSMiddleware,
        allow_origins=get_cors_origins(),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Accept",
            "Accept-Language",
            "X-Requested-With",
            "X-Booking-Token",
            "X-Questionnaire-Token",
            "X-Portal-Token",
            "X-Visitor-Token",
            "X-Waitlist-Token",
            "X-Payment-Token",
            "X-Gift-Token",
            # R19: the web app's random device id, to recognise a sign-in from a new device
            "X-Device-Id",
        ],
        expose_headers=["X-Total-Count", "X-Page", "X-Per-Page", "Retry-After"],
        max_age=3600,  
    )
else:
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"http://(localhost|127\.0\.0\.1):\d+",  
        allow_origins=get_cors_origins(),  
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Accept",
            "Accept-Language",
            "X-Requested-With",
            "X-Booking-Token",
            "X-Questionnaire-Token",
            "X-Portal-Token",
            "X-Visitor-Token",
            "X-Waitlist-Token",
            "X-Payment-Token",
            "X-Gift-Token",
            # R19: the web app's random device id, to recognise a sign-in from a new device
            "X-Device-Id",
        ],
        expose_headers=["X-Total-Count", "X-Page", "X-Per-Page", "Retry-After"],
        max_age=3600,  
    )
@app.get("/")
async def root():
    return {
        "name": "Xtrix API",
        "version": "1.0.0",
        "status": "running",
        "docs": "/docs",
        "health": "/metrics/health"
    }
# before /users/{user_id}
app.include_router(calendar_feed.router, prefix="/users/me/calendar-feed", tags=["calendar"])
app.include_router(google_calendar.router, prefix="/users/me/google-calendar", tags=["calendar"])
app.include_router(users.router, prefix="/users", tags=["users"])
app.include_router(board.router, prefix="/board", tags=["board"])
app.include_router(calendar_feed.public_router, prefix="/public/calendar", tags=["calendar"])
app.include_router(password_reset.router, prefix="/auth", tags=["auth"])
app.include_router(clients.guest_router, prefix="/clients", tags=["clients"])
# a role may close the clients or the visits altogether (I1); staff without a role see them as before
clients_open, visits_open = [Depends(require_section("clients"))], [Depends(require_section("visits"))]
app.include_router(clients.router, prefix="/clients", tags=["clients"], dependencies=clients_open)
app.include_router(client_fields.values_router, prefix="/clients", tags=["clients"], dependencies=clients_open)
app.include_router(client_notes.router, prefix="/clients", tags=["clients"], dependencies=clients_open)
app.include_router(tasks.router, prefix="/tasks", tags=["tasks"])
app.include_router(leave_requests.router, prefix="/leave-requests", tags=["leave-requests"])
app.include_router(visit_work.router, prefix="/visits", tags=["visits"], dependencies=visits_open)
app.include_router(visit_work.client_router, prefix="/clients", tags=["clients"], dependencies=clients_open)
app.include_router(client_overview.router, prefix="/clients", tags=["clients"], dependencies=clients_open)
app.include_router(services.router, prefix="/services", tags=["services"])
# before /visits/{visit_id}, which would take "series" for an id
app.include_router(visit_series.router, prefix="/visits/series", tags=["visits"],
                   dependencies=[Depends(require_feature("visit_series")), *visits_open])
app.include_router(visits.router, prefix="/visits", tags=["visits"], dependencies=visits_open)
app.include_router(metrics.router, prefix="/metrics", tags=["metrics"])
app.include_router(subscriptions.router, prefix="/subscriptions", tags=["subscriptions"])
app.include_router(schedules.router, prefix="/schedules", tags=["schedules"])
app.include_router(telegram.router, prefix="/telegram", tags=["telegram"])
app.include_router(platform.router, prefix="/platform", tags=["platform"])
app.include_router(payment_connect.router, prefix="/payments/connect", tags=["payments"])
app.include_router(channel_accounts.router, prefix="/channels", tags=["channels"])
app.include_router(salon_telegram.router, prefix="/public/telegram", tags=["channels"])
app.include_router(inbox.router, prefix="/inbox", tags=["inbox"])
app.include_router(bulkgate_reports.router, prefix="/public/bulkgate", tags=["channels"])
app.include_router(twilio_webhooks.router, prefix="/public/twilio", tags=["channels"])
app.include_router(instagram_webhooks.router, prefix="/public/instagram", tags=["channels"])
app.include_router(salon_plan.router, prefix="/analytics/plan", tags=["analytics"],
                   dependencies=[Depends(require_section("reports"))])
app.include_router(analytics.router, prefix="/analytics", tags=["analytics"],
                   dependencies=[Depends(require_section("reports"))])
app.include_router(audit.router, prefix="/audit", tags=["audit"])
app.include_router(archiving.router, prefix="/archiving", tags=["archiving"])
app.include_router(specialist_profiles.router, prefix="/specialist-profiles", tags=["specialist-profiles"])
app.include_router(client_relations.router, prefix="/client-relations", tags=["client-relations"])
app.include_router(employees.router, prefix="/employees", tags=["employees"])
app.include_router(businesses.router, prefix="/businesses", tags=["businesses"])
app.include_router(products.router, prefix="/products", tags=["products"],
                   dependencies=[Depends(require_section("stock", write_level="edit"))])
app.include_router(stock.router, prefix="/stock", tags=["products"],
                   dependencies=[Depends(require_section("stock", write_level="edit"))])
app.include_router(expenses.router, prefix="/expenses", tags=["expenses"])
app.include_router(promo_codes.router, prefix="/loyalty/promo-codes", tags=["loyalty"],
                   dependencies=[Depends(require_feature("loyalty"))])
app.include_router(referrals.router, prefix="/loyalty/referrals", tags=["loyalty"],
                   dependencies=[Depends(require_feature("loyalty")), *clients_open])
app.include_router(loyalty.router, prefix="/loyalty", tags=["loyalty"], dependencies=[Depends(require_feature("loyalty"))])
app.include_router(user_preferences.router, prefix="/user-preferences", tags=["user-preferences"])
app.include_router(assistant.router, prefix="/assistant", tags=["assistant"], dependencies=[Depends(require_feature("assistant"))])
app.include_router(assistant_conversations.router, prefix="/assistant", tags=["assistant"],
                   dependencies=[Depends(require_feature("assistant"))])
app.include_router(offers.router, prefix="/offers", tags=["offers"])
app.include_router(onboarding.router, prefix="/onboarding", tags=["onboarding"])
app.include_router(public_booking.router, prefix="/public/booking", tags=["public-booking"])
app.include_router(service_payments.router, prefix="/public/booking/payments", tags=["public-booking"])
app.include_router(public_booking_manage.router, prefix="/public/booking-management", tags=["public-booking"])
app.include_router(gifts.router, prefix="/public/gifts", tags=["gifts"])
app.include_router(
    gifts.offers_router,
    prefix="/businesses/me/gift-offers",
    tags=["gifts"],
)
app.include_router(
    gifts.certificates_router,
    prefix="/businesses/me/gift-certificates",
    tags=["gifts"],
)
app.include_router(
    service_payments.staff_router,
    prefix="/businesses/me/service-payments",
    tags=["businesses"],
)
app.include_router(public_booking.settings_router, prefix="/businesses/me/public-booking", tags=["businesses"])
app.include_router(business_features.router, prefix="/businesses/me/features", tags=["businesses"])
app.include_router(business_owners.router, prefix="/businesses/me/owners", tags=["businesses"])
app.include_router(salon_roles.router, prefix="/businesses/me/roles", tags=["businesses"])
app.include_router(money_accounts.router, prefix="/businesses/me/accounts", tags=["businesses"])
app.include_router(payroll_settings.router, prefix="/businesses/me/payroll-settings", tags=["businesses"])
app.include_router(payroll_rules.router, prefix="/payroll", tags=["payroll"])
app.include_router(payroll_rules.employee_router, prefix="/employees", tags=["payroll"])
app.include_router(
    notification_settings.router,
    prefix="/businesses/me/notification-settings",
    tags=["businesses"],
)
app.include_router(message_templates.router, prefix="/businesses/me/message-templates", tags=["businesses"])
app.include_router(client_fields.router, prefix="/businesses/me/client-fields", tags=["businesses"],
                   dependencies=[Depends(require_feature("client_fields"))])
app.include_router(resources.router, prefix="/businesses/me/resources", tags=["businesses"],
                   dependencies=[Depends(require_feature("resources"))])
app.include_router(client_tags.router, prefix="/businesses/me/client-tags", tags=["businesses"])
app.include_router(salon_api.router, prefix="/businesses/me", tags=["integrations"])
app.include_router(salon_api.integrations, prefix="/integrations/v1", tags=["integrations"])
app.include_router(client_segments.router, prefix="/businesses/me/client-segments", tags=["businesses"],
                   dependencies=[Depends(require_feature("client_segments"))])
app.include_router(client_duplicates.router, prefix="/businesses/me/client-duplicates", tags=["businesses"])
app.include_router(
    notification_deliveries.router,
    prefix="/businesses/me/notification-deliveries",
    tags=["businesses"],
)
# the guest side of questionnaires keeps working for links already sent; only staff screens are switched
questionnaires_on = [Depends(require_feature("questionnaires"))]
app.include_router(questionnaires.router, prefix="/businesses/me/questionnaires", tags=["questionnaires"],
                   dependencies=questionnaires_on)
app.include_router(questionnaires.visit_router, prefix="/visits", tags=["questionnaires"],
                   dependencies=questionnaires_on + visits_open)
app.include_router(questionnaire_answers.router, prefix="/public/questionnaires", tags=["public-questionnaires"])
app.include_router(public_legal.router, prefix="/public/legal", tags=["public-legal"])
app.include_router(support.router, prefix="/support", tags=["support"])
app.include_router(questionnaire_answers.staff_router, prefix="/visits", tags=["questionnaires"],
                   dependencies=questionnaires_on + visits_open)
app.include_router(questionnaire_attachments.router, prefix="/public/questionnaires", tags=["public-questionnaires"])
app.include_router(questionnaire_attachments.staff_router, prefix="/visits", tags=["questionnaires"],
                   dependencies=questionnaires_on + visits_open)
app.include_router(client_portal.router, prefix="/public/client-portal", tags=["client-portal"])
app.include_router(waitlist.router, prefix="/public/waitlist", tags=["waitlist"])
app.include_router(waitlist.staff_router, prefix="/waitlist", tags=["waitlist"], dependencies=[Depends(require_feature("waitlist"))])
app.include_router(campaigns.router, prefix="/public/campaigns", tags=["campaigns"])
app.include_router(reviews.router, prefix="/public/reviews", tags=["reviews"])
# answers to review links already sent still land; the switch closes the salon's list and new requests
app.include_router(reviews.staff_router, prefix="/businesses/me/reviews", tags=["reviews"],
                   dependencies=[Depends(require_feature("reviews"))])
# unsubscribe links and the client consent switches stay available whatever the salon chose
app.include_router(
    campaigns.staff_router,
    prefix="/businesses/me/campaigns",
    tags=["campaigns"],
    dependencies=[Depends(require_feature("campaigns"))],
)
app.include_router(
    campaigns.consent_router,
    prefix="/businesses/me/clients",
    tags=["campaigns"],
)
app.include_router(
    business_audit.router,
    prefix="/businesses/me/audit",
    tags=["audit"],
)
app.include_router(
    business_imports.router,
    prefix="/businesses/me/imports",
    tags=["imports"],
)
app.include_router(salon_exit.router, prefix="/businesses/me", tags=["businesses"])
app.include_router(auto_export.router, prefix="/businesses/me/auto-export", tags=["businesses"])
app.include_router(web_analytics.router, prefix="/businesses/me/web-analytics", tags=["businesses"])
app.include_router(channel_chain.router, prefix="/businesses/me", tags=["channels"])
app.include_router(message_routes.router, prefix="/businesses/me", tags=["channels"])
app.include_router(sms.router, prefix="/businesses/me/sms", tags=["channels"])
app.include_router(google_login.router, prefix="/auth/google", tags=["google-login"])
app.include_router(visitor_account.router, prefix="/visitor", tags=["visitor-account"])
app.include_router(visitor_history.router, prefix="/visitor", tags=["visitor-history"])
app.include_router(visitor_questionnaire.router, prefix="/visitor", tags=["visitor-history"])
app.include_router(visitor_push.router, prefix="/visitor", tags=["visitor-push"])
app.include_router(visitor_wallet.router, prefix="/visitor", tags=["visitor-wallet"])
app.include_router(visitor_review.router, prefix="/visitor", tags=["visitor-history"])
