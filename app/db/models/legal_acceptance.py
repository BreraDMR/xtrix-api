"""LEGAL-03 (XT-647): one accepted legal text - who, which document, which version, when.

A journal: a new version accepted later is a new row, the old one stays as proof.
"""
from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Integer, String

from app.api.core.clock import utcnow
from app.db.base import Base


class LegalAcceptance(Base):
    __tablename__ = "legal_acceptances"
    __table_args__ = (
        CheckConstraint("(user_id IS NULL) <> (visitor_account_id IS NULL)", name="ck_legal_acceptances_one_subject"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    visitor_account_id = Column(Integer, ForeignKey("visitor_accounts.id", ondelete="CASCADE"), nullable=True,
                                index=True)
    document = Column(String(16), nullable=False)  # terms | dpa | visitor_terms
    version = Column(String(32), nullable=False)
    accepted_at = Column(DateTime, nullable=False, default=utcnow)
