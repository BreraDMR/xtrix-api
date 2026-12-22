from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import relationship

from app.api.core.clock import utcnow
from app.db.base import Base


class StaffTask(Base):
    """A task for someone in the salon (R7): call a client, order dye, fix the chair."""
    __tablename__ = "staff_tasks"
    __table_args__ = (
        CheckConstraint("status IN ('open', 'done')", name="ck_staff_tasks_status"),
        CheckConstraint("(status = 'done') = (completed_at IS NOT NULL)", name="ck_staff_tasks_completed_at"),
        Index("ix_staff_tasks_business_assignee_status", "business_id", "assignee_id", "status"),
    )

    id = Column(Integer, primary_key=True, index=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True)
    title = Column(String(200), nullable=False)
    description = Column(Text, nullable=True)
    # a person who leaves takes nobody's work along: the task stays, unassigned
    assignee_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    # a task about a client goes with the client's data
    client_id = Column(Integer, ForeignKey("clients.id", ondelete="CASCADE"), nullable=True, index=True)
    due_at = Column(DateTime, nullable=True)
    status = Column(String(10), nullable=False, default="open", server_default="open")
    created_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)
    updated_at = Column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)
    completed_at = Column(DateTime, nullable=True)

    assignee = relationship("User", foreign_keys=[assignee_id], lazy="select")
    created_by = relationship("User", foreign_keys=[created_by_id], lazy="select")
    client = relationship("Client", lazy="select")
