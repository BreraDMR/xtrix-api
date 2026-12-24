"""The salon's own client fields (D1): what the owner adds to the client card, and the values.

A field belongs to one salon; values live per salon and client, so the same person in two salons
has two independent sets. Archiving a field hides it and keeps its values.
"""
from sqlalchemy import JSON, Boolean, Column, DateTime, ForeignKey, Integer, String, UniqueConstraint

from app.api.core.clock import utcnow
from app.db.base import Base


class ClientField(Base):
    __tablename__ = "client_fields"

    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True)
    label = Column(String(80), nullable=False)
    # text | number | select | multiselect | date | datetime | checkbox | file
    kind = Column(String(16), nullable=False)
    # choices for select and multiselect, in the owner's order
    options = Column(JSON, nullable=True)
    required = Column(Boolean, nullable=False, default=False, server_default="false")
    in_card = Column(Boolean, nullable=False, default=True, server_default="true")
    # D1.4: shown in the visit window; asked in the public booking form
    in_visit = Column(Boolean, nullable=False, default=False, server_default="false")
    in_booking = Column(Boolean, nullable=False, default=False, server_default="false")
    # D1.4: role refs ("admin", "custom:7") that see this field; empty or null = everyone in the salon.
    # The owner always sees it.
    visible_roles = Column(JSON, nullable=True)
    position = Column(Integer, nullable=False, default=0, server_default="0")
    archived_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)


class ClientFieldValue(Base):
    __tablename__ = "client_field_values"
    __table_args__ = (UniqueConstraint("field_id", "client_id", name="uq_client_field_values_field_client"),)

    id = Column(Integer, primary_key=True)
    field_id = Column(Integer, ForeignKey("client_fields.id", ondelete="CASCADE"), nullable=False, index=True)
    client_id = Column(Integer, ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True)
    value = Column(JSON, nullable=False)
    updated_at = Column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)
