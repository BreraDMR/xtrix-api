"""One opt-in or opt-out of marketing (D6): when, where from, the wording the client saw, the campaign.

marketing_consents keeps the current state; this journal keeps the history.
"""
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String

from app.api.core.clock import utcnow
from app.db.base import Base


class MarketingConsentEvent(Base):
    __tablename__ = "marketing_consent_events"

    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True)
    client_id = Column(Integer, ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True)
    channel = Column(String(20), nullable=False)
    action = Column(String(16), nullable=False)  # subscribed | unsubscribed
    source = Column(String(32), nullable=False)
    source_ref = Column(String(64), nullable=True)
    # translation key of the consent text the client ticked; null where it wasn't a tick box
    wording = Column(String(64), nullable=True)
    # LEGAL-02: which version of that text and in which language it was shown; null where unknown
    wording_version = Column(String(16), nullable=True)
    language = Column(String(5), nullable=True)
    campaign_id = Column(Integer, ForeignKey("campaigns.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow, index=True)
