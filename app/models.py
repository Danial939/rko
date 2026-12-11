from datetime import datetime
from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Lead(Base):
    __tablename__ = "leads"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(Integer, index=True)
    offer_id: Mapped[int | None] = mapped_column(ForeignKey("offer_templates.id"), nullable=True, index=True)
    platform: Mapped[str] = mapped_column(String(80), default="")
    lead_type: Mapped[str] = mapped_column(String(80), default="РКО")
    offer: Mapped[str] = mapped_column(String(160), default="")
    url: Mapped[str] = mapped_column(String(500), default="")
    partner_url: Mapped[str] = mapped_column(String(500), default="")
    full_name: Mapped[str] = mapped_column(String(160), default="")
    payout: Mapped[float | None] = mapped_column(Float, nullable=True)
    # partner_reward = your expected income; payout = payment to the client.
    partner_reward: Mapped[float | None] = mapped_column(Float, nullable=True)
    expense: Mapped[float] = mapped_column(Float, default=0)
    target_action: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(80), default="В работе", index=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True, index=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(80), default="")
    phone: Mapped[str] = mapped_column(String(40), default="")
    tg_username: Mapped[str] = mapped_column(String(80), default="")
    cards: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    reminders: Mapped[list["Reminder"]] = relationship(back_populates="lead", cascade="all, delete-orphan")


class OfferTemplate(Base):
    __tablename__ = "offer_templates"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(Integer, index=True)
    platform: Mapped[str] = mapped_column(String(80))
    lead_type: Mapped[str] = mapped_column(String(80))
    name: Mapped[str] = mapped_column(String(160))
    referral_url: Mapped[str] = mapped_column(String(500), default="")
    partner_url: Mapped[str] = mapped_column(String(500), default="")
    partner_reward: Mapped[float] = mapped_column(Float, default=0)
    client_payout: Mapped[float] = mapped_column(Float, default=0)
    target_action: Mapped[str] = mapped_column(Text, default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    requires: Mapped[str] = mapped_column(String(200), default="")
    icon: Mapped[str] = mapped_column(String(8), default="🏦")
    logo_slug: Mapped[str] = mapped_column(String(80), default="")
    logo_data: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class Reminder(Base):
    __tablename__ = "reminders"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id"), index=True)
    owner_id: Mapped[int] = mapped_column(Integer, index=True)
    message: Mapped[str] = mapped_column(Text)
    remind_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), index=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
    lead: Mapped[Lead] = relationship(back_populates="reminders")


class ConversationMessage(Base):
    """Short persistent memory for the personal assistant, scoped to one owner."""
    __tablename__ = "conversation_messages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(Integer, index=True)
    role: Mapped[str] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


class Note(Base):
    """Личный кабинет: памятки о ЦД, выплатах и прочем."""
    __tablename__ = "notes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(Integer, index=True)
    category: Mapped[str] = mapped_column(String(40), default="Прочее")
    title: Mapped[str] = mapped_column(String(160), default="")
    body: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
