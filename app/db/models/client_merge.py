"""A merge of a duplicate client into the kept card in one salon (D5), with what it changed so it can be undone."""
from sqlalchemy import JSON, Column, DateTime, ForeignKey, Integer

from app.api.core.clock import utcnow
from app.db.base import Base


class ClientMerge(Base):
    __tablename__ = "client_merges"

    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True)
    keep_id = Column(Integer, ForeignKey("clients.id", ondelete="SET NULL"), nullable=True)
    merge_id = Column(Integer, ForeignKey("clients.id", ondelete="SET NULL"), nullable=True)
    # moved row ids per table, relation snapshots, cashback added, contacts added - see client_merge.merge()
    journal = Column(JSON, nullable=False)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)
    undone_at = Column(DateTime, nullable=True)
    undone_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
