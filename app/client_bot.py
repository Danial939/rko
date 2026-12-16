"""Public intake bot isolated from the owner's CRM dispatcher."""
import asyncio
import logging
import re
from types import SimpleNamespace
from urllib.parse import quote

from aiogram import Bot, Dispatcher, Router, F
from aiogram.filters import CommandStart
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, ChatJoinRequest, ChatMemberUpdated
from sqlalchemy import text, select
from .models import Lead, OfferTemplate

from . import database as db
from .config import settings
from .storefront_analytics import normalize_source
from . import channel_attribution

router = Router()
log = logging.getLogger(__name__)
BOT_USERNAME = "clientrkobot"
PRODUCTS = {"card": "Дебетовая карта", "creditcard": "Кредитная карта", "rko": "РКО", "business": "Регистрация бизнеса", "loan": "Заём", "other": "Другой продукт"}
_ready = False


def is_ready():
    return _ready


async def init_intake():
    await channel_attribution.init_channel()
    async with db.engine.begin() as conn:
        await conn.execute(text("""CREATE TABLE IF NOT EXISTS client_intake (
            telegram_id BIGINT PRIMARY KEY, username VARCHAR(80),
            display_name VARCHAR(200), source VARCHAR(64), interest VARCHAR(40),
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )"""))
        await conn.execute(text("""CREATE TABLE IF NOT EXISTS client_requests (
            request_id VARCHAR(128) PRIMARY KEY, owner_id BIGINT NOT NULL,
            telegram_id BIGINT NOT NULL, username VARCHAR(80), display_name VARCHAR(200),
            source VARCHAR(64), interest VARCHAR(40), offer_id INTEGER,
            product_name VARCHAR(250) NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )"""))
        await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_client_requests_owner_date ON client_requests (owner_id, created_at)"))
        columns = {row[1] for row in (await conn.execute(text("PRAGMA table_info(client_requests)"))).all()}
        for name, definition in {"status": "VARCHAR(20) NOT NULL DEFAULT 'new'",
                                 "lead_id": "INTEGER", "handled_at": "TIMESTAMP"}.items():
            if name not in columns:
                await conn.execute(text(f"ALTER TABLE client_requests ADD COLUMN {name} {definition}"))



def manager_keyboard(username):
    if not re.fullmatch(r"[A-Za-z0-9_]{5,32}", username or ""):
        raise ValueError("Invalid manager username")
    message = quote("Здравствуйте! Хотел бы узнать подробнее об условиях сотрудничества.")
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
        text="Написать менеджеру", url=f"https://t.me/{username}?text={message}")]])


async def published_offer(key):
    match = re.fullmatch(r"offer_([1-9][0-9]{0,11})", key)
    if not match or not settings.owner_telegram_id:
        return None
    from .storefront import rows
    ident = int(match.group(1))
    offer = await db.get_offer(settings.owner_telegram_id, ident)
    publication = (await rows(settings.owner_telegram_id)).get(ident)
    if not offer or not offer.active or not publication or not publication["published"] or publication["mode"] != "assisted":
        return None
    return SimpleNamespace(id=offer.id, name=publication.get("public_title") or offer.name)


def consent_keyboard(key, source):
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
        text="Отправить обращение", callback_data=f"intake:{key}:{source}")]])


async def offer_channel(message, source):
    try:
        url=await channel_attribution.subscription_url(settings.owner_telegram_id,source)
        if url:
            if settings.webapp_base.startswith("https://"):
                url=settings.webapp_base+"/go/channel/"+normalize_source(source)
            await message.answer("Подпишитесь на наш Telegram-канал, если хотите получать обновления и новые предложения. Подписка добровольная.",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Подать заявку в канал",url=url)]]))
    except Exception as exc:
        log.warning("Channel invitation unavailable: %s",type(exc).__name__)


@router.chat_join_request()
async def on_channel_request(event: ChatJoinRequest):
    if settings.owner_telegram_id and event.chat.type=="channel" and event.invite_link:
        await channel_attribution.record_join_request(settings.owner_telegram_id,event.chat.id,event.from_user.id,event.invite_link.invite_link)


@router.chat_member()
async def on_channel_member(event: ChatMemberUpdated):
    if not settings.owner_telegram_id or event.chat.type!="channel":
        return
    old,new=event.old_chat_member,event.new_chat_member
    if old.status in ("left","kicked") and new.status in ("member","administrator","creator"):
        await channel_attribution.record_joined(settings.owner_telegram_id,event.chat.id,new.user.id,
            event.invite_link.invite_link if event.invite_link else None)


@router.message(CommandStart(), F.chat.type == "private")
async def start(message: Message):
    source = (message.text or "").partition(" ")[2].strip()
    if source.startswith("offer_"):
        match = re.fullmatch(r"(offer_[1-9][0-9]{0,11})(?:_([a-z]{1,15}))?", source)
        key = match.group(1) if match else ""
        channel = normalize_source(match.group(2), "storefront") if match else "storefront"
        offer = await published_offer(key)
        if not offer:
            await message.answer("Это предложение больше недоступно. Нажмите /start, чтобы выбрать другой продукт.")
            return
        await message.answer(f"Вы выбрали: {offer.name}.\n\n"
            "Если отправите обращение, менеджер получит ваш Telegram-контакт и выбранный продукт. "
            "Оформление не происходит автоматически, а условия уточняются до принятия решения.",
            reply_markup=consent_keyboard(key, channel))
        await offer_channel(message,channel)
        return
    source = normalize_source(source)
    await message.answer(
        "Здравствуйте! Выберите интересующий банковский продукт. При выборе мы сохраним ваш Telegram-контакт и интерес, "
        "чтобы менеджер мог ответить на обращение. Мы не являемся банком; условия определяет поставщик продукта.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=label, callback_data=f"intake:{key}:{source}")]
            for key, label in PRODUCTS.items()
        ]))
    await offer_channel(message,source)


async def record_request(callback, owner_id, key, source, offer_id, product_name):
    user = callback.from_user
    values = dict(request_id=callback.id, owner=owner_id, uid=user.id, username=(user.username or "")[:80],
                  name=user.full_name[:200], source=source, interest=key, offer_id=offer_id, product=product_name[:250])
    async with db.engine.begin() as conn:
        # Keep each genuine request, but suppress repeated clicks on the same product for 60 seconds.
        result = await conn.execute(text("""INSERT INTO client_requests
            (request_id, owner_id, telegram_id, username, display_name, source, interest, offer_id, product_name)
            SELECT :request_id, :owner, :uid, :username, :name, :source, :interest, :offer_id, :product
            WHERE NOT EXISTS (SELECT 1 FROM client_requests WHERE owner_id=:owner AND telegram_id=:uid
                AND interest=:interest AND created_at >= datetime('now','-60 seconds'))
            ON CONFLICT(request_id) DO NOTHING"""), values)
        if result.rowcount != 1:
            return False
        await conn.execute(text("""INSERT INTO client_intake
            (telegram_id, username, display_name, source, interest)
            VALUES (:uid, :username, :name, :source, :interest)
            ON CONFLICT (telegram_id) DO UPDATE SET username=excluded.username,
            display_name=excluded.display_name, interest=excluded.interest,
            updated_at=CURRENT_TIMESTAMP"""), values)
    return True


@router.callback_query(F.data.startswith("intake:"))
async def intake(callback: CallbackQuery, owner_bot: Bot, owner_id: int, manager_username: str):
    if not callback.message or callback.message.chat.type != "private":
        await callback.answer()
        return
    parts = (callback.data or "").split(":", 2)
    if len(parts) != 3 or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", parts[2]):
        await callback.answer("Некорректный выбор")
        return
    _, key, source = parts
    source = normalize_source(source, "storefront" if key.startswith("offer_") else "direct")
    offer = await published_offer(key) if key.startswith("offer_") else None
    if key in PRODUCTS:
        product, offer_id = PRODUCTS[key], None
    elif offer:
        product, offer_id, source = offer.name, offer.id, normalize_source(source, "storefront")
    else:
        await callback.answer("Предложение недоступно", show_alert=True)
        return
    try:
        created = await record_request(callback, owner_id, key, source, offer_id, product)
    except Exception:
        log.exception("Client intake database write failed")
        await callback.answer("Не удалось сохранить обращение. Попробуйте ещё раз.", show_alert=True)
        return
    await callback.answer("Обращение принято" if created else "Обращение уже принято")
    await callback.message.answer("Спасибо! Теперь можно обсудить условия с менеджером.",
        reply_markup=manager_keyboard(manager_username))
    if created:
        try:
            user = callback.from_user
            await owner_bot.send_message(owner_id,
                f"Новое обращение\nИмя: {user.full_name}\nTelegram: @{user.username or 'не указан'}\n"
                f"ID: {user.id}\nПродукт: {product}\nИсточник: {source}", parse_mode=None)
        except Exception:
            log.exception("Intake saved; owner notification failed")


async def list_requests(owner):
    async with db.Session() as session:
        result = await session.execute(text("""SELECT request_id, telegram_id, username, display_name, source,
            product_name, offer_id, created_at, status, lead_id, handled_at FROM client_requests WHERE owner_id=:owner
            ORDER BY created_at DESC, request_id DESC LIMIT 100"""), {"owner": owner})
        return [dict(row) for row in result.mappings()]


async def update_request(owner, request_id, status):
    if status not in {"new", "contacted", "closed"}:
        raise ValueError("Недопустимый статус")
    async with db.engine.begin() as conn:
        result = await conn.execute(text("""UPDATE client_requests
            SET status=:status, handled_at=CURRENT_TIMESTAMP
            WHERE owner_id=:owner AND request_id=:rid AND lead_id IS NULL"""),
            {"owner": owner, "rid": request_id, "status": status})
        return result.rowcount == 1


async def convert_request(owner, request_id, offer_id):
    """Serialize writes in SQLite, reuse existing linked leads and never overwrite CRM records."""
    async with db.Session() as session:
        params = {"owner": owner, "rid": request_id}
        # Acquire the SQLite write lock before reading, so concurrent conversions cannot race.
        locked = await session.execute(text("""UPDATE client_requests SET status=status
            WHERE owner_id=:owner AND request_id=:rid"""), params)
        if locked.rowcount != 1:
            raise ValueError("Обращение не найдено")
        row = (await session.execute(text("""SELECT * FROM client_requests
            WHERE owner_id=:owner AND request_id=:rid"""), params)).mappings().one()
        if row["lead_id"]:
            existing = await session.scalar(select(Lead).where(Lead.id == row["lead_id"], Lead.owner_id == owner))
            if existing is None:
                raise ValueError("Связанный лид удалён. Создайте новый лид вручную.")
            await session.commit()
            return existing, False
        if row["status"] == "closed":
            raise ValueError("Сначала откройте обращение снова")
        chosen = int(offer_id or row["offer_id"] or 0)
        if row["offer_id"] and chosen != row["offer_id"]:
            raise ValueError("Обращение относится к другому предложению")
        offer = await session.scalar(select(OfferTemplate).where(OfferTemplate.id == chosen,
            OfferTemplate.owner_id == owner, OfferTemplate.active.is_(True)))
        if not offer:
            raise ValueError("Выберите действующий оффер")
        linked_ids = (await session.execute(text("""SELECT lead_id FROM client_requests
            WHERE owner_id=:owner AND telegram_id=:tg AND lead_id IS NOT NULL"""),
            {"owner": owner, "tg": row["telegram_id"]})).scalars().all()
        existing = await session.scalar(select(Lead).where(Lead.owner_id == owner,
            Lead.offer_id == chosen, Lead.id.in_(linked_ids)).order_by(Lead.id).limit(1))
        created = existing is None
        if created:
            existing = Lead(owner_id=owner, offer_id=offer.id, platform=offer.platform,
                lead_type=offer.lead_type, offer=offer.name, url=offer.referral_url or "",
                partner_url=offer.partner_url or "", full_name=(row["display_name"] or "")[:160],
                tg_username=(row["username"] or "")[:80], source=(row["source"] or "")[:80],
                payout=offer.client_payout, partner_reward=offer.partner_reward,
                target_action=offer.target_action or "", status="В работе",
                notes="Обращение из клиентского бота. Telegram ID: " + str(row["telegram_id"]))
            session.add(existing)
            await session.flush()
        await session.execute(text("""UPDATE client_requests SET status='converted',
            lead_id=:lead, handled_at=CURRENT_TIMESTAMP WHERE owner_id=:owner AND request_id=:rid"""),
            {**params, "lead": existing.id})
        await session.commit()
        return existing, created


async def resolve_manager_username(owner_bot, owner_id, configured=""):
    """Use the explicitly configured contact, or verify the owner's existing private chat.

    Never guess a handle from a repository, another bot or a display name.
    """
    if configured:
        username = configured.strip().lstrip("@")
        manager_keyboard(username)
        return username
    try:
        chat = await owner_bot.get_chat(owner_id)
    except Exception as exc:
        log.warning("Manager contact lookup failed: %s", type(exc).__name__)
        return ""
    if chat.id != owner_id or chat.type != "private":
        return ""
    username = chat.username or ""
    if not re.fullmatch(r"[A-Za-z0-9_]{5,32}", username):
        return ""
    return username


async def run_client_bot(owner_bot):
    """A public-bot failure never interrupts the main CRM polling loop."""
    global _ready
    if not settings.client_bot_token or not settings.owner_telegram_id:
        log.warning("Client bot disabled: missing configuration")
        return
    if settings.client_bot_token == settings.bot_token:
        log.error("Client bot disabled: tokens must differ")
        return
    try:
        manager_username = await resolve_manager_username(owner_bot, settings.owner_telegram_id, settings.manager_username)
    except ValueError:
        log.error("Client bot disabled: invalid manager username")
        return
    if not manager_username:
        log.warning("Client bot disabled: owner's private chat has no verified public username")
        return
    client = None
    try:
        client = Bot(settings.client_bot_token)
        identity = await client.get_me()
        if (identity.username or "").lower() != BOT_USERNAME:
            log.error("Client bot disabled: unexpected bot identity")
            return
        if (await client.get_webhook_info()).url:
            log.error("Client bot disabled: an existing webhook is configured")
            return
        dispatcher = Dispatcher(owner_bot=owner_bot, owner_id=settings.owner_telegram_id,
                                manager_username=manager_username)
        dispatcher.include_router(router)
        _ready = True
        log.info("Client intake ready: @%s", BOT_USERNAME)
        await dispatcher.start_polling(client, allowed_updates=dispatcher.resolve_used_update_types(), handle_signals=False, handle_as_tasks=False, close_bot_session=False)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        # Never log credentials from Telegram or HTTP exceptions.
        log.error("Client bot stopped: %s", type(exc).__name__)
    finally:
        _ready = False
        if client:
            await client.session.close()
