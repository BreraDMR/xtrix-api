from sqlalchemy import JSON, CheckConstraint, Column, Date, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import relationship

from app.api.core.clock import utcnow
from app.db.base import Base


class LeaveRequest(Base):
    """A master asks for a vacation, sick leave or a day off (R13); the owner or an admin decides."""
    __tablename__ = "leave_requests"
    __table_args__ = (
        CheckConstraint("kind IN ('vacation', 'sick', 'day_off')", name="ck_leave_requests_kind"),
        CheckConstraint("status IN ('pending', 'approved', 'rejected', 'cancelled')", name="ck_leave_requests_status"),
        CheckConstraint("date_to >= date_from", name="ck_leave_requests_period"),
        CheckConstraint("(status IN ('approved', 'rejected')) = (decided_at IS NOT NULL)",
                        name="ck_leave_requests_decided"),
        Index("ix_leave_requests_business_status", "business_id", "status"),
    )

    id = Column(Integer, primary_key=True, index=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True)
    specialist_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String(10), nullable=False)
    # days of the salon's calendar, both included
    date_from = Column(Date, nullable=False)
    date_to = Column(Date, nullable=False)
    note = Column(Text, nullable=True)
    status = Column(String(10), nullable=False, default="pending", server_default="pending")
    decided_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    decided_at = Column(DateTime, nullable=True)
    decision_note = Column(Text, nullable=True)
    # schedule days the approval took over (own hours or another closed day), given back when it is taken back
    replaced_days = Column(JSON, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)

    specialist = relationship("User", foreign_keys=[specialist_id], lazy="select")
    decided_by = relationship("User", foreign_keys=[decided_by_id], lazy="select")
