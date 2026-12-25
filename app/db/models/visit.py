from sqlalchemy import Boolean, CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, Numeric, String, text
from sqlalchemy.orm import relationship
from app.db.base import Base
from app.db.types import LegacyMoney
from app.api.core.clock import utcnow
class Visit(Base):
    __tablename__ = "visits"
    __table_args__ = (
        CheckConstraint(
            """currency_snapshot IS NULL OR currency_snapshot COLLATE "C" ~ '^[A-Z]{3}$'""",
            name="ck_visits_currency_snapshot",
        ),
        CheckConstraint("tip_amount BETWEEN 0 AND 100000000", name="ck_visits_tip_amount"),
        # XT-1169: a CRM create sent again after a lost answer is the same visit
        Index("uq_visits_client_request", "business_id", "client_request_id", unique=True,
              postgresql_where=text("client_request_id IS NOT NULL")),
    )
    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    specialist_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    service_id = Column(Integer, ForeignKey("services.id"), nullable=True, index=True)
    business_id = Column(Integer, ForeignKey("businesses.id"), nullable=True, index=True)  
    # H1: the recurring series this visit was booked in, if any
    series_id = Column(Integer, ForeignKey("visit_series.id", ondelete="SET NULL"), nullable=True, index=True)
    date_start = Column(DateTime, nullable=False, index=True)
    date_end = Column(DateTime, nullable=True, index=True)
    service_name = Column(String, nullable=True)  
    note = Column(String, nullable=True)
    photo_url = Column(String, nullable=True)
    price = Column(LegacyMoney, nullable=True, index=True)
    # NULL means the currency of these stored prices is not known.
    currency_snapshot = Column(String(3), nullable=True)
    # Database-owned evidence survives later status or payment-method edits.
    manual_payment_recorded_at = Column(DateTime, nullable=True)
    # the tip (F1.1), in currency_snapshot; NULL - no tip. Only through PUT /visits/{id}/tip
    tip_amount = Column(Numeric(18, 2), nullable=True)
    status = Column(String, default="planned", index=True)
    # true when the visit was cancelled inside the salon's cancellation window
    late_cancel = Column(Boolean, nullable=False, default=False, server_default="false")
    client_confirmed_at = Column(DateTime, nullable=True)
    payment_method = Column(String, nullable=True, index=True)  
    # I5: online (public booking), staff (made in the CRM), import; null = unknown (older visits)
    source = Column(String(10), nullable=True)
    client_request_id = Column(String(64), nullable=True)
    utm_source = Column(String(100), nullable=True)
    utm_medium = Column(String(100), nullable=True)
    utm_campaign = Column(String(100), nullable=True)
    created_at = Column(DateTime, default=utcnow, index=True)
    deleted_at = Column(DateTime, nullable=True, index=True)  
    archived_at = Column(DateTime, nullable=True, index=True)  
    client = relationship("Client", back_populates="visits", lazy="select")
    specialist = relationship("User", back_populates="visits", lazy="select")
    service = relationship("Service", back_populates="visits", lazy="select")
    business = relationship("Business", lazy="select")
    items = relationship(
        "VisitItem",
        back_populates="visit",
        lazy="select",
        order_by="VisitItem.position",
        cascade="all, delete-orphan",
    )
    payment_attempts = relationship(
        "ServicePaymentAttempt",
        back_populates="visit",
        lazy="select",
        order_by="ServicePaymentAttempt.id",
    )
