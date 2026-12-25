import traceback
from typing import Dict, Any, Optional
from fastapi import Request, status
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from sqlalchemy.exc import IntegrityError, SQLAlchemyError, TimeoutError as PoolTimeoutError
from app.api.core.config import settings
from app.api.core.logger import logger
SECRET_HEADERS = {"authorization", "cookie", "x-apple-token", "x-google-token", "x-erl-token", "stripe-signature"}
SECRET_KEY_PARTS = ("password", "token", "secret", "totp", "credential", "nonce")
def _redact(value: Any) -> Any:
    # error responses echo the request in detailed mode - never send credentials back
    if isinstance(value, dict):
        return {
            k: "***" if any(part in str(k).lower() for part in SECRET_KEY_PARTS) else _redact(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_redact(v) for v in value]
    return value
# XT-1150: endpoints that raise a fixed English sentence; the handler shows it in the caller's language.
FIXED_DETAIL_KEYS = {
    "Not found": "not_found", "Not Found": "not_found", "Not allowed": "not_allowed_short",
    "Block not found": "block_not_found", "Specialist not found": "specialist_not_found",
    "Schedule exception already exists for this date": "schedule_exception_exists",
    "Schedule times cannot be null": "schedule_times_required",
    "Custom working hours need both start and end": "custom_hours_need_both",
    "Start and end are required": "start_end_required",
    "date_to cannot be earlier than date_from": "date_range_reversed",
    "Too many login attempts": "too_many_login_attempts",
    "Offer not found": "offer_not_found", "Offer plan is not available": "offer_plan_unavailable",
    "Choose a paid plan for checkout": "checkout_paid_plan_required",
    "Failed to create checkout session": "checkout_failed",
    "Checkout payment is still being processed": "checkout_processing",
    "Manage the existing Stripe subscription before starting another": "subscription_manage_existing",
    "Only a scheduled cancellation can be undone; use checkout for a new plan": "subscription_undo_only_scheduled",
    "Stripe subscription is no longer awaiting cancellation": "subscription_not_awaiting_cancel",
    "Only a card subscription changes its plan here": "plan_change_card_only",
    "Only an active plan subscription can change its plan; undo a cancellation first": "plan_change_active_only",
    "Choose another paid plan in the same currency": "plan_change_same_currency",
    "The Stripe subscription is not in a state to change its plan": "plan_change_not_ready",
    "Stripe is temporarily unavailable": "payments_unavailable", "Stripe not configured": "payments_not_configured",
    "User email is required for payment": "payment_email_required",
    "Invalid period format (expected YYYY-MM)": "period_format_invalid",
    "Period year out of range": "period_year_out_of_range",
}
# answers only webhooks, Stripe reconciliation and API misuse see; they stay English on purpose
INTERNAL_DETAILS = {
    "Forbidden", "Unavailable", "Invalid stripe signature", "Stripe webhook secret not configured",
    "Stripe invoice has no id", "Stripe pagination is incomplete", "Stripe subscription has no billing period",
    "Stripe subscription has no status", "Stripe subscription id is missing",
    "Stripe subscription ownership needs reconciliation", "Multiple Stripe customers need reconciliation",
    "An older checkout attempt needs reconciliation", "An open checkout has conflicting ownership",
    "An unknown subscription offer needs reconciliation", "Invalid subscription metadata",
    "Invalid subscription offer", "Invalid subscription owner or paid plan",
    "Must provide either plan_id or offer_code", "Offer price must be greater than zero",
    "Offer is not mapped to a subscription plan", "Failed to load created employee",
}
_english_keys: Optional[Dict[str, str]] = None


def _in_caller_language(message: str, request: Request) -> str:
    """A bare i18n key, a fixed English sentence or a text from _(key) without a locale -> the caller's language."""
    from app.api.core.i18n import _, messages, normalize_locale
    global _english_keys
    locale = normalize_locale(request.headers.get("accept-language"))
    if message in messages:
        return _(message, locale)
    if locale == "en":
        return message
    if _english_keys is None:
        _english_keys = {texts["en"]: key for key, texts in messages.items() if texts.get("en")}
    key = FIXED_DETAIL_KEYS.get(message) or _english_keys.get(message)
    return _(key, locale) if key else message


def create_error_response(
    status_code: int,
    message: str,
    detail: Optional[Dict[str, Any]] = None,
    error_type: Optional[str] = None,
    traceback_str: Optional[str] = None,
    request: Optional[Request] = None,
    headers: Optional[Dict[str, str]] = None,
) -> JSONResponse:
    response_data: Dict[str, Any] = {
        "error": {
            "message": message,
            "status_code": status_code,
        }
    }
    if detail:
        response_data["error"]["detail"] = detail
    if error_type:
        response_data["error"]["type"] = error_type
    detailed_mode = settings.environment == "development" or getattr(settings, 'detailed_errors', True)
    if detailed_mode and request:
        try:
            request_info: Dict[str, Any] = {
                "method": request.method,
                "url": str(request.url.replace(query="")),
                "path": request.url.path,
                "query_params": _redact(dict(request.query_params)),
                "headers": {
                    k: "***" if (k.lower() in SECRET_HEADERS
                                 or any(part in k.lower() for part in SECRET_KEY_PARTS)) else v
                    for k, v in request.headers.items()
                },
                "client": {
                    "host": request.client.host if request.client else None,
                    "port": request.client.port if request.client else None,
                },
            }
            try:
                if hasattr(request, '_body'):
                    body = request._body
                    if body:
                        import json
                        try:
                            request_info["body"] = _redact(json.loads(body.decode()))
                        except:
                            # not JSON, can't tell what's secret in there - leave it out
                            request_info["body"] = "<non-JSON body omitted>"
            except:
                pass
            response_data["error"]["request"] = request_info
        except Exception as e:
            response_data["error"]["request_error"] = str(e)
    detailed_mode = settings.environment == "development" or getattr(settings, 'detailed_errors', True)
    if detailed_mode and traceback_str:
        response_data["error"]["traceback"] = traceback_str.split("\n")
    if request is not None and getattr(request.state, "no_store_response", False):
        headers = {key: value for key, value in (headers or {}).items() if key.lower() != "cache-control"}
        headers["Cache-Control"] = "no-store"
    return JSONResponse(
        status_code=status_code,
        content=response_data,
        headers=headers,
    )
def _json_params(ctx: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    # pydantic puts the raw exception object in there for plain ValueErrors - keep only plain values
    plain = (str, int, float, bool)
    out: Dict[str, Any] = {}
    for key, value in (ctx or {}).items():
        if isinstance(value, plain) or (isinstance(value, (list, tuple)) and all(isinstance(v, plain) for v in value)):
            out[key] = list(value) if isinstance(value, tuple) else value
    return out
async def validation_exception_handler(
    request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    errors = []
    for error in exc.errors():
        field_path = " -> ".join(str(loc) for loc in error.get("loc", []))
        error_detail = {
            "field": field_path,
            "message": error.get("msg"),
            "type": error.get("type"),
            # code + params is what the web app translates, the message is only an english fallback
            "code": error.get("type"),
            "params": _json_params(error.get("ctx")),
            # Raw input can contain credentials, bytes, or an entire rejected body.
        }
        if error.get("type") == "value_error.missing":
            error_detail["hint"] = f"Field '{field_path}' is required"
        elif error.get("type") == "type_error":
            error_detail["hint"] = f"Field '{field_path}' has wrong type. Expected: {error.get('ctx', {}).get('expected_type', 'unknown')}"
        elif error.get("type") == "value_error":
            error_detail["hint"] = f"Field '{field_path}' has invalid value"
        errors.append(error_detail)
    logger.warning(
        f"Validation error: {request.method} {request.url.path} - "
        f"Errors: {len(errors)} - "
        f"Client: {request.client.host if request.client else 'unknown'}"
    )
    return create_error_response(
        status_code=422,
        message=f"Validation error: {len(errors)} field(s) failed validation",
        detail={
            "validation_errors": errors,
            "total_errors": len(errors),
            "hint": "Check the 'validation_errors' array for details about each field",
        },
        error_type="ValidationError",
        # Pydantic's exception text includes raw field values, even passwords.
        traceback_str=None,
        request=request,
    )
def _constraint_name(exc: IntegrityError) -> Optional[str]:
    diag = getattr(getattr(exc, "orig", None), "diag", None)
    return getattr(diag, "constraint_name", None)
async def database_exception_handler(
    request: Request,
    exc: SQLAlchemyError,
) -> JSONResponse:
    if isinstance(exc, PoolTimeoutError):
        # every connection stayed busy for the whole pool_timeout - a load spike, not a bug in
        # this request, so say so and let the client come back instead of showing a crash
        from app.api.core.i18n import _, normalize_locale
        locale = normalize_locale(request.headers.get("accept-language"))
        logger.warning(f"Database pool exhausted: {request.method} {request.url.path}")
        return create_error_response(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, message=_("server_busy", locale),
                                     error_type="HTTPException", request=request, headers={"Retry-After": "5"})
    if getattr(getattr(exc, "orig", None), "pgcode", None) in {"40P01", "40001"}:
        from app.api.core.i18n import _, normalize_locale
        locale = normalize_locale(request.headers.get("accept-language"))
        return create_error_response(status_code=409, message=_("concurrent_update", locale),
                                     error_type="HTTPException", request=request)
    if isinstance(exc, IntegrityError) and _constraint_name(exc) in {"ex_visits_specialist_slot", "ex_visit_items_specialist_slot"}:
        # the database caught a double booking the free-slot check let through (two requests at once,
        # a cancelled or deleted visit coming back) - same answer as the check itself gives
        from app.api.core.i18n import _, normalize_locale
        locale = normalize_locale(request.headers.get("accept-language"))
        return create_error_response(
            status_code=status.HTTP_409_CONFLICT,
            message=_("time_slot_taken", locale),
            error_type="HTTPException",
            request=request,
        )
    if isinstance(exc, IntegrityError) and getattr(getattr(exc, "orig", None), "pgcode", None) == "23502":
        # null sent into a NOT NULL column (PUT {"name": null}) - that's bad input, not a conflict
        column = getattr(getattr(exc.orig, "diag", None), "column_name", None) or "unknown"
        return create_error_response(
            status_code=422,
            message="Validation error: 1 field(s) failed validation",
            detail={
                "validation_errors": [{
                    "field": f"body -> {column}",
                    "message": "This field can't be empty",
                    "type": "null_not_allowed",
                    "code": "null_not_allowed",
                    "params": {},
                }],
                "total_errors": 1,
            },
            error_type="ValidationError",
            request=request,
        )
    if isinstance(exc, IntegrityError):
        # duplicate barcode, email etc. - the client's fault, but keep constraint names and SQL to ourselves
        logger.warning(f"Integrity error: {request.method} {request.url.path} - {exc.orig}")
        return create_error_response(
            status_code=status.HTTP_409_CONFLICT,
            message="This conflicts with existing data (duplicate value?)",
            error_type="IntegrityError",
            request=request,
        )
    error_msg = str(exc)
    error_class = exc.__class__.__name__
    logger.error(
        f"Database error: {request.method} {request.url.path} - "
        f"Error: {error_msg} - "
        f"Type: {error_class}",
        exc_info=True,
    )
    traceback_str = None
    detailed_mode = settings.environment == "development" or getattr(settings, 'detailed_errors', True)
    if detailed_mode:
        traceback_str = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    detailed_mode = settings.environment == "development" or getattr(settings, 'detailed_errors', True)
    if not detailed_mode:
        message = "Database error occurred. Please contact support if this persists."
        detail = {
            "error_id": f"DB-{hash(error_msg) % 10000}",  
        }
    else:
        message = f"Database error: {error_msg}"
        detail = {
            "error_class": error_class,
            "sqlalchemy_error": error_msg,
            "hint": _get_database_error_hint(error_class, error_msg),
        }
    return create_error_response(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        message=message,
        detail=detail,
        error_type="DatabaseError",
        traceback_str=traceback_str,
        request=request,
    )
def _get_database_error_hint(error_class: str, error_msg: str) -> str:
    error_lower = error_msg.lower()
    if "connection" in error_lower or "timeout" in error_lower:
        return "Database connection issue. Check if database is running and accessible."
    elif "duplicate" in error_lower or "unique" in error_lower:
        return "Duplicate entry detected. The record already exists with these values."
    elif "foreign key" in error_lower or "constraint" in error_lower:
        return "Foreign key constraint violation. Referenced record does not exist."
    elif "not null" in error_lower:
        return "Required field is missing. Check that all required fields are provided."
    elif "syntax" in error_lower or "sql" in error_lower:
        return "SQL syntax error. This may indicate a bug in the query generation."
    else:
        return "Check database logs for more details."
async def general_exception_handler(
    request: Request,
    exc: Exception,
) -> JSONResponse:
    error_msg = str(exc)
    error_type = exc.__class__.__name__
    logger.error(
        f"Unhandled exception: {request.method} {request.url.path} - "
        f"Type: {error_type} - "
        f"Error: {error_msg} - "
        f"Client: {request.client.host if request.client else 'unknown'}",
        exc_info=True,
    )
    traceback_str = None
    detailed_mode = settings.environment == "development" or getattr(settings, 'detailed_errors', True)
    if detailed_mode:
        traceback_str = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    detailed_mode = settings.environment == "development" or getattr(settings, 'detailed_errors', True)
    if not detailed_mode:
        message = "An internal error occurred. Please contact support if this persists."
        detail = {
            "error_id": f"ERR-{hash(error_msg) % 10000}",  
        }
    else:
        message = f"{error_type}: {error_msg}"
        detail = {
            "error_class": error_type,
            "error_message": error_msg,
            "module": getattr(exc, "__module__", "unknown"),
            "hint": _get_general_error_hint(error_type, error_msg),
        }
    return create_error_response(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        message=message,
        detail=detail,
        error_type=error_type,
        traceback_str=traceback_str,
        request=request,
    )
def _get_general_error_hint(error_type: str, error_msg: str) -> str:
    error_lower = error_msg.lower()
    if "import" in error_lower or "module" in error_lower:
        return "Import error. Check that all required modules are installed."
    elif "attribute" in error_lower:
        return "Attribute error. Object may not have the expected attribute or method."
    elif "key" in error_lower:
        return "Key error. Dictionary key may be missing."
    elif "index" in error_lower:
        return "Index error. List or array index may be out of range."
    elif "permission" in error_lower or "access" in error_lower:
        return "Permission error. Check file or resource permissions."
    else:
        return "Check the traceback for more details about the error location."
async def http_exception_handler(
    request: Request,
    exc: Exception,
) -> JSONResponse:
    status_code = getattr(exc, "status_code", status.HTTP_500_INTERNAL_SERVER_ERROR)
    detail = getattr(exc, "detail", str(exc))
    logger.warning(
        f"HTTP exception: {request.method} {request.url.path} - "
        f"Status: {status_code} - "
        f"Detail: {detail} - "
        f"Client: {request.client.host if request.client else 'unknown'}"
    )
    hint = None
    if status_code == 404:
        hint = "The requested resource was not found. Check the URL and resource ID."
    elif status_code == 403:
        hint = "Access forbidden. You may not have permission to access this resource."
    elif status_code == 401:
        hint = "Authentication required. Please provide valid credentials."
    elif status_code == 400:
        hint = "Bad request. Check that all required parameters are provided correctly."
    elif status_code == 429:
        hint = "Rate limit exceeded. Please wait before making more requests."
    message = _in_caller_language(detail, request) if isinstance(detail, str) else "HTTP error occurred"
    response_detail = detail if not isinstance(detail, str) else None
    if isinstance(detail, dict) and isinstance(detail.get("message"), str):
        # structured errors carry their own text plus machine-readable fields next to it
        response_detail = {k: v for k, v in detail.items() if k != "message"}
        message = detail["message"]
    detailed_mode = settings.environment == "development" or getattr(settings, 'detailed_errors', True)
    if detailed_mode and hint:
        if response_detail is None:
            response_detail = {}
        if isinstance(response_detail, dict):
            response_detail["hint"] = hint
    return create_error_response(
        status_code=status_code,
        message=message,
        detail=response_detail,
        error_type=exc.__class__.__name__,
        request=request,
        headers=getattr(exc, "headers", None),  # Allow on 405, WWW-Authenticate on 401
    )
