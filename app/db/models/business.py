from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, Numeric, String, Text
from sqlalchemy.orm import relationship
from app.db.base import Base
from app.api.core.clock import utcnow
class Business(Base):
    __tablename__ = "businesses"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False, index=True)
    business_type = Column(
        String, 
        nullable=False, 
        index=True,
        comment="Business type: salon, clinic, medical, dental, hospital, individual"
    )
    address = Column(Text, nullable=True)
    phone = Column(String, nullable=True, index=True)
    email = Column(String, nullable=True, index=True)
    description = Column(Text, nullable=True)
    currency = Column(String, nullable=False, default="EUR", index=True)  
    # what the business mainly does (SpecialistType value); empty = not picked yet
    specialist_type = Column(String(64), nullable=True)
    # the assistant's name in this business; empty = the default for the interface language
    assistant_name = Column(String(30), nullable=True)
    assistant_gender = Column(String(10), nullable=False, default="female", server_default="female")
    # scheduling policy; visits stay in UTC and are shown in this zone
    timezone = Column(String(64), nullable=False, default="UTC", server_default="UTC")
    booking_horizon_days = Column(Integer, nullable=False, default=30, server_default="30")
    booking_lead_time_minutes = Column(Integer, nullable=False, default=0, server_default="0")
    # a cancel closer than this to the start counts as a late cancel; 0 = don't track them
    late_cancel_window_hours = Column(Integer, nullable=False, default=24, server_default="24")
    # R5: a guest may cancel or move a visit online until this many hours before it; 0 - until it starts
    cancel_window_hours = Column(Integer, nullable=False, default=24, server_default="24")
    # R11: the owners' morning digest - off by default, at this hour of the salon's day, by e-mail or Telegram
    morning_digest_enabled = Column(Boolean, nullable=False, default=False, server_default="false")
    morning_digest_hour = Column(Integer, nullable=False, default=8, server_default="8")
    morning_digest_channel = Column(String(10), nullable=False, default="email", server_default="email")
    # R12: the owner asked to delete the salon; the booking link is closed and the salon goes on this date
    deletion_requested_at = Column(DateTime, nullable=True)
    deletion_scheduled_for = Column(DateTime, nullable=True)
    deletion_requested_by = Column(Integer, nullable=True)
    # "N no-shows within M months" -> tag the client and maybe stop their online booking. Off by default
    noshow_rule_enabled = Column(Boolean, nullable=False, default=False, server_default="false")
    noshow_rule_threshold = Column(Integer, nullable=False, default=3, server_default="3")
    noshow_rule_period_months = Column(Integer, nullable=False, default=6, server_default="6")
    noshow_rule_tag = Column(String(40), nullable=False, default="no-show", server_default="no-show")
    noshow_rule_block_online = Column(Boolean, nullable=False, default=False, server_default="false")
    # R26: reaching the rule asks the client for a deposit of at least this share of the price when booking online
    noshow_rule_require_deposit = Column(Boolean, nullable=False, default=False, server_default="false")
    noshow_rule_deposit_percent = Column(Integer, nullable=False, default=50, server_default="50")
    # C10: the AI administrator in chats - suggest (the staff send) or auto; the paid feature ai_admin switches it on
    ai_admin_mode = Column(String(8), nullable=False, default='suggest', server_default='suggest')
    # R14: inbox messages translated between the master's and the client's language; off until turned on
    chat_translation_enabled = Column(Boolean, nullable=False, default=False, server_default='false')
    # payroll (F1.1): materials off the master's pay - none, the full cost, or cost x commission rate
    payroll_materials_mode = Column(String(12), nullable=False, default='none', server_default='none')
    # tips (F1.1): the visit's tip field is off unless the salon switches it on; the master's part, %
    tips_enabled = Column(Boolean, nullable=False, default=False, server_default='false')
    payroll_tips_share = Column(Numeric(5, 2), nullable=False, default=100, server_default='100')
    # product sales (R1, Damir 22.12): the master's part of a sale credited to them, %; 0 - not paid
    payroll_sales_share = Column(Numeric(5, 2), nullable=False, default=0, server_default='0')
    # a demo / load-test salon (scripts/seed_load_salon.py); never set through the API
    is_demo = Column(Boolean, nullable=False, default=False, server_default="false")
    # client cards are shared with the owner's other salons that share too (N3); off = this salon keeps its own
    share_clients = Column(Boolean, nullable=False, default=False, server_default="false")
    # the salon as the buyer on invoices from the platform (I2); empty = its name and address
    billing_name = Column(String(255), nullable=True)
    billing_address = Column(Text, nullable=True)
    ico = Column(String(20), nullable=True)
    dic = Column(String(20), nullable=True)
    # R21: the salon's own account for QR bank payments (SPD) from its guests; empty = no QR
    payment_iban = Column(String(34), nullable=True)
    created_at = Column(DateTime, default=utcnow, index=True)
    deleted_at = Column(DateTime, nullable=True, index=True)
    # the owner who made the salon; one owner can have several (N3), their account points at the active one
    owner_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)  
    users = relationship("User", back_populates="business", lazy="dynamic", foreign_keys="User.business_id")
    specialist_profiles = relationship("SpecialistProfile", back_populates="business", lazy="dynamic")
    client_relations = relationship("ClientBusinessRelation", back_populates="business", lazy="dynamic", cascade="all,delete")
    visits = relationship("Visit", back_populates="business", lazy="dynamic")
    services = relationship("Service", back_populates="business", lazy="dynamic")
    public_booking_settings = relationship(
        "PublicBookingSettings",
        back_populates="business",
        uselist=False,
        cascade="all, delete-orphan",
    )
