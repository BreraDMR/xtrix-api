"""H3: a master's Google Calendar link and which Google event stands for which visit."""
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Index, Integer, LargeBinary, String, UniqueConstraint, text

from app.api.core.clock import utcnow
from app.db.base import Base


class GoogleCalendarLink(Base):
    __tablename__ = "google_calendar_links"
    __table_args__ = (UniqueConstraint("user_id", name="uq_google_calendar_links_user"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    # the refresh token, AES-GCM with CHANNEL_ACCOUNT_KEYS, bound to the user
    key_id = Column(String(32), nullable=False)
    nonce = Column(LargeBinary, nullable=False)
    ciphertext = Column(LargeBinary, nullable=False)
    calendar_id = Column(String(255), nullable=False)
    # active | revoked (Google refused the grant: connect again)
    status = Column(String(16), nullable=False, default="active", server_default="active")
    last_error = Column(String(200), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)
    updated_at = Column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)


class GoogleCalendarEvent(Base):
    __tablename__ = "google_calendar_events"
    __table_args__ = (UniqueConstraint("link_id", "visit_id", name="uq_google_calendar_events_link_visit"),
                      Index("ix_google_calendar_events_pending", "pending", postgresql_where=text("pending")))

    id = Column(Integer, primary_key=True)
    link_id = Column(Integer, ForeignKey("google_calendar_links.id", ondelete="CASCADE"), nullable=False)
    visit_id = Column(Integer, ForeignKey("visits.id", ondelete="CASCADE"), nullable=False, index=True)
    event_id = Column(String(255), nullable=True)
    pending = Column(Boolean, nullable=False, default=True, server_default="true")
    attempts = Column(Integer, nullable=False, default=0, server_default="0")
    next_attempt_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)
    updated_at = Column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)
