from sqlalchemy import Boolean, CheckConstraint, Column, DateTime, Float, ForeignKey, Integer, JSON, Text, UniqueConstraint
from sqlalchemy.orm import relationship
from app.db.base import Base
from app.db.types import LegacyMoney
from app.api.core.clock import utcnow
class ClientBusinessRelation(Base):
    __tablename__ = "client_business_relations"
    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True)
    birthday_discount = Column(Boolean, default=False, index=True)
    personal_notes = Column(Text, nullable=True)  
    tags = Column(JSON, nullable=True)  
    preferences = Column(Text, nullable=True)  
    inventory = Column(JSON, nullable=True)  
    loyalty_points = Column(Float, default=0.0, nullable=False, index=True)  
    loyalty_cashback = Column(LegacyMoney, default=0.0, nullable=False, index=True)  
    loyalty_level_id = Column(Integer, ForeignKey("loyalty_levels.id", ondelete="SET NULL"), nullable=True, index=True)  
    created_at = Column(DateTime, default=utcnow, index=True)
    # I6b: the client of this salon who brought this one, and when that client was rewarded for it
    referred_by_client_id = Column(Integer, ForeignKey("clients.id", ondelete="SET NULL"), nullable=True, index=True)
    referral_rewarded_at = Column(DateTime, nullable=True)
    # set = this client can't book online here (no-show rule or staff), cleared by staff
    online_booking_blocked_at = Column(DateTime, nullable=True)
    # R26: set = this client pays a deposit when booking online here (no-show rule or staff), cleared by staff
    deposit_required_at = Column(DateTime, nullable=True)
    __table_args__ = (
        UniqueConstraint('client_id', 'business_id', name='uq_client_business'),
        CheckConstraint('referred_by_client_id IS NULL OR referred_by_client_id <> client_id',
                        name='ck_client_business_relations_not_self_referred'),
    )
    client = relationship("Client", back_populates="business_relations", lazy="select", foreign_keys=[client_id])
    business = relationship("Business", back_populates="client_relations", lazy="select")
