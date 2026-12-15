from datetime import datetime
from sqlalchemy import select, text
from sqlalchemy import update as sa_update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from .config import settings
from .models import Base, ConversationMessage, Lead, Note, OfferTemplate, Reminder

SQLITE_NEW_COLUMNS = {
    "leads": {"source": "VARCHAR(80) DEFAULT ''", "phone": "VARCHAR(40) DEFAULT ''", "tg_username": "VARCHAR(80) DEFAULT ''", "cards": "VARCHAR(200) DEFAULT ''", "partner_url": "VARCHAR(500) DEFAULT ''"},
    "offer_templates": {"requires": "VARCHAR(200) DEFAULT ''", "icon": "VARCHAR(8) DEFAULT '🏦'", "logo_slug": "VARCHAR(80) DEFAULT ''", "logo_data": "TEXT DEFAULT ''", "partner_url": "VARCHAR(500) DEFAULT ''"},
}
# Старые статусы переносятся в новые, данные не теряются.
STATUS_MAP = {"Выполнил": "Завершен", "Выполнил ЦД": "Завершен", "Архив": "Завершен", "Получил (без ЦД)": "Ожидание выплаты", "Идёт в банк": "Ожидание выплаты", "Ждёт курьера": "В работе"}

settings.ensure_data_dir()
engine = create_async_engine(settings.database_url)
Session = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def init_db() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # Lightweight forward migration for databases created by the first version.
        if settings.database_url.startswith("sqlite"):
            existing = {row[1] for row in (await conn.execute(text("PRAGMA table_info(leads)"))).all()}
            for column, sql_type in {"offer_id": "INTEGER", "partner_reward": "FLOAT", "expense": "FLOAT DEFAULT 0"}.items():
                if column not in existing:
                    await conn.execute(text(f"ALTER TABLE leads ADD COLUMN {column} {sql_type}"))
            for table, cols in SQLITE_NEW_COLUMNS.items():
                have = {row[1] for row in (await conn.execute(text(f"PRAGMA table_info({table})"))).all()}
                for column, sql_type in cols.items():
                    if column not in have:
                        await conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {sql_type}"))
            for old, new in STATUS_MAP.items():
                await conn.execute(text("UPDATE leads SET status=:new WHERE status=:old"), {"new": new, "old": old})
            for table in ("offer_templates", "leads"):
                await conn.execute(text(f"UPDATE {table} SET platform='RKO Group' WHERE platform='RKP Group'"))


async def add_lead(owner_id: int, **values) -> Lead:
    async with Session() as session:
        lead = Lead(owner_id=owner_id, **values)
        session.add(lead)
        await session.commit(); await session.refresh(lead)
        return lead


async def get_lead(owner_id: int, lead_id: int) -> Lead | None:
    async with Session() as session:
        return await session.scalar(select(Lead).where(Lead.id == lead_id, Lead.owner_id == owner_id))


async def list_leads(owner_id: int, status: str | None = None, limit: int = 20) -> list[Lead]:
    async with Session() as session:
        q = select(Lead).where(Lead.owner_id == owner_id).order_by(Lead.due_at.is_(None), Lead.due_at, Lead.updated_at.desc()).limit(limit)
        if status: q = q.where(Lead.status == status)
        return list((await session.scalars(q)).all())

async def import_rko_offer(owner_id: int, external_uuid: str, values: dict):
    """Atomically register a new offer; preserve existing owner edits."""
    from uuid import UUID
    external_uuid = str(UUID(external_uuid))
    async with Session() as session:
        await session.execute(text("CREATE TABLE IF NOT EXISTS rko_imports (owner_id INTEGER NOT NULL, external_uuid VARCHAR(36) NOT NULL, offer_id INTEGER NOT NULL, PRIMARY KEY (owner_id, external_uuid))"))
        existing = await session.execute(text("SELECT offer_id FROM rko_imports WHERE owner_id=:owner AND external_uuid=:uuid"), {"owner": owner_id, "uuid": external_uuid})
        ident = existing.scalar_one_or_none()
        if ident is not None:
            return ident, False
        allowed = {"name", "lead_type", "target_action"}
        item = OfferTemplate(owner_id=owner_id, platform="RKO Group", active=False,
                             **{k:v for k,v in values.items() if k in allowed})
        session.add(item)
        await session.flush()
        await session.execute(text("INSERT INTO rko_imports (owner_id, external_uuid, offer_id) VALUES (:owner,:uuid,:offer)"), {"owner":owner_id,"uuid":external_uuid,"offer":item.id})
        ident = item.id
        await session.commit()
        return ident, True


async def add_offer(owner_id: int, **values) -> OfferTemplate:
    async with Session() as session:
        item = OfferTemplate(owner_id=owner_id, **values)
        session.add(item); await session.commit(); await session.refresh(item)
        return item

async def get_offer(owner_id: int, offer_id: int) -> OfferTemplate | None:
    async with Session() as session:
        return await session.scalar(select(OfferTemplate).where(OfferTemplate.id == offer_id, OfferTemplate.owner_id == owner_id))

async def update_offer(owner_id: int, offer_id: int, **values) -> OfferTemplate | None:
    async with Session() as session:
        item = await session.scalar(select(OfferTemplate).where(OfferTemplate.id == offer_id, OfferTemplate.owner_id == owner_id))
        if not item: return None
        for key, value in values.items(): setattr(item, key, value)
        await session.commit(); await session.refresh(item)
        return item

async def delete_offer(owner_id: int, offer_id: int) -> bool:
    async with Session() as session:
        item = await session.scalar(select(OfferTemplate).where(OfferTemplate.id == offer_id, OfferTemplate.owner_id == owner_id))
        if not item: return False
        await session.delete(item); await session.commit()
        return True

async def list_rko_drafts(owner_id: int):
    async with Session() as session:
        await session.execute(text("CREATE TABLE IF NOT EXISTS rko_imports (owner_id INTEGER NOT NULL, external_uuid VARCHAR(36) NOT NULL, offer_id INTEGER NOT NULL, PRIMARY KEY (owner_id, external_uuid))"))
        result = await session.execute(text("SELECT o.id, o.name, o.lead_type, r.external_uuid FROM offer_templates o JOIN rko_imports r ON r.offer_id=o.id AND r.owner_id=o.owner_id WHERE o.owner_id=:owner AND o.active=false ORDER BY o.id DESC"), {"owner": owner_id})
        return [dict(row) for row in result.mappings()]


async def list_offers(owner_id: int) -> list[OfferTemplate]:
    async with Session() as session:
        return list((await session.scalars(select(OfferTemplate).where(OfferTemplate.owner_id == owner_id, OfferTemplate.active.is_(True)).order_by(OfferTemplate.platform, OfferTemplate.name))).all())


async def update_lead(owner_id: int, lead_id: int, **values) -> Lead | None:
    async with Session() as session:
        lead = await session.scalar(select(Lead).where(Lead.id == lead_id, Lead.owner_id == owner_id))
        if not lead: return None
        for key, value in values.items(): setattr(lead, key, value)
        await session.commit(); await session.refresh(lead)
        return lead


async def add_reminder(owner_id: int, lead_id: int, message: str, remind_at: datetime) -> Reminder:
    async with Session() as session:
        item = Reminder(owner_id=owner_id, lead_id=lead_id, message=message, remind_at=remind_at)
        session.add(item); await session.commit(); await session.refresh(item)
        return item


async def pending_reminders() -> list[Reminder]:
    async with Session() as session:
        return list((await session.scalars(select(Reminder).where(Reminder.sent_at.is_(None)))).all())


async def mark_reminder_sent(reminder_id: int) -> None:
    async with Session() as session:
        item = await session.get(Reminder, reminder_id)
        if item: item.sent_at = datetime.utcnow(); await session.commit()


async def add_chat_message(owner_id: int, role: str, content: str) -> None:
    async with Session() as session:
        session.add(ConversationMessage(owner_id=owner_id, role=role, content=content[:4000]))
        await session.commit()


async def recent_chat(owner_id: int, limit: int = 12) -> list[ConversationMessage]:
    async with Session() as session:
        rows = list((await session.scalars(select(ConversationMessage).where(ConversationMessage.owner_id == owner_id).order_by(ConversationMessage.created_at.desc()).limit(limit))).all())
        return list(reversed(rows))


async def list_notes(owner_id: int) -> list[Note]:
    async with Session() as session:
        return list((await session.scalars(select(Note).where(Note.owner_id == owner_id).order_by(Note.created_at.desc()))).all())


async def add_note(owner_id: int, **values) -> Note:
    async with Session() as session:
        item = Note(owner_id=owner_id, **values)
        session.add(item); await session.commit(); await session.refresh(item)
        return item


async def update_note(owner_id: int, note_id: int, **values) -> Note | None:
    async with Session() as session:
        item = await session.scalar(select(Note).where(Note.id == note_id, Note.owner_id == owner_id))
        if not item: return None
        for key, value in values.items(): setattr(item, key, value)
        await session.commit(); await session.refresh(item)
        return item


async def delete_note(owner_id: int, note_id: int) -> bool:
    async with Session() as session:
        item = await session.scalar(select(Note).where(Note.id == note_id, Note.owner_id == owner_id))
        if not item: return False
        await session.delete(item); await session.commit()
        return True


async def delete_lead(owner_id: int, lead_id: int) -> bool:
    async with Session() as session:
        lead = await session.scalar(select(Lead).where(Lead.id == lead_id, Lead.owner_id == owner_id))
        if not lead:
            return False
        for r in (await session.scalars(select(Reminder).where(Reminder.lead_id == lead_id))).all():
            await session.delete(r)
        await session.delete(lead)
        await session.commit()
        return True


async def expire_due_leads(now: datetime) -> int:
    """Срок ЦД прошёл: убираем дату и переводим лид в «Ожидание выплаты»."""
    async with Session() as session:
        res = await session.execute(
            sa_update(Lead).where(Lead.status == "В работе", Lead.due_at.is_not(None), Lead.due_at <= now)
            .values(status="Ожидание выплаты", due_at=None)
        )
        await session.commit()
        return res.rowcount or 0
