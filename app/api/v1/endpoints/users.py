from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, Body, Query
from sqlalchemy.orm import Session
from app.api import deps
from app.api.core.i18n import _
from app.api.core.clock import utcnow
from app.api.core.logger import get_logger, mask_email, mask_phone
from app.api.core.security import (
    verify_refresh_token, create_access_token, create_refresh_token, get_password_hash, verify_password,
)
from app.api.core import legal_terms, login_devices, login_guard, notification_worker, password_reset_email
from app.api.core.pagination import MAX_PAGE, PaginationParams, PaginatedResponse
from fastapi.responses import JSONResponse
from app.api.core.login_guard import LoginThrottled
from app.api.middleware.rate_limit import (
    client_ip, limiter, LOGIN_LIMIT, PASSWORD_RESET_LIMIT, SIGNUP_LIMIT, SENSITIVE_LIMIT,
)
from app.api.crud import crud_password_reset, crud_user, crud_refresh_token
from app.db.models.refresh_token import RefreshToken
from app.db.models.user import User
from app.schemas.user import (
    UserCreate, UserLogin, UserOut, TwoFactorSetup, 
    TwoFactorVerify, TwoFactorEnable, LoginResponse,
    ModerationRequest, ModerationResponse, PasswordChange, PasswordSetupOut, UserMeOut,
)
from app.schemas.refresh_token import SessionOut, TokenRefresh, TokenResponse, RefreshTokenCreate
router = APIRouter()
logger = get_logger("users")
PUBLIC_SIGNUP_ROLES = ("specialist", "business_owner")
@router.post("/", response_model=UserOut)
@limiter.limit(SIGNUP_LIMIT)
def create_user(
    request: Request,
    user: UserCreate,
    db: Session = Depends(deps.get_db),
    locale: str = Depends(deps.get_locale),
):
    from app.api.core.config import settings
    if settings.pilot_mode_enabled:
        # An allowlisted address alone is not proof of ownership. Google verifies it first.
        raise HTTPException(status_code=403, detail={"code": "pilot_google_signup_required"})
    logger.info(f"Creating user: phone={mask_phone(user.phone)}, email={mask_email(user.email)}")
    # this endpoint is open to anyone, so only roles you can honestly pick for yourself.
    # admins are made by hand, employees and their business link come from the owner (/employees)
    if user.role not in PUBLIC_SIGNUP_ROLES or user.business_id:
        logger.warning(f"Signup rejected: role={user.role}, business_id={user.business_id}")
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    if not user.phone and not user.email:
        raise HTTPException(
            status_code=422,
            detail=_("phone_or_email_required", locale)
        )
    if user.phone:
        if crud_user.get_by_phone_or_email(db, phone=user.phone, email=None):
            logger.warning(f"User creation failed: phone {mask_phone(user.phone)} already exists")
            raise HTTPException(status_code=400, detail=_("phone_exists", locale))
    if user.email:
        if crud_user.get_by_phone_or_email(db, phone=None, email=user.email):
            logger.warning(f"User creation failed: email {mask_email(user.email)} already exists")
            raise HTTPException(status_code=400, detail=_("email_exists", locale))
    accepted = legal_terms.check(user.accepted_legal_versions, legal_terms.CRM)
    result = crud_user.create_user(db, user)
    if accepted:
        legal_terms.record(db, accepted, user_id=result.id)
        db.commit()
    logger.info(f"User created successfully: id={result.id}")
    return result.model_dump() if hasattr(result, 'model_dump') else result
@router.post(
    "/login",
    response_model=LoginResponse,
    summary="User login",
    description="Authenticate user and receive access and refresh tokens. If 2FA is enabled, requires_2fa will be true and user must provide TOTP token. Rate limited to 5 requests per minute.",
    response_description="Authentication tokens or 2FA requirement",
    responses={
        200: {
            "description": "Successful login or 2FA required",
        },
        401: {"description": "Invalid credentials"},
        423: {"description": "Account is locked by an admin"},
        429: {"description": "Too many attempts from this address (Retry-After)"},
    }
)
@limiter.limit(LOGIN_LIMIT)
def login(
    request: Request,
    credentials: UserLogin,
    background_tasks: BackgroundTasks,
    db: Session = Depends(deps.get_db),
    locale: str = Depends(deps.get_locale),
):
    logger.info(f"Login attempt: email={mask_email(credentials.email)}, phone={mask_phone(credentials.phone)}, has_2fa_token={credentials.totp_token is not None}")
    try:
        queued: list[str] = []
        result = crud_user.authenticate(db, credentials, credentials.totp_token, ip=client_ip(request), queued=queued)
        access_token_or_none, requires_2fa_flag = result
        if access_token_or_none is None:
            if requires_2fa_flag:  
                logger.info(f"Login requires 2FA: email={mask_email(credentials.email)}, phone={mask_phone(credentials.phone)}")
                if queued:
                    background_tasks.add_task(notification_worker.deliver_detached, queued)
                second = "telegram" if requires_2fa_flag == "telegram" else "totp"
                return LoginResponse(requires_2fa=True, second_factor=second)
            else:
                logger.warning(f"Failed login attempt: email={mask_email(credentials.email)}, phone={mask_phone(credentials.phone)}, ip={request.client.host if request.client else 'unknown'}")
                raise HTTPException(status_code=401, detail=_("invalid_credentials", locale))
        access_token, refresh_token = access_token_or_none
        session = db.query(RefreshToken).filter(RefreshToken.token == refresh_token).one()
        device = login_devices.from_request(request, client_ip(request))
        mail = login_devices.after_sign_in(db, session.user, session, device, locale)
        db.commit()
        if mail:
            background_tasks.add_task(notification_worker.deliver_detached, [mail])
        logger.info(f"Successful login: email={mask_email(credentials.email)}, phone={mask_phone(credentials.phone)}")
        return LoginResponse(
            requires_2fa=False,
            access_token=access_token,
            refresh_token=refresh_token,
            token_type="bearer"
        )
    except LoginThrottled as e:
        logger.warning(f"Login throttled: email={mask_email(credentials.email)}, phone={mask_phone(credentials.phone)}")
        return JSONResponse(
            status_code=429,
            content={"error": {"message": _("account_locked", locale), "status_code": 429, "type": "LoginThrottled"}},
            headers={"Retry-After": str(e.retry_after)},
        )
    except ValueError as e:
        logger.warning(f"Login blocked: {str(e)}")
        raise HTTPException(status_code=423, detail=str(e))
@router.get("/me", response_model=UserMeOut)
def get_current_user_info(
    current_user: User = Depends(deps.get_current_user),
    db: Session = Depends(deps.get_db),
    locale: str = Depends(deps.get_locale),
):
    from app.api.core.permissions import get_staff_record, get_user_business_id
    # the job is the source of truth here: staff hired before the owner made the salon
    # have no business_id on their own row
    staff = get_staff_record(db, current_user)
    me = UserMeOut.model_validate(current_user)
    me.business_id = get_user_business_id(current_user, db)
    me.employer_id = staff.business_owner_id if staff else None
    # Google signups are stored with an empty hash, they have nothing to type into the login form
    me.has_password = bool(current_user.hashed_password)
    return me
@router.post("/me/password/setup", status_code=202, response_model=PasswordSetupOut)
@limiter.limit(PASSWORD_RESET_LIMIT)
def request_password_setup(
    request: Request,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    # The link goes to the account's own email, so a stolen access token alone can't pick a password.
    # From there it is the normal reset link: single use, 30 minutes, ends every session when used.
    user = crud_user.get_active_user(db, current_user.id, for_update=True)
    if user is None:
        raise HTTPException(status_code=401, detail=_("user_not_found", locale))
    if user.hashed_password:
        raise HTTPException(status_code=409, detail=_("password_already_set", locale))
    if not user.email:
        raise HTTPException(status_code=400, detail=_("password_email_missing", locale))
    password_reset_email.queue_password_reset(db, user, locale, setup=True)
    db.commit()
    logger.info(f"Password setup link queued for user_id={user.id}")
    return PasswordSetupOut(message=_("password_setup_sent", locale))
@router.post("/me/password", response_model=TokenResponse)
@limiter.limit(SENSITIVE_LIMIT)
def change_password(
    request: Request,
    data: PasswordChange,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    user = crud_user.get_active_user(db, current_user.id, for_update=True)
    if user is None:
        raise HTTPException(status_code=401, detail=_("user_not_found", locale))
    if not user.hashed_password:
        raise HTTPException(status_code=409, detail=_("password_not_set", locale))
    ip = client_ip(request)
    try:
        # same per-account throttle as the login form, otherwise this is a free password oracle
        login_guard.check(user.id, ip)
    except LoginThrottled as e:
        return JSONResponse(
            status_code=429,
            content={"error": {"message": _("account_locked", locale), "status_code": 429, "type": "LoginThrottled"}},
            headers={"Retry-After": str(e.retry_after)},
        )
    if not verify_password(data.current_password, user.hashed_password):
        login_guard.failed(user.id, ip)
        raise HTTPException(status_code=400, detail=_("current_password_invalid", locale))
    login_guard.succeeded(user.id, ip)
    user.hashed_password = get_password_hash(data.new_password)
    # Like a reset: every other device is signed out and unused reset links die.
    # This device gets a fresh pair so the person doesn't have to log in again right away.
    user.tokens_valid_after = utcnow()
    crud_refresh_token.revoke_all_user_tokens(db, user.id, commit=False)
    crud_password_reset.mark_user_tokens_used(db, user.id, commit=False)
    access = create_access_token({"sub": str(user.id), "role": user.role})
    refresh, expires_at = create_refresh_token({"sub": str(user.id), "role": user.role})
    device = login_devices.from_request(request)
    crud_refresh_token.create_refresh_token(
        db, RefreshTokenCreate(token=refresh, user_id=user.id, expires_at=expires_at, device=device.label,
                               device_hash=login_devices.fingerprint(user.id, device)), commit=False,
    )
    db.commit()
    logger.info(f"Password changed for user_id={user.id}")
    return TokenResponse(access_token=access, refresh_token=refresh, token_type="bearer")
@router.post("/refresh", response_model=TokenResponse)
@limiter.limit(SENSITIVE_LIMIT)
def refresh_token(
    request: Request,
    token_data: TokenRefresh = Body(...),
    db: Session = Depends(deps.get_db),
    locale: str = Depends(deps.get_locale),
):
    logger.info("Token refresh attempt")
    payload = verify_refresh_token(token_data.refresh_token)
    if not payload:
        logger.warning("Invalid refresh token provided")
        raise HTTPException(status_code=401, detail=_("invalid_refresh_token", locale))
    user_id = int(payload.get("sub"))
    # Refresh and logout-all take the same lock, then check the token again under it.
    user = crud_user.get_active_user(db, user_id, for_update=True)
    if not user:
        logger.warning(f"User not found for refresh token: user_id={user_id}")
        raise HTTPException(status_code=401, detail=_("user_not_found", locale))
    db_token = crud_refresh_token.get_refresh_token(db, token_data.refresh_token)
    if not db_token or db_token.user_id != user.id:
        logger.warning("Refresh token not found in database or revoked")
        raise HTTPException(status_code=401, detail=_("invalid_refresh_token", locale))
    new_access_token = create_access_token({"sub": str(user.id), "role": user.role})
    new_refresh_token_str, expires_at = create_refresh_token({"sub": str(user.id), "role": user.role})
    db_token.is_revoked = True
    db_token.revoked_at = utcnow()
    new_token_data = RefreshTokenCreate(
        token=new_refresh_token_str,
        user_id=user.id,
        expires_at=expires_at,
        # still the same session: keep where and when it started
        device=db_token.device,
        device_hash=db_token.device_hash,
        signed_in_at=db_token.signed_in_at or db_token.created_at,
    )
    crud_refresh_token.create_refresh_token(db, new_token_data, commit=False)
    db.commit()
    logger.info(f"Token refreshed successfully for user_id={user_id}")
    return TokenResponse(
        access_token=new_access_token,
        refresh_token=new_refresh_token_str,
        token_type="bearer"
    )
@router.post("/logout")
def logout(
    token_data: TokenRefresh = Body(...),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    logger.info(f"Logout attempt for user_id={current_user.id}")
    payload = verify_refresh_token(token_data.refresh_token)
    if not payload:
        logger.warning("Invalid refresh token provided for logout")
        raise HTTPException(status_code=401, detail=_("invalid_refresh_token", locale))
    token_user_id = int(payload.get("sub"))
    if token_user_id != current_user.id:
        logger.warning(f"Refresh token user_id mismatch: token_user={token_user_id}, current_user={current_user.id}")
        raise HTTPException(status_code=403, detail=_("forbidden", locale))
    revoked = crud_refresh_token.revoke_refresh_token(db, token_data.refresh_token)
    if not revoked:
        logger.warning(f"Refresh token not found for revocation: user_id={current_user.id}")
        raise HTTPException(status_code=404, detail=_("refresh_token_not_found", locale))
    logger.info(f"User logged out successfully: user_id={current_user.id}")
    return {"message": _("logout_success", locale)}
@router.post("/logout-all")
def logout_all(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    logger.info(f"Logout all devices for user_id={current_user.id}")
    current_user = crud_user.get_active_user(db, current_user.id, for_update=True)
    if current_user is None:
        raise HTTPException(status_code=401, detail=_("user_not_found", locale))
    count = crud_refresh_token.revoke_all_user_tokens(db, current_user.id, commit=False)
    # refresh tokens are gone, now the access tokens already out there too
    current_user.tokens_valid_after = utcnow()
    db.commit()
    logger.info(f"Revoked {count} refresh tokens for user_id={current_user.id}")
    return {"message": _("logout_all_success", locale), "revoked_count": count}
@router.get("/me/sessions", response_model=list[SessionOut])
def list_sessions(
    request: Request,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
):
    """Signed-in devices of this account, newest activity first (R19)."""
    rows = db.query(RefreshToken).filter(
        RefreshToken.user_id == current_user.id,
        RefreshToken.is_revoked.is_(False),
        RefreshToken.expires_at > utcnow(),
    ).order_by(RefreshToken.created_at.desc()).all()
    here = login_devices.fingerprint(current_user.id, login_devices.from_request(request))
    return [
        SessionOut(id=row.id, device=row.device, signed_in_at=row.signed_in_at or row.created_at,
                   last_active_at=row.created_at, current=row.device_hash == here)
        for row in rows
    ]


@router.delete("/me/sessions/{session_id}", status_code=204)
def end_session(
    session_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    """End one session: its refresh token stops working. The access token it already holds
    lives out its short life; "log out everywhere" is the switch that cuts those too."""
    row = db.query(RefreshToken).filter(
        RefreshToken.id == session_id,
        RefreshToken.user_id == current_user.id,
        RefreshToken.is_revoked.is_(False),
    ).with_for_update().first()
    if row is None:
        raise HTTPException(status_code=404, detail=_("session_not_found", locale))
    row.is_revoked = True
    row.revoked_at = utcnow()
    db.commit()
    logger.info(f"Session {session_id} ended by user_id={current_user.id}")
    return Response(status_code=204)


@router.post("/{user_id}/unlock")
def unlock_user_account(
    user_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin")),
    locale: str = Depends(deps.get_locale),
):
    logger.info(f"Unlock account request: user_id={user_id}, admin_id={current_user.id}")
    success = crud_user.unlock_account(db, user_id)
    if not success:
        raise HTTPException(status_code=404, detail=_("user_not_found", locale))
    logger.info(f"Account unlocked successfully: user_id={user_id}")
    return {"message": _("account_unlocked", locale)}
@router.get("/pending", response_model=PaginatedResponse[UserOut], summary="List users pending moderation")
def list_pending_users(
    page: int = Query(1, ge=1, le=MAX_PAGE),
    per_page: int = Query(20, ge=1, le=100),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin")),
    locale: str = Depends(deps.get_locale),
):
    pagination = PaginationParams(page=page, per_page=per_page)
    users, total = crud_user.list_users_pending_moderation(db, pagination)
    localized_items = [
        u.model_dump() if hasattr(u, 'model_dump') else u
        for u in users
    ]
    return PaginatedResponse.create(
        items=localized_items,
        total=total,
        page=page,
        per_page=per_page,
    )
@router.post("/{user_id}/moderate", response_model=ModerationResponse, summary="Moderate user account")
def moderate_user(
    user_id: int,
    moderation: ModerationRequest,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin")),
    locale: str = Depends(deps.get_locale),
):
    logger.info(f"Moderation request: user_id={user_id}, status={moderation.status}, admin_id={current_user.id}")
    user = crud_user.moderate_user(
        db=db,
        user_id=user_id,
        status=moderation.status,
        notes=moderation.notes,
        moderated_by_id=current_user.id,
    )
    if not user:
        raise HTTPException(status_code=404, detail=_("user_not_found", locale))
    logger.info(f"User moderated successfully: user_id={user_id}, status={moderation.status}")
    return ModerationResponse(
        id=user.id,
        moderation_status=user.moderation_status,
        moderation_notes=user.moderation_notes,
        moderated_at=user.moderated_at,
        moderated_by_id=user.moderated_by_id,
    )
@router.get("/", response_model=PaginatedResponse[UserOut])
def users_list(
    role: str | None = None,
    page: int = Query(1, ge=1, le=MAX_PAGE),
    per_page: int = Query(20, ge=1, le=100),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner")),
    locale: str = Depends(deps.get_locale),
):
    pagination = PaginationParams(page=page, per_page=per_page)
    users, total = crud_user.list_users(db, role, pagination, viewer=current_user)
    localized_items = [
        u.model_dump() if hasattr(u, 'model_dump') else u
        for u in users
    ]
    return PaginatedResponse.create(
        items=localized_items,
        total=total,
        page=page,
        per_page=per_page,
    )
def _locked_totp_user(db: Session, user_id: int) -> User:
    # Enrollment and activation must read the same current secret under a row lock.
    return db.query(User).filter(User.id == user_id).with_for_update().populate_existing().one()


@router.post("/2fa/setup", response_model=TwoFactorSetup)
@limiter.limit(SENSITIVE_LIMIT)
def setup_2fa(
    request: Request,
    current_user: User = Depends(deps.get_current_user),
    db: Session = Depends(deps.get_db),
    locale: str = Depends(deps.get_locale),
):
    from app.api.core.totp import generate_totp_secret, generate_totp_qr_code
    current_user = _locked_totp_user(db, current_user.id)
    if current_user.is_2fa_enabled:
        raise HTTPException(status_code=409, detail=_("not_allowed", locale))
    logger.info(f"2FA setup requested for user_id={current_user.id}")
    secret = generate_totp_secret()
    current_user.totp_secret = secret
    current_user.is_2fa_enabled = False
    db.commit()
    email_or_phone = current_user.email or current_user.phone or f"user_{current_user.id}"
    qr_code = generate_totp_qr_code(email_or_phone, secret)
    logger.info(f"2FA secret generated for user_id={current_user.id}")
    return TwoFactorSetup(secret=secret, qr_code=qr_code)
@router.post("/2fa/enable", response_model=dict)
@limiter.limit(SENSITIVE_LIMIT)
def enable_2fa(
    request: Request,
    data: TwoFactorEnable,
    current_user: User = Depends(deps.get_current_user),
    db: Session = Depends(deps.get_db),
    locale: str = Depends(deps.get_locale),
):
    from app.api.core.totp import verify_totp_token
    current_user = _locked_totp_user(db, current_user.id)
    logger.info(f"2FA enable attempt for user_id={current_user.id}")
    if not current_user.totp_secret:
        raise HTTPException(status_code=400, detail=_("2fa_not_setup", locale))
    if not verify_totp_token(current_user.totp_secret, data.token):
        logger.warning(f"Invalid 2FA token for user_id={current_user.id}")
        raise HTTPException(status_code=400, detail=_("invalid_2fa_token", locale))
    current_user.is_2fa_enabled = True
    db.commit()
    logger.info(f"2FA enabled for user_id={current_user.id}")
    return {"message": _("2fa_enabled", locale), "is_2fa_enabled": True}
@router.post("/2fa/disable", response_model=dict)
@limiter.limit(SENSITIVE_LIMIT)
def disable_2fa(
    request: Request,
    data: TwoFactorVerify,
    current_user: User = Depends(deps.get_current_user),
    db: Session = Depends(deps.get_db),
    locale: str = Depends(deps.get_locale),
):
    from app.api.core.totp import verify_totp_token
    current_user = _locked_totp_user(db, current_user.id)
    logger.info(f"2FA disable attempt for user_id={current_user.id}")
    if not current_user.is_2fa_enabled or not current_user.totp_secret:
        raise HTTPException(status_code=400, detail=_("2fa_not_enabled", locale))
    if not verify_totp_token(current_user.totp_secret, data.token):
        logger.warning(f"Invalid 2FA token for disabling 2FA for user_id={current_user.id}")
        raise HTTPException(status_code=400, detail=_("invalid_2fa_token", locale))
    current_user.is_2fa_enabled = False
    current_user.totp_secret = None
    db.commit()
    logger.info(f"2FA disabled for user_id={current_user.id}")
    return {"message": _("2fa_disabled", locale), "is_2fa_enabled": False}
@router.get("/2fa/status", response_model=dict)
def get_2fa_status(
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    return {
        "is_2fa_enabled": current_user.is_2fa_enabled or False,
    }
