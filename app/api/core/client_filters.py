"""Which clients of a salon match the client list's filters (D4) - without a user, for audiences.

The same filters as GET /clients/ (search, gender, attendance, salon field, tag, ready-made segment), applied to
every client of the salon. Who may see what is the caller's business: the campaign is owner-level, tagging narrows
to the user's own clients itself.
"""
from typing import Optional

from sqlalchemy.orm import Session

from app.api.core import client_segments, client_tags
from app.api.core.permissions import get_business_client_ids
from app.api.crud import crud_client


def matching_client_ids(db: Session, business_id: int, filters: dict,
                        within: Optional[set[int]] = None) -> set[int]:
    ids = get_business_client_ids(db, business_id) or set()
    if within is not None:
        ids &= within
    if filters.get("field_id"):
        from app.api.core import client_fields as fields_core
        from app.db.models.client_field import ClientField, ClientFieldValue
        field = db.query(ClientField).filter(ClientField.id == filters["field_id"],
                                             ClientField.business_id == business_id,
                                             ClientField.archived_at.is_(None)).first()
        if field is None:
            return set()
        ids &= {row.client_id for row in db.query(ClientFieldValue).filter(ClientFieldValue.field_id == field.id)
                if fields_core.matches(field, row.value, filters.get("field_value"))}
    if filters.get("tag"):
        ids &= client_tags.clients_with(db, business_id, filters["tag"])
    if filters.get("segment"):
        ids &= client_segments.members_by_segment(db, business_id, None,
                                                  with_debts=filters["segment"] == "debtors")[filters["segment"]]
    if not ids:
        return set()
    clients, _total = crud_client.list_clients(
        db, business_id=business_id, accessible_client_ids=ids, search=filters.get("q"),
        gender=filters.get("gender"), attendance=filters.get("attendance"))
    return {client.id for client in clients}
