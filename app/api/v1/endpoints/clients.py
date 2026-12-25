from datetime import date
from typing import Literal, Optional
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from pydantic import BaseModel, Field
from app.api.core.section_access import contacts_hidden, hides_contacts, require_section
from sqlalchemy.orm import Session
from app.api import deps
from app.api.core import audit_service
from app.api.core.i18n import _
from app.api.core.logger import get_logger
from app.api.core.pagination import MAX_PAGE, PaginationParams, PaginatedResponse
from app.api.core.qr_code import generate_qr_code_base64, parse_qr_code_data, verify_qr_code_hash
from app.api.crud import crud_client, crud_visit
from app.db.models.user import User
from app.schemas.client_segment import ClientAttendanceFilter, ClientSegmentKey
from app.schemas.client import ClientCreate, ClientListItemOut, ClientOut, ClientUpdate, ClientSearchOut, BasicMedicalInfo, ClientContactOut
from app.schemas.qr_code import QRCodeGenerateResponse, QRCodeAccessRequest, ClientHistoryResponse
from app.api.middleware.rate_limit import limiter, EXPORT_LIMIT, SENSITIVE_LIMIT
from app.schemas.datetimes import utc_iso
from app.api.private_routes import NoStoreRoute
from app.api.core import visitor_client_invite_issue, visitor_invite_authorization
from app.schemas.visitor_invitations import ClientInviteIssueIn, ClientInviteIssueOut
router = APIRouter()
# the client's own QR page: a code and a password, no staff sign-in
guest_router = APIRouter()
logger = get_logger("clients")
@router.post(
    "/",
    response_model=ClientOut,
    summary="Create a new client",
    description="Create a new client record. Requires admin or specialist role.",
    responses={
        201: {
            "description": "Client created successfully",
            "content": {
                "application/json": {
                    "example": {
                        "id": 1,
                        "owner_id": None,
                        "full_name": "Jane Smith",
                        "birth_date": "1990-01-15",
                        "gender": "female",
                        "contact_phone": "+1234567890",
                        "contact_email": "jane@example.com",
                        "location_lat": None,
                        "location_lon": None,
                        "created_at": "2024-01-15T10:00:00"
                    }
                }
            }
        },
        403: {"description": "Insufficient permissions"},
        409: {"description": "A client with this phone, email or name + birth date already exists; "
                             "error.detail.existing_client_id points at it"},
        422: {"description": "Validation error"},
    }
)
@hides_contacts
def create_client(
    client: ClientCreate,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    from app.api.core.permissions import can_edit_clients
    if not can_edit_clients(current_user, db):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    logger.info("Creating client")
    business_id = current_user.business_id if hasattr(current_user, 'business_id') else None
    if current_user.role in ["admin", "business_owner"] and not business_id:
        raise HTTPException(
            status_code=400,
            detail=_("business_id_required_for_client_creation", locale)
        )
    from app.api.core.permissions import get_accessible_client_ids
    # same phone/email among the caller's own clients means it's the same person - say so instead of
    # quietly handing back the old card. Other businesses' clients are never matched (or exposed).
    within_ids = get_accessible_client_ids(db, current_user) or set()
    # a family sharing one number is fine once the staff said so; the same name + birthday never is
    shared_ok = client.allow_shared_contact
    duplicate = crud_client.find_duplicate_client(
        db,
        contact_phone=None if shared_ok else client.contact_phone,
        contact_email=None if shared_ok else client.contact_email,
        full_name=client.full_name,
        birth_date=client.birth_date,
        within_ids=within_ids,
    )
    for extra in [] if shared_ok else client.contacts or []:
        if duplicate:
            break
        # every number on the new card counts, not just the primary one
        duplicate = crud_client.find_duplicate_client(
            db,
            contact_phone=extra.value if extra.kind == "phone" else None,
            contact_email=extra.value if extra.kind == "email" else None,
            within_ids=within_ids,
        )
    if duplicate:
        existing, matched_by = duplicate
        raise HTTPException(status_code=409, detail={
            "message": _("client_exists", locale),
            "code": "client_exists",
            "existing_client_id": existing.id,
            "matched_by": matched_by,
        })
    if client.language is None:
        from app.api.core.client_language import default_client_language
        phones = [c for c in client.contacts or [] if c.kind == "phone"]
        phone = client.contact_phone or next(
            (c.value for c in sorted(phones, key=lambda c: not c.is_primary)), None)
        client = client.model_copy(update={
            "language": default_client_language(db, business_id, current_user, locale, phone=phone)})
    result = crud_client.create_client_for(
        db=db,
        client_in=client,
        business_id=business_id,
        specialist_id=current_user.id,
    )
    if business_id:
        from app.db.models.client_specialist_relation import ClientSpecialistRelation
        from app.db.models.client_business_relation import ClientBusinessRelation
        existing_specialist_relation = db.query(ClientSpecialistRelation).filter(
            ClientSpecialistRelation.client_id == result.id,
            ClientSpecialistRelation.specialist_id == current_user.id,
            ClientSpecialistRelation.business_id == business_id
        ).first()
        if not existing_specialist_relation:
            from app.api.crud import crud_client_specialist_relation
            from app.schemas.client_specialist_relation import ClientSpecialistRelationCreate
            crud_client_specialist_relation.create_relation(
                db,
                ClientSpecialistRelationCreate(
                    client_id=result.id,
                    specialist_id=current_user.id,
                    business_id=business_id
                )
            )
        existing_business_relation = db.query(ClientBusinessRelation).filter(
            ClientBusinessRelation.client_id == result.id,
            ClientBusinessRelation.business_id == business_id
        ).first()
        if not existing_business_relation:
            business_relation = ClientBusinessRelation(
                client_id=result.id,
                business_id=business_id
            )
            db.add(business_relation)
            db.commit()
    logger.info(f"Client created: id={result.id}")
    return result.model_dump() if hasattr(result, 'model_dump') else result
ClientSortField = Literal["id", "full_name", "contact_phone", "contact_email", "gender", "birth_date", "created_at",
                          "last_visit_at", "visits_count"]


def _with_attendance(db: Session, current_user: User, clients) -> list[ClientOut]:
    # counters for the whole page in two queries, so staff see the no-show history up front
    from app.api.core import attendance as attendance_core
    from app.schemas.client_overview import ClientAttendanceOut
    business_id = getattr(current_user, "business_id", None)
    rows = [ClientOut.model_validate(client) for client in clients]
    flags = attendance_core.client_attendance(
        db, [row.id for row in rows], business_id=business_id,
        specialist_id=None if business_id else current_user.id)
    return [row.model_copy(update={"attendance": ClientAttendanceOut(**vars(flags[row.id]))})
            if row.id in flags else row for row in rows]


def _client_list_scope(db: Session, current_user: User) -> dict:
    # who sees which cards - shared by the list and the exports so they never drift apart
    from app.api.core.permissions import get_accessible_client_ids, get_filtered_specialist_id
    if current_user.role in ("admin", "business_owner"):
        owner_id = None
    else:
        owner_id = get_filtered_specialist_id(current_user)
    return {
        "owner_id": owner_id,
        "business_id": getattr(current_user, "business_id", None),
        "accessible_client_ids": get_accessible_client_ids(db, current_user),
    }


def _field_scope(db: Session, current_user: User, scope: dict, field_id: Optional[int],
                 field_value: Optional[str], locale: str) -> dict:
    """Narrow the visible cards to those whose salon field matches (D1.3); a foreign field is 404."""
    if field_id is None:
        return scope
    from app.api.core import client_fields as fields_core
    from app.api.core.permissions import get_user_business_id
    from app.db.models.client_field import ClientField, ClientFieldValue
    business_id = get_user_business_id(current_user, db)
    field = db.query(ClientField).filter(
        ClientField.id == field_id, ClientField.business_id == business_id, ClientField.archived_at.is_(None),
    ).first() if business_id else None
    if field is None or field.id in fields_core.hidden_field_ids(db, current_user, business_id):
        raise HTTPException(status_code=404, detail=_("client_field_not_found", locale))
    matching = {row.client_id for row in db.query(ClientFieldValue).filter(ClientFieldValue.field_id == field.id)
                if fields_core.matches(field, row.value, field_value)}
    visible = scope["accessible_client_ids"]
    return {**scope, "accessible_client_ids": matching if visible is None else visible & matching}


def _tag_scope(db: Session, current_user: User, scope: dict, tag: Optional[str]) -> dict:
    """Narrow the visible cards to those with this tag in the user's salon (D2), any case."""
    if not tag or not tag.strip():
        return scope
    from app.api.core import client_tags as tags_core
    from app.api.core.permissions import get_user_business_id
    business_id = get_user_business_id(current_user, db)
    matching = tags_core.clients_with(db, business_id, tag.strip()) if business_id else set()
    visible = scope["accessible_client_ids"]
    return {**scope, "accessible_client_ids": matching if visible is None else visible & matching}


def _segment_scope(db: Session, current_user: User, scope: dict, segment: Optional[str]) -> dict:
    """Narrow the visible cards to a ready-made segment of the user's salon (D3)."""
    if not segment:
        return scope
    from app.api.core import client_segments as segments_core
    from app.api.core.permissions import can_view_financials, get_user_business_id
    business_id = get_user_business_id(current_user, db)
    matching = segments_core.members_by_segment(
        db, business_id, None if business_id else current_user.id,
        with_debts=segment == "debtors" and can_view_financials(current_user, db))[segment]
    visible = scope["accessible_client_ids"]
    return {**scope, "accessible_client_ids": matching if visible is None else visible & matching}


def filtered_client_scope(db: Session, current_user: User, *, field_id=None, field_value=None, tag=None,
                          segment=None, locale: str = "en") -> dict:
    """Who the list shows for these filters - the list, the exports and saved segments share it (D3)."""
    scope = _field_scope(db, current_user, _client_list_scope(db, current_user), field_id, field_value, locale)
    return _segment_scope(db, current_user, _tag_scope(db, current_user, scope, tag), segment)


def count_clients(db: Session, current_user: User, filters: dict, locale: str = "en") -> int:
    """How many clients the list would show for a saved segment's filters."""
    scope = filtered_client_scope(db, current_user, field_id=filters.get("field_id"),
                                  field_value=filters.get("field_value"), tag=filters.get("tag"),
                                  segment=filters.get("segment"), locale=locale)
    _clients, total = crud_client.list_clients(
        db, **scope, search=filters.get("q"), gender=filters.get("gender"), attendance=filters.get("attendance"),
        pagination=PaginationParams(page=1, per_page=1))
    return total


def _with_salon_columns(db: Session, current_user: User, clients, export_data: list[dict]) -> list[dict]:
    """The salon's data on each client (D8): tags, marketing consent (owner only), loyalty; then its fields."""
    from app.api.core.permissions import get_staff_record, get_user_business_id
    from app.db.models.client_business_relation import ClientBusinessRelation
    from app.db.models.client_cashback_balance import ClientCashbackBalance
    from app.db.models.loyalty_program import LoyaltyLevel
    from app.db.models.marketing_consent import MarketingConsent
    business_id = get_user_business_id(current_user, db)
    if not business_id or not export_data:
        return export_data
    ids = [getattr(c, "id", None) or c["id"] for c in clients]
    relations = {row.client_id: row for row in db.query(ClientBusinessRelation).filter(
        ClientBusinessRelation.business_id == business_id, ClientBusinessRelation.client_id.in_(ids))}
    levels = {row.id: row.name for row in db.query(LoyaltyLevel).filter(LoyaltyLevel.id.in_(
        {r.loyalty_level_id for r in relations.values() if r.loyalty_level_id}))}
    cashback: dict[int, list[str]] = {}
    for row in (db.query(ClientCashbackBalance).filter(ClientCashbackBalance.business_id == business_id,
                                                       ClientCashbackBalance.client_id.in_(ids),
                                                       ClientCashbackBalance.balance != 0)
                .order_by(ClientCashbackBalance.currency)):
        cashback.setdefault(row.client_id, []).append(f"{row.balance:.2f} {row.currency}")
    # consent is the owner's, as on the consent screen
    with_consent = current_user.role == "admin" or (
        current_user.role in ("business_owner", "specialist") and not get_staff_record(db, current_user))
    consents = {row.client_id: row for row in db.query(MarketingConsent).filter(
        MarketingConsent.business_id == business_id, MarketingConsent.client_id.in_(ids),
        MarketingConsent.channel == "email")} if with_consent else {}
    for client_id, row in zip(ids, export_data):
        relation = relations.get(client_id)
        tags = relation.tags if relation is not None and isinstance(relation.tags, list) else []
        row["Tags"] = ", ".join(str(tag) for tag in tags)
        if with_consent:
            consent = consents.get(client_id)
            row["Marketing Consent"] = consent.status if consent is not None else ""
            since = None if consent is None else (
                consent.subscribed_at if consent.status == "subscribed" else consent.revoked_at)
            row["Marketing Consent Since"] = since.isoformat(timespec="seconds") if since else ""
        points = relation.loyalty_points if relation is not None else 0
        row["Loyalty Points"] = f"{points:g}" if points else ""
        row["Loyalty Level"] = levels.get(relation.loyalty_level_id, "") if relation is not None else ""
        row["Cashback"] = "; ".join(cashback.get(client_id, []))
    return _with_field_columns(db, current_user, clients, export_data)


def _with_field_columns(db: Session, current_user: User, clients, export_data: list[dict]) -> list[dict]:
    """A column per active salon field, after the standard ones (D1.3)."""
    from app.api.core import client_fields as fields_core
    from app.api.core.permissions import get_user_business_id
    from app.db.models.client_field import ClientField, ClientFieldValue
    business_id = get_user_business_id(current_user, db)
    if not business_id or not export_data:
        return export_data
    fields = (db.query(ClientField).filter(ClientField.business_id == business_id, ClientField.archived_at.is_(None))
              .order_by(ClientField.position, ClientField.id).all())
    hidden = fields_core.hidden_field_ids(db, current_user, business_id)
    fields = [field for field in fields if field.id not in hidden]
    if not fields:
        return export_data
    ids = [getattr(c, "id", None) or c["id"] for c in clients]
    stored = {(row.field_id, row.client_id): row.value for row in db.query(ClientFieldValue).filter(
        ClientFieldValue.field_id.in_([f.id for f in fields]), ClientFieldValue.client_id.in_(ids))}
    taken = set(export_data[0])
    columns = []
    for field in fields:
        name = field.label
        while name in taken:
            name += " *"
        taken.add(name)
        columns.append((field.id, name))
    for client_id, row in zip(ids, export_data):
        for field_id, name in columns:
            row[name] = fields_core.export_text(stored.get((field_id, client_id)))
    return export_data


@router.get("/", response_model=PaginatedResponse[ClientListItemOut])
@hides_contacts
def list_clients(
    owner_id: Optional[int] = None,
    phone: Optional[str] = None,
    name: Optional[str] = None,
    q: Optional[str] = Query(None, max_length=200),
    gender: Optional[Literal["male", "female", "other"]] = None,
    attendance: Optional[ClientAttendanceFilter] = Query(
        None, description="Only clients with a no-show, a late cancel or a blocked online booking"),
    sort_by: ClientSortField = "id",
    sort_order: Literal["asc", "desc"] = "asc",
    page: int = Query(1, ge=1, le=MAX_PAGE),
    per_page: int = Query(20, ge=1, le=100),
    include_deleted: bool = Query(False, description="Include soft-deleted clients"),
    include_archived: bool = Query(False, description="Include archived clients"),
    field_id: Optional[int] = Query(None, description="Only clients with this salon field filled"),
    field_value: Optional[str] = Query(None, max_length=200, description="...and matching this value"),
    tag: Optional[str] = Query(None, max_length=40, description="Only clients with this tag, any case"),
    segment: Optional[ClientSegmentKey] = Query(None, description="Only clients in this ready-made segment"),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    if current_user.role != "admin":
        include_deleted = False
        include_archived = False
    pagination = PaginationParams(page=page, per_page=per_page)
    search_contacts, sort_by, sort_order = _contact_safe_query(db, current_user, phone, sort_by, sort_order, locale)
    clients, total = crud_client.list_clients(
        db,
        **filtered_client_scope(db, current_user, field_id=field_id, field_value=field_value, tag=tag,
                                segment=segment, locale=locale),
        phone=phone,
        name=name,
        search=q,
        gender=gender,
        attendance=attendance,
        sort_by=sort_by,
        sort_order=sort_order,
        search_contacts=search_contacts,
        visit_scope=_visit_scope(db, current_user),
        pagination=pagination,
        include_deleted=include_deleted,
        include_archived=include_archived,
    )
    items = [row.model_dump() for row in _with_attendance(db, current_user, clients)]
    from app.api.core.loyalty_balance_view import list_summaries
    from app.api.core.permissions import get_user_business_id
    business_id = get_user_business_id(current_user, db)
    if business_id:
        # one read for the whole page - the list used to ask /loyalty/balance per row
        summaries = list_summaries(db, [item["id"] for item in items], business_id)
        for item in items:
            item["loyalty"] = summaries[item["id"]]
    from app.api.core import client_visit_stats
    came = client_visit_stats.for_clients(db, [item["id"] for item in items], *_visit_scope(db, current_user))
    for item in items:
        item["last_visit_at"], item["visits_count"] = came.get(item["id"], (None, 0))
    return PaginatedResponse.create(
        items=items,
        total=total,
        page=page,
        per_page=per_page,
    )
@router.get("/search", response_model=ClientSearchOut, summary="Global client search with privacy restrictions")
@hides_contacts
def search_client_global(
    phone: Optional[str] = Query(None, description="Search by phone number"),
    email: Optional[str] = Query(None, description="Search by email"),
    name: Optional[str] = Query(None, description="Search by full name"),
    birth_date: Optional[date] = Query(None, description="Search by birth date (must be combined with name)"),
    create_link: bool = Query(False, description="Automatically create link to current business if client is found"),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    from app.api.core.permissions import can_edit_clients
    if not can_edit_clients(current_user, db):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    if (phone or email) and contacts_hidden(db, current_user):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    if not phone and not email and not (name and birth_date):
        raise HTTPException(
            status_code=400,
            detail=_("Must provide phone, email, or both name and birth_date", locale)
        )
    from app.api.core.permissions import get_accessible_client_ids
    # search used to cover every business on the platform (with medical data for "healthcare"
    # specialists, which anyone can claim to be at signup). Now: own clients only.
    client = crud_client.find_client_by_identifiers(
        db=db,
        contact_phone=phone,
        contact_email=email,
        full_name=name,
        birth_date=birth_date,
        within_ids=get_accessible_client_ids(db, current_user) or set(),
    )
    if not client:
        raise HTTPException(status_code=404, detail=_("client_not_found", locale))
    from app.db.models.specialist_type import get_category_for_type, SpecialistCategory, SpecialistType
    from app.db.models.specialist_profile import SpecialistProfile
    is_healthcare = False
    if current_user.role in ["specialist", "business_owner"]:
        specialist_type = None
        if hasattr(current_user, 'specialist_type') and current_user.specialist_type:
            try:
                specialist_type = SpecialistType(current_user.specialist_type)
            except (ValueError, TypeError):
                pass
        if not specialist_type:
            profile = db.query(SpecialistProfile).filter(
                SpecialistProfile.user_id == current_user.id
            ).first()
            if profile and profile.specialist_type:
                try:
                    specialist_type = SpecialistType(profile.specialist_type)
                except (ValueError, TypeError):
                    pass
        if specialist_type:
            category = get_category_for_type(specialist_type)
            is_healthcare = (category == SpecialistCategory.HEALTHCARE)
    if current_user.role == "admin":
        is_healthcare = True
    basic_medical_info = None
    if is_healthcare:
        from app.db.models.medical_profile import MedicalProfile
        medical_profile = db.query(MedicalProfile).filter(
            MedicalProfile.client_id == client.id
        ).first()
        if medical_profile:
            basic_medical_info = BasicMedicalInfo(
                allergies=medical_profile.allergies,
                chronic_diseases=medical_profile.chronic_diseases,
                pregnancy=medical_profile.pregnancy if medical_profile.pregnancy else None,
            )
    is_linked = False
    business_id = current_user.business_id if hasattr(current_user, 'business_id') else None
    if business_id:
        from app.db.models.client_business_relation import ClientBusinessRelation
        existing_relation = db.query(ClientBusinessRelation).filter(
            ClientBusinessRelation.client_id == client.id,
            ClientBusinessRelation.business_id == business_id
        ).first()
        is_linked = existing_relation is not None
        if create_link and not is_linked:
            business_relation = ClientBusinessRelation(
                client_id=client.id,
                business_id=business_id
            )
            db.add(business_relation)
            if current_user.role in ["business_owner", "specialist", "employee"]:
                from app.db.models.client_specialist_relation import ClientSpecialistRelation
                specialist_id = current_user.id
                if current_user.role == "employee":
                    from app.api.crud import crud_employee
                    employee = crud_employee.get_employee_by_user_id(db, current_user.id)
                    if employee:
                        specialist_id = employee.business_owner_id
                if specialist_id:
                    existing_spec_relation = db.query(ClientSpecialistRelation).filter(
                        ClientSpecialistRelation.client_id == client.id,
                        ClientSpecialistRelation.specialist_id == specialist_id,
                        ClientSpecialistRelation.business_id == business_id
                    ).first()
                    if not existing_spec_relation:
                        specialist_relation = ClientSpecialistRelation(
                            client_id=client.id,
                            specialist_id=specialist_id,
                            business_id=business_id
                        )
                        db.add(specialist_relation)
            db.commit()
            is_linked = True
    result = ClientSearchOut(
        id=client.id,
        full_name=client.full_name,
        birth_date=client.birth_date,
        gender=client.gender,
        contact_phone=client.contact_phone,
        contact_email=client.contact_email,
        contacts=[ClientContactOut.model_validate(c) for c in client.contacts],
        basic_medical_info=basic_medical_info if is_healthcare else None,
        is_linked_to_my_business=is_linked,
        created_at=client.created_at,
    )
    return result.model_dump()
@router.get("/{client_id}", response_model=ClientOut)
@hides_contacts
def get_client(
    client_id: int,
    include_deleted: bool = Query(False, description="Include soft-deleted client"),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    if current_user.role != "admin":
        include_deleted = False
    client = crud_client.get_client(db, client_id, include_deleted=include_deleted)
    if not client:
        raise HTTPException(status_code=404, detail=_("client_not_found", locale))
    from app.api.core.permissions import check_client_access
    if not check_client_access(db, current_user, client_id):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    return _with_attendance(db, current_user, [client])[0]
@router.put("/{client_id}", response_model=ClientOut)
@hides_contacts
def update_client(
    client_id: int,
    payload: ClientUpdate,
    request: Request,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    logger.info(f"Updating client: id={client_id}, user_id={current_user.id}")
    client = crud_client.get_client(db, client_id)
    if not client:
        logger.warning(f"Client not found: id={client_id}")
        raise HTTPException(status_code=404, detail=_("client_not_found", locale))
    from app.api.core.permissions import check_client_access, can_edit_clients
    if not can_edit_clients(current_user, db):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    if not check_client_access(db, current_user, client_id):
        logger.warning(f"Client update denied: user_id={current_user.id}, client_id={client_id}")
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    if contacts_hidden(db, current_user):
        # the role got the card without phone and e-mail (I1); an edit form sends that empty list back,
        # so whatever contacts come from this role are not theirs to change - keep the client's ones
        payload = ClientUpdate.model_validate(
            payload.model_dump(exclude_unset=True, exclude={"contacts", "contact_phone", "contact_email"}))
    from app.api.core.permissions import get_user_business_id

    business_id = get_user_business_id(current_user, db)
    result = crud_client.update_client(
        db,
        client,
        payload,
        business_id=business_id,
        owner_user_id=current_user.id,
        actor=current_user,
        request_id=audit_service.request_id_for(request),
    )
    logger.info(f"Client updated successfully: id={result.id}")
    return result.model_dump() if hasattr(result, 'model_dump') else result
def _visit_scope(db: Session, current_user: User) -> tuple[Optional[int], Optional[int]]:
    """Whose completed visits the list counts (W42): the salon's, or a solo specialist's own."""
    from app.api.core.permissions import get_user_business_id
    business_id = get_user_business_id(current_user, db)
    return (business_id, None) if business_id else (None, current_user.id)


_CONTACT_SORTS = {"contact_phone", "contact_email"}


def _contact_safe_query(db, current_user, phone, sort_by, sort_order, locale):
    """With hidden contacts (I1) they are no search key and no sort order: a known number must not
    tell whose it is. Gives (search_contacts, sort_by, sort_order)."""
    if not contacts_hidden(db, current_user):
        return True, sort_by, sort_order
    if phone:
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    if sort_by in _CONTACT_SORTS:
        return False, "id", "asc"
    return False, sort_by, sort_order


def _export_clients(db, current_user, phone, name, q, gender, sort_by, sort_order, field_id=None, field_value=None,
                    locale="en", tag=None, segment=None):
    # same rows as GET /clients/ with the same filters, just every page at once
    search_contacts, sort_by, sort_order = _contact_safe_query(db, current_user, phone, sort_by, sort_order, locale)
    scope = filtered_client_scope(db, current_user, field_id=field_id, field_value=field_value, tag=tag,
                                  segment=segment, locale=locale)
    clients, _total = crud_client.list_clients(
        db, **scope, phone=phone, name=name, search=q,
        gender=gender, sort_by=sort_by, sort_order=sort_order, search_contacts=search_contacts,
        visit_scope=_visit_scope(db, current_user),
    )
    return clients
@router.get("/export/csv", dependencies=[Depends(require_section("export"))])
@limiter.limit(EXPORT_LIMIT)
def export_clients_csv(
    request: Request,
    phone: Optional[str] = None,
    name: Optional[str] = None,
    q: Optional[str] = Query(None, max_length=200),
    gender: Optional[Literal["male", "female", "other"]] = None,
    sort_by: ClientSortField = "id",
    sort_order: Literal["asc", "desc"] = "asc",
    field_id: Optional[int] = None,
    field_value: Optional[str] = Query(None, max_length=200),
    tag: Optional[str] = Query(None, max_length=40),
    segment: Optional[ClientSegmentKey] = None,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    from app.api.core.export import export_to_csv, prepare_client_export_data
    clients = _export_clients(db, current_user, phone, name, q, gender, sort_by, sort_order, field_id, field_value,
                              locale, tag, segment)
    export_data = _with_salon_columns(db, current_user, clients, prepare_client_export_data(clients))
    if contacts_hidden(db, current_user):
        export_data = [{k: (None if ("Phone" in k or "Email" in k) else v) for k, v in row.items()} for row in export_data]
    return export_to_csv(export_data, filename="clients_export.csv")
@router.get("/export/excel", dependencies=[Depends(require_section("export"))])
@limiter.limit(EXPORT_LIMIT)
def export_clients_excel(
    request: Request,
    phone: Optional[str] = None,
    name: Optional[str] = None,
    q: Optional[str] = Query(None, max_length=200),
    gender: Optional[Literal["male", "female", "other"]] = None,
    sort_by: ClientSortField = "id",
    sort_order: Literal["asc", "desc"] = "asc",
    field_id: Optional[int] = None,
    field_value: Optional[str] = Query(None, max_length=200),
    tag: Optional[str] = Query(None, max_length=40),
    segment: Optional[ClientSegmentKey] = None,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    from app.api.core.export import export_to_excel, prepare_client_export_data
    clients = _export_clients(db, current_user, phone, name, q, gender, sort_by, sort_order, field_id, field_value,
                              locale, tag, segment)
    export_data = _with_salon_columns(db, current_user, clients, prepare_client_export_data(clients))
    if contacts_hidden(db, current_user):
        export_data = [{k: (None if ("Phone" in k or "Email" in k) else v) for k, v in row.items()} for row in export_data]
    return export_to_excel(export_data, filename="clients_export.xlsx", sheet_name="Clients")
@router.post("/{client_id}/qr-code/generate", response_model=QRCodeGenerateResponse)
@limiter.limit(SENSITIVE_LIMIT)
def generate_client_qr_code(
    request: Request,
    client_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    logger.info(f"Generating QR code for client: id={client_id}, user_id={current_user.id}")
    client = crud_client.get_client(db, client_id)
    if not client:
        logger.warning(f"Client not found: id={client_id}")
        raise HTTPException(status_code=404, detail=_("client_not_found", locale))
    from app.api.core.permissions import check_client_access
    if not check_client_access(db, current_user, client_id):
        logger.warning(f"QR code generation denied: user_id={current_user.id}, client_id={client_id}")
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    try:
        qr_data, access_password = crud_client.generate_client_qr_code(db, client_id)
    except ValueError as e:
        logger.error(f"Error generating QR code: {str(e)}")
        raise HTTPException(status_code=400, detail=str(e))
    qr_image_base64 = generate_qr_code_base64(qr_data)
    from app.api.core.config import settings
    base_url = getattr(settings, 'frontend_url', 'http://localhost:3000')
    qr_code_url = f"{base_url}/client/history?qr={qr_data}"
    logger.info(f"QR code generated successfully: client_id={client_id}")
    return QRCodeGenerateResponse(
        qr_code_data=qr_data,
        qr_code_image_base64=qr_image_base64,
        access_password=access_password,
        qr_code_url=qr_code_url,
    )
@guest_router.post("/qr-code/access", response_model=ClientHistoryResponse)
@limiter.limit(SENSITIVE_LIMIT)
def access_client_history_by_qr(
    request: Request,
    payload: QRCodeAccessRequest,
    db: Session = Depends(deps.get_db),
    locale: str = Depends(deps.get_locale),
):
    logger.info(f"QR code access attempt: qr_data={payload.qr_code_data[:20]}...")
    parsed = parse_qr_code_data(payload.qr_code_data)
    if not parsed:
        logger.warning("Invalid QR code format")
        raise HTTPException(status_code=400, detail=_("invalid_qr_code", locale))
    client_id, hash_value = parsed
    if not verify_qr_code_hash(client_id, hash_value):
        logger.warning(f"Invalid QR code hash: client_id={client_id}")
        raise HTTPException(status_code=400, detail=_("invalid_qr_code", locale))
    client = crud_client.get_client_by_qr_code(db, payload.qr_code_data)
    if not client:
        logger.warning(f"Client not found for QR code: client_id={client_id}")
        raise HTTPException(status_code=404, detail=_("client_not_found", locale))
    if crud_client.qr_locked(client):
        raise HTTPException(status_code=429, detail=_("qr_access_locked", locale))
    if not crud_client.verify_client_access_password(db, client_id, payload.password):
        logger.warning(f"Invalid password for QR code access: client_id={client_id}")
        # 403, not 401: nobody is logged in here, and 401 makes the web app think the session died
        raise HTTPException(status_code=403, detail=_("invalid_password", locale))
    from app.api.core.subscription_access import enforce_client_access
    enforce_client_access(db, client, write=False)
    visits, total = crud_visit.list_visits(db, client_id=client_id)
    total_spending = sum(v.price or 0 for v in visits)
    last_visit_date = None
    if visits:
        last_visit = max(visits, key=lambda v: v.date_start)
        last_visit_date = utc_iso(last_visit.date_start)
    visits_data = [
        {
            "id": v.id,
            "date_start": utc_iso(v.date_start),
            "date_end": utc_iso(v.date_end) if v.date_end else None,
            "service_name": v.service_name,
            "price": v.price,
            "status": v.status,
            "note": v.note,
        }
        for v in visits
    ]
    logger.info(f"QR code access successful: client_id={client_id}, visits={total}")
    return ClientHistoryResponse(
        client_id=client.id,
        client_name=client.full_name,
        visits=visits_data,
        total_visits=total,
        total_spending=total_spending,
        last_visit_date=last_visit_date,
    )


@limiter.limit(SENSITIVE_LIMIT)
def issue_visitor_invitation(request: Request, body: ClientInviteIssueIn,
                              client_id: int = Path(gt=0),
                              current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
                              token: str = Depends(deps.oauth2_scheme),
                              db: Session = Depends(deps.get_db),
                              locale: str = Depends(deps.get_locale)) -> ClientInviteIssueOut:
    try:
        prepared = visitor_client_invite_issue.issue_client_invite(db, current_user.id, client_id, body.email)
        # Reset/logout may have revoked this same credential while User was locked elsewhere.
        fresh = deps.get_current_user(request=request, token=token, db=db)
        if fresh.id != current_user.id:
            raise HTTPException(status_code=401, detail=_("invalid_credentials", locale))
    except visitor_client_invite_issue.InvalidInviteRecipient:
        db.rollback()
        raise HTTPException(status_code=422, detail=_("visitor_invite_recipient_invalid", locale)) from None
    except visitor_invite_authorization.InviteAuthorizationDenied:
        db.rollback()
        raise HTTPException(status_code=403, detail=_("not_allowed", locale)) from None
    except (visitor_invite_authorization.InviteAuthorizationBusy, visitor_client_invite_issue.InviteIssueUnavailable):
        db.rollback()
        raise HTTPException(status_code=409, detail=_("visitor_invite_retry", locale)) from None
    except HTTPException:
        db.rollback()
        raise
    db.commit()
    return ClientInviteIssueOut(token=prepared.raw_token, expires_at=prepared.expires_at)


router.add_api_route(
    "/{client_id}/visitor-invitations", issue_visitor_invitation, methods=["POST"],
    status_code=201, response_model=ClientInviteIssueOut, route_class_override=NoStoreRoute,
)


class ClientEraseIn(BaseModel):
    # the client's name as the card shows it: erasing the wrong person cannot be undone
    confirm_name: str = Field(max_length=255)


class ClientEraseOut(BaseModel):
    client_id: int
    # False: another salon also serves the client and keeps the card; only this salon's part went
    anonymised: bool
    files_removed: int


def _salon_client(db: Session, current_user: User, client_id: int, locale: str):
    """R15: only those who run the salon hand out or erase a client's data, and only this salon's client."""
    from app.api.core.notification_access import notification_business_id
    from app.api.core.permissions import get_business_client_ids
    business_id = notification_business_id(db, current_user, locale)
    person = crud_client.get_client(db, client_id)
    if person is None or client_id not in (get_business_client_ids(db, business_id) or set()):
        raise HTTPException(status_code=404, detail=_("client_not_found", locale))
    return business_id, person


@router.get("/{client_id}/personal-data", summary="Everything the salon keeps about one client, in a zip (R15)")
@limiter.limit(EXPORT_LIMIT)
def export_client_personal_data(
    request: Request,
    client_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    from fastapi.responses import StreamingResponse
    from app.api.core import client_privacy
    from app.api.core.clock import utcnow
    business_id, _person = _salon_client(db, current_user, client_id, locale)
    archive = client_privacy.export_zip(db, business_id, client_id)

    def chunks():
        try:
            while block := archive.read(1024 * 1024):
                yield block
        finally:
            archive.close()

    name = f"xtrix-client-{client_id}-{utcnow():%Y%m%d}.zip"
    return StreamingResponse(chunks(), media_type="application/zip",
                             headers={"Content-Disposition": f'attachment; filename="{name}"',
                                      "Cache-Control": "no-store"})


@router.post("/{client_id}/erase", response_model=ClientEraseOut,
             summary="Forget a client in this salon; financial records stay without a name (R15)")
@limiter.limit(SENSITIVE_LIMIT)
def erase_client(
    request: Request,
    client_id: int,
    payload: ClientEraseIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    from app.api.core import client_privacy
    business_id, person = _salon_client(db, current_user, client_id, locale)
    if " ".join(payload.confirm_name.split()).casefold() != " ".join((person.full_name or "").split()).casefold():
        raise HTTPException(status_code=409, detail={"code": "client_erase_name_mismatch",
                                                     "message": _("client_erase_name_mismatch", locale)})
    anonymised, keys = client_privacy.erase(db, business_id, person, actor_id=current_user.id)
    audit_service.record_event(db, action="client.erased", entity_type="client", entity_id=client_id,
                               business_id=business_id, changes={"anonymised": anonymised, "files": len(keys)},
                               actor=current_user, request_id=audit_service.request_id_for(request))
    db.commit()
    removed = client_privacy.remove_files(keys)
    logger.info("client erased: business_id=%s client_id=%s anonymised=%s files=%s",
                business_id, client_id, anonymised, removed)
    return ClientEraseOut(client_id=client_id, anonymised=anonymised, files_removed=removed)
