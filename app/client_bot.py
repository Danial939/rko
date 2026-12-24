"""Public intake bot isolated from the owner's CRM dispatcher."""
import asyncio
import logging
import re
import hashlib
import json
from html import escape
from types import SimpleNamespace
from urllib.parse import quote

from aiogram import Bot, Dispatcher, Router, F
from aiogram.filters import CommandStart
from aiogram.exceptions import TelegramNetworkError, TelegramServerError, TelegramRetryAfter, TelegramConflictError
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from sqlalchemy import text, select
from .models import Lead, OfferTemplate

from . import database as db
from .config import settings
from .storefront_analytics import normalize_source, source_label, SOURCES
from .lead_magnets import SCREENS, GUIDE_INTERESTS

router = Router()
log = logging.getLogger(__name__)
BOT_USERNAME = "clientrkobot"
PRODUCTS = {"card": "Дебетовая карта", "creditcard": "Кредитная карта", "rko": "РКО", "business": "Регистрация бизнеса", "loan": "Заём", "other": "Другой продукт"}
_ready = False
TRANSIENT_TELEGRAM = (TelegramNetworkError, TelegramServerError, TelegramRetryAfter, TelegramConflictError)


def is_ready():
    return _ready


async def init_intake():
    async with db.engine.begin() as conn:
        await conn.execute(text("""CREATE TABLE IF NOT EXISTS client_intake (
            telegram_id BIGINT PRIMARY KEY, username VARCHAR(80),
            display_name VARCHAR(200), source VARCHAR(64), interest VARCHAR(40),
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )"""))
        await conn.execute(text("""CREATE TABLE IF NOT EXISTS client_pending_selection (
            telegram_id BIGINT PRIMARY KEY, offer_key TEXT NOT NULL, source TEXT NOT NULL,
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
                                 "lead_id": "INTEGER", "handled_at": "TIMESTAMP",
                                 "confirmation": "TEXT NOT NULL DEFAULT ''", "terms_digest": "TEXT NOT NULL DEFAULT ''"}.items():
            if name not in columns:
                await conn.execute(text(f"ALTER TABLE client_requests ADD COLUMN {name} {definition}"))



ACCOUNT_LABELS={
    "no_active_account":"Нет действующего счёта в банке",
    "no_active_card":"Нет действующей карты банка",
    "never_account":"Ранее не открывали счёт в банке",
    "never_card":"Ранее не оформляли карту банка",
}

def offer_requirements(check,loan):
    facts=[]
    if check.get("new_customer")=="required":
        facts.append("Новый клиент компании")
    if check.get("account_rule") in ACCOUNT_LABELS:
        facts.append(ACCOUNT_LABELS[check["account_rule"]])
    if loan:
        if check.get("min_amount"):
            facts.append("Заём от "+format(check["min_amount"],",").replace(","," ")+" ₽")
        if check.get("min_days"):
            facts.append("Срок займа от "+str(check["min_days"])+(" дня" if check["min_days"]%10==1 and check["min_days"]%100!=11 else " дней"))
    for key in ("borrower","offer_notes"):
        if check.get(key): facts.append(check[key])
    return facts

def confirmation_text(offer):
    facts=offer_requirements(offer.check,offer.loan)
    return ("Я ознакомился с требованиями "
            +("и подтверждаю, что соответствую им по имеющейся у меня информации. " if facts else
              "и понимаю, что индивидуальные условия ещё нужно уточнить. ")
            +"Готов обсудить оформление.")

def manager_message(product="",offer=None):
    if offer:
        return ("Здравствуйте! Интересует продукт «"+offer.name+"».\n\n"+
                confirmation_text(offer)+"\n\nПодскажите, пожалуйста, следующий шаг.")
    if product:
        return "Здравствуйте! Интересует «"+product+"». Хочу уточнить требования и условия сотрудничества."
    return "Здравствуйте! Хочу подобрать финансовый продукт и узнать условия сотрудничества."

def manager_keyboard(username, product="", offer=None):
    if not re.fullmatch(r"[A-Za-z0-9_]{5,32}", username or ""):
        raise ValueError("Invalid manager username")
    message = quote(manager_message(product,offer),safe="")
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
        text="Написать менеджеру", url=f"https://t.me/{username}?text={message}")]])

async def published_offer(key):
    match = re.fullmatch(r"offer_([1-9][0-9]{0,11})", key)
    if not match or not settings.owner_telegram_id:
        return None
    from .storefront import rows,card_fields,effective_client_link
    from . import storefront_loan
    ident = int(match.group(1))
    offer = await db.get_offer(settings.owner_telegram_id, ident)
    publication = (await rows(settings.owner_telegram_id)).get(ident)
    if not offer or not offer.active or not publication or not publication["published"] or publication["mode"] not in ("assisted","direct"):
        return None
    if publication["mode"]=="direct" and not effective_client_link(offer,publication):
        return None
    loan=storefront_loan.is_loan(offer.lead_type,offer.name)
    if loan and storefront_loan.participation_conflict(storefront_loan.merge_explicit_crm_minima(storefront_loan.stored(publication),getattr(offer,"target_action",""))):
        return None
    fields=card_fields(publication)
    from .storefront_ai import visible_benefits
    fields["benefits"]=visible_benefits(fields["benefits"])
    result=SimpleNamespace(id=offer.id,name=fields["public_title"] or offer.name,
        provider=fields["provider"],description=publication.get("description",""),
        benefits=fields["benefits"],conditions=fields["conditions"],loan=loan,
        check=storefront_loan.participation_public(publication,loan,getattr(offer,"target_action","")))
    # Bind the confirmation to the exact current public terms. A stale button
    # requires re-reading the changed offer rather than registering agreement.
    snapshot={k:v for k,v in vars(result).items()}
    result.digest=hashlib.sha256(json.dumps(snapshot,ensure_ascii=False,sort_keys=True).encode()).hexdigest()[:12]
    return result

def consent_keyboard(key, source, offer=None):
    suffix=":"+offer.digest if offer else ""
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
        text="Подтверждаю требования · отправить" if offer else "Отправить обращение",
        callback_data=f"intake:{key}:{source}{suffix}")]])

INTRO = (
    "<b>Bondarev Finance</b>\n"
    "Персональное сопровождение финансовых продуктов\n\n"
    "Помогу разобраться в предложении, проверить требования и выбрать понятный порядок оформления.\n\n"
    "<b>Как работаем</b>\n"
    "1. Выбираете продукт и изучаете условия.\n"
    "2. Подтверждаете требования и отправляете обращение.\n"
    "3. Менеджер согласовывает следующий шаг и условия сотрудничества.\n\n"
    "<b>Что получает клиент</b>\n"
    "• Понятные условия до оформления.\n"
    "• Сопровождение без лишней переписки.\n"
    "• Информация о возможном вознаграждении, если оно предусмотрено конкретным предложением. Сумма и порядок согласуются заранее.\n\n"
    "Мы не банк и не МФО. Одобрение и условия договора определяет поставщик; вознаграждение не гарантировано."
)

async def show_offer(message,offer,key,source):
    # The site already explains the product. Keep Telegram confirmation focused
    # on the product, eligibility and material terms (also for direct bot links).
    intro="<b>"+escape(offer.name)+"</b>"
    sections=[]
    facts=offer_requirements(offer.check,offer.loan)
    if facts: sections.append("Требования к заявке\n• "+"\n• ".join(facts))
    if offer.conditions: sections.append("Условия и ограничения\n"+offer.conditions)
    if offer.loan:
        sections.append("Указанные сумма и срок — требования к заявке, не тариф МФО. Заём необходимо вернуть с учётом всех расходов.")
    consent="Подтвердите требования, чтобы отправить обращение и Telegram-контакт менеджеру. Это не заявка на заём." if offer.loan else "Подтвердите требования, чтобы отправить обращение и Telegram-контакт менеджеру."
    keyboard=consent_keyboard(key,source,offer)
    content="\n\n".join(sections)
    compact=intro+"\n\n"+(escape(content)+"\n\n" if content else "")+escape(consent)
    if len(compact.encode("utf-16-le"))//2<=3900:
        await message.answer(compact,parse_mode="HTML",reply_markup=keyboard)
        return
    await message.answer(intro,parse_mode="HTML")
    for start in range(0,len(content),1700):
        await message.answer(content[start:start+1700],parse_mode=None)
    await message.answer(consent,parse_mode=None,reply_markup=keyboard)

def guide_keyboard(page, source):
    _, navigation, request_key = SCREENS[page]
    buttons = []
    if request_key:
        buttons.append([InlineKeyboardButton(text="Обсудить с менеджером · отправить контакт",
            callback_data=f"intake:{request_key}:{source}")])
    buttons.extend([[InlineKeyboardButton(text=label,callback_data=f"guide:{target}:{source}")]
                    for label,target in navigation])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


async def show_guide(message, page, source):
    await message.answer(SCREENS[page][0], parse_mode=None,
                         reply_markup=guide_keyboard(page,source))


@router.callback_query(F.data.startswith("guide:"))
async def guide_navigation(callback: CallbackQuery):
    if not callback.message or callback.message.chat.type != "private":
        await callback.answer()
        return
    parts = (callback.data or "").split(":")
    if len(parts)!=3 or parts[1] not in SCREENS or (parts[2] not in SOURCES and not (parts[2].startswith("web_") and parts[2][4:] in SOURCES)):
        await callback.answer("Откройте гайд снова через /start guide",show_alert=True)
        return
    await callback.answer()
    await show_guide(callback.message,parts[1],parts[2])


@router.message(CommandStart(), F.chat.type == "private")
async def start(message: Message):
    source = (message.text or "").partition(" ")[2].strip()
    if source == "guide" or source.startswith("guide_"):
        channel = normalize_source(source[6:] if source.startswith("guide_") else "")
        await show_guide(message,"home",channel)
        return
    if source.startswith("offer_"):
        match = re.fullmatch(r"(offer_[1-9][0-9]{0,11})(?:_([a-z]{1,15}))?", source)
        key = match.group(1) if match else ""
        channel = normalize_source(match.group(2), "storefront") if match else "storefront"
        offer = await published_offer(key)
        if not offer:
            await message.answer("Это предложение больше недоступно. Нажмите /start, чтобы выбрать другой продукт.")
            return
        if settings.subscription_gate_enabled:
            await remember_selection(message.from_user.id,key,channel)
        await show_offer(message,offer,key,channel)
        return
    if settings.subscription_gate_enabled and source in ("","resume"):
        pending = await pending_selection(message.from_user.id)
        if pending:
            key,channel = pending
            offer = await published_offer(key)
            if offer:
                await show_offer(message,offer,key,channel)
                return
            await clear_selection(message.from_user.id,key)
    web_source = source.startswith("web_")
    source = normalize_source(source[4:] if web_source else source)
    if web_source: source = "web_"+source
    await message.answer(
        INTRO+"\n\nВыберите интересующий продукт. При выборе мы сохраним ваш Telegram-контакт и интерес, чтобы менеджер мог ответить. Бесплатные гайды можно читать без отправки обращения.",
        parse_mode="HTML",reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=label, callback_data=f"intake:{key}:{source}")]
            for key, label in PRODUCTS.items()
        ]+[[InlineKeyboardButton(text="Бесплатные гайды",callback_data=f"guide:home:{source}")]]))

async def remember_selection(uid, key, source):
    async with db.engine.begin() as conn:
        await conn.execute(text("""INSERT INTO client_pending_selection (telegram_id,offer_key,source)
            VALUES (:uid,:key,:source) ON CONFLICT(telegram_id) DO UPDATE SET
            offer_key=excluded.offer_key,source=excluded.source,updated_at=CURRENT_TIMESTAMP"""),
            dict(uid=uid,key=key,source=source))


async def pending_selection(uid):
    async with db.Session() as session:
        return (await session.execute(text("""SELECT offer_key,source FROM client_pending_selection
            WHERE telegram_id=:uid AND updated_at>=datetime('now','-7 days')"""),dict(uid=uid))).first()


async def clear_selection(uid, key):
    async with db.engine.begin() as conn:
        await conn.execute(text("DELETE FROM client_pending_selection WHERE telegram_id=:uid AND offer_key=:key"),
                           dict(uid=uid,key=key))


def gate_configuration_valid():
    return (re.fullmatch(r"https://t\.me/\+[A-Za-z0-9_-]+",settings.storefront_bridge_invite)
            and all(re.fullmatch(r"(?:@[A-Za-z0-9_]{5,32}|-100[0-9]{5,15})",chat) for chat in
                    (settings.storefront_bridge_chat,settings.main_subscription_chat))
            and re.fullmatch(r"@[A-Za-z0-9_]{5,32}",settings.main_subscription_username)
            and settings.storefront_bridge_chat.lower()!=settings.main_subscription_chat.lower())


def subscription_chat_id(chat):
    return int(chat) if chat.startswith("-100") else chat


async def subscription_admin(bot, chat):
    member = await bot.get_chat_member(subscription_chat_id(chat), bot.id)
    return member.status in ("administrator","creator")


def subscribed(member):
    return member.status in ("member","administrator","creator") or (
        member.status=="restricted" and getattr(member,"is_member",False) is True)


async def subscription_step(bot, uid, from_storefront):
    """Fail closed on any Telegram/configuration error; never assume membership."""
    if not gate_configuration_valid():
        return "error"
    try:
        chats = [(settings.storefront_bridge_chat,"bridge")] if from_storefront else []
        chats.append((settings.main_subscription_chat,"main"))
        for chat, step in chats:
            if not await subscription_admin(bot,chat):
                log.warning("Subscription check unavailable: bot is not admin (%s)",step)
                return "error"
            if not subscribed(await bot.get_chat_member(subscription_chat_id(chat),uid)):
                return step
        return "verified"
    except Exception as exc:
        log.warning("Subscription check unavailable: %s",type(exc).__name__)
        return "error"


# Resolved at startup from Telegram's current channel metadata; never log invites.
_main_subscription_url = None


def main_subscription_button(from_storefront=False):
    if settings.main_subscription_invite not in (settings.storefront_bridge_invite,settings.bridge_to_main_invite) and settings.main_subscription_invite and re.fullmatch(r"https://t\.me/\+[A-Za-z0-9_-]+",settings.main_subscription_invite):
        return InlineKeyboardButton(text="Подписаться на основной канал",url=settings.main_subscription_invite)
    if _main_subscription_url and _main_subscription_url not in (settings.storefront_bridge_invite,settings.bridge_to_main_invite):
        return InlineKeyboardButton(text="Подписаться на основной канал",url=_main_subscription_url)
    if _main_subscription_url is None and re.fullmatch(r"@[A-Za-z0-9_]{5,32}",settings.main_subscription_username):
        return InlineKeyboardButton(text="Подписаться на основной канал",url="https://t.me/"+settings.main_subscription_username.lstrip("@"))
    # A private channel without an available invitation can still be reached
    # using the main-channel link in the public bridge, never its dedicated invite.
    if from_storefront and re.fullmatch(r"https://t\.me/\+[A-Za-z0-9_-]+",settings.storefront_bridge_invite):
        return InlineKeyboardButton(text="Основной канал — ссылка в переходнике",url=settings.storefront_bridge_invite)
    if re.fullmatch(r"@[A-Za-z0-9_]{5,32}",settings.storefront_bridge_chat):
        return InlineKeyboardButton(text="Основной канал — ссылка в переходнике",url="https://t.me/"+settings.storefront_bridge_chat.lstrip("@"))
    return None


async def resolve_main_subscription_url(bot):
    global _main_subscription_url
    try:
        chat=await bot.get_chat(subscription_chat_id(settings.main_subscription_chat))
        username=getattr(chat,"username",None)
        invite=getattr(chat,"invite_link",None)
        if username and re.fullmatch(r"[A-Za-z0-9_]{5,32}",username):
            _main_subscription_url="https://t.me/"+username
        elif invite and re.fullmatch(r"https://t\.me/\+[A-Za-z0-9_-]+",invite) and invite not in (settings.storefront_bridge_invite,settings.bridge_to_main_invite):
            _main_subscription_url=invite
        else:
            _main_subscription_url=""
        log.info("Main subscription channel resolved: id=%s public=%s subscription_link=%s",
                 chat.id,bool(username),bool(_main_subscription_url or settings.main_subscription_invite))
    except Exception as exc:
        _main_subscription_url=""
        log.warning("Main subscription link lookup failed: %s",type(exc).__name__)


async def show_subscription_step(callback, step, from_storefront):
    # The second invite belongs to the bridge post, not the bot:
    # opening it here would misattribute joins to the bridge.
    if from_storefront and settings.bridge_to_main_invite:
        buttons=[]
        if step=="main" and re.fullmatch(r"@[A-Za-z0-9_]{5,32}",settings.storefront_bridge_chat):
            buttons.append([InlineKeyboardButton(text="Открыть канал-переходник",url="https://t.me/"+settings.storefront_bridge_chat.lstrip("@"))])
        elif re.fullmatch(r"https://t\.me/\+[A-Za-z0-9_-]+",settings.storefront_bridge_invite):
            buttons.append([InlineKeyboardButton(text="Вступить в канал-переходник",url=settings.storefront_bridge_invite)])
        if step=="main":
            message="Шаг 2 из 2. Откройте канал-переходник, найдите ссылку на основной канал и подпишитесь. Вернитесь в бот и нажмите «Проверить подписку»."
        else:
            message="1. Вступите в канал-переходник по кнопке ниже.\n2. Внутри канала откройте ссылку на основной канал и подпишитесь.\n3. Вернитесь сюда и нажмите «Проверить подписку»."
            if step=="error":
                message+="\n\nTelegram пока не подтвердил подписку. Ваш продукт сохранён; попробуйте проверить ещё раз чуть позже."
        buttons.append([InlineKeyboardButton(text="Проверить подписку",callback_data=callback.data)])
        await callback.answer()
        await callback.message.answer(message,parse_mode=None,reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
        return
    buttons=[]
    if from_storefront and step in ("bridge","error"):
        if re.fullmatch(r"https://t\.me/\+[A-Za-z0-9_-]+",settings.storefront_bridge_invite):
            buttons.append([InlineKeyboardButton(text="Вступить в канал-переходник",url=settings.storefront_bridge_invite)])
    if step in ("main","error"):
        main=main_subscription_button(from_storefront)
        if main and not any(row[0].url==main.url for row in buttons):
            buttons.append([main])
    if step=="bridge":
        message="Шаг 1 из 2. Вступите в канал-переходник, затем вернитесь в бот и нажмите «Проверить подписку»."
    elif step=="main":
        message="Подпишитесь на основной канал, затем вернитесь в бот и нажмите «Проверить подписку». Ссылку на него также можно найти в канале-переходнике."
    else:
        message=("Для связи с менеджером необходима подписка на канал-переходник и основной канал. " if from_storefront else
                 "Для связи с менеджером необходима подписка на основной канал. ")
        message+="Откройте каналы по кнопкам ниже, подпишитесь и вернитесь сюда. Ссылку на основной канал также можно найти в переходнике. Сейчас Telegram не подтвердил подписку; попробуйте проверить её ещё раз чуть позже. Ваш продукт сохранён."
    buttons.append([InlineKeyboardButton(text="Проверить подписку",callback_data=callback.data)])
    await callback.answer()
    await callback.message.answer(message,parse_mode=None,reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))


@router.message(F.chat.type == "private", F.forward_origin)
async def channel_identity(message: Message):
    """Owner-only helper: forward a channel post to discover its numeric chat ID."""
    if not settings.owner_telegram_id or message.from_user.id != settings.owner_telegram_id:
        return
    origin=message.forward_origin
    chat=getattr(origin,"chat",None)
    if getattr(chat,"type",None) not in ("channel","supergroup"):
        await message.answer("Перешлите сообщение из нужного канала, не копируя текст.")
        return
    await message.answer(f"Chat ID: {chat.id}",parse_mode=None)


async def record_request(callback, owner_id, key, source, offer_id, product_name, confirmation="", terms_digest=""):
    user = callback.from_user
    values = dict(request_id=callback.id, owner=owner_id, uid=user.id, username=(user.username or "")[:80],
                  name=user.full_name[:200], source=source, interest=key, offer_id=offer_id, product=product_name[:250],
                  confirmation=confirmation, terms_digest=terms_digest)
    async with db.engine.begin() as conn:
        # Keep each genuine request, but suppress repeated clicks on the same product for 60 seconds.
        result = await conn.execute(text("""INSERT INTO client_requests
            (request_id, owner_id, telegram_id, username, display_name, source, interest, offer_id, product_name, confirmation, terms_digest)
            SELECT :request_id, :owner, :uid, :username, :name, :source, :interest, :offer_id, :product, :confirmation, :terms_digest
            WHERE NOT EXISTS (SELECT 1 FROM client_requests WHERE owner_id=:owner AND telegram_id=:uid
                AND interest=:interest AND terms_digest=:terms_digest AND created_at >= datetime('now','-60 seconds'))
            ON CONFLICT(request_id) DO NOTHING"""), values)
        if result.rowcount != 1:
            return False
        await conn.execute(text("""INSERT INTO client_intake
            (telegram_id, username, display_name, source, interest)
            VALUES (:uid, :username, :name, :source, :interest)
            ON CONFLICT (telegram_id) DO UPDATE SET username=excluded.username,
            display_name=excluded.display_name, source=excluded.source, interest=excluded.interest,
            updated_at=CURRENT_TIMESTAMP"""), values)
    return True


@router.callback_query(F.data.startswith("intake:"))
async def intake(callback: CallbackQuery, owner_bot: Bot, owner_id: int, manager_username: str):
    if not callback.message or callback.message.chat.type != "private":
        await callback.answer()
        return
    parts = (callback.data or "").split(":", 3)
    if len(parts) not in (3,4) or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", parts[2]):
        await callback.answer("Некорректный выбор")
        return
    _, key, source = parts[:3]
    digest=parts[3] if len(parts)==4 else ""
    from_storefront = key.startswith("offer_") or source.startswith("web_") or source=="storefront"
    source = normalize_source(source[4:] if source.startswith("web_") else source, "storefront" if key.startswith("offer_") else "direct")
    offer = await published_offer(key) if key.startswith("offer_") else None
    if key in PRODUCTS:
        product, offer_id = PRODUCTS[key], None
    elif key in GUIDE_INTERESTS:
        product, offer_id = GUIDE_INTERESTS[key], None
    elif offer:
        if digest!=offer.digest:
            await callback.answer("Условия обновились. Ознакомьтесь с ними ещё раз.")
            await show_offer(callback.message,offer,key,source)
            return
        product, offer_id, source = offer.name, offer.id, normalize_source(source, "storefront")
    else:
        await callback.answer("Предложение недоступно", show_alert=True)
        return
    if settings.subscription_gate_enabled:
        step = await subscription_step(callback.bot,callback.from_user.id,from_storefront)
        if step != "verified":
            await show_subscription_step(callback,step,from_storefront)
            return
    confirmation=confirmation_text(offer) if offer else ("Запрошена консультация из бесплатного гайда; не заявка на банковский продукт." if key in GUIDE_INTERESTS else "")
    try:
        created = await record_request(callback, owner_id, key, source, offer_id, product,confirmation,digest if offer else "")
        if created and offer_id:
            try:
                await convert_request(owner_id, callback.id, offer_id)
            except Exception:
                log.exception("Intake saved; automatic CRM conversion failed")
    except Exception:
        log.exception("Client intake database write failed")
        await callback.answer("Не удалось сохранить обращение. Попробуйте ещё раз.", show_alert=True)
        return
    if settings.subscription_gate_enabled and offer:
        try:
            await clear_selection(callback.from_user.id,key)
        except Exception as exc:
            log.warning("Could not clear pending selection: %s",type(exc).__name__)
    await callback.answer("Обращение принято" if created else "Обращение уже принято")
    await callback.message.answer("Обращение принято. Напишите менеджеру — сообщение уже подготовлено.",
        parse_mode=None,reply_markup=manager_keyboard(manager_username,product,offer))
    if created:
        try:
            user = callback.from_user
            await owner_bot.send_message(owner_id,
                f"Новое обращение\nИмя: {user.full_name}\nTelegram: @{user.username or 'не указан'}\n"
                f"ID: {user.id}\nПродукт: {product}\nИсточник: {source_label(source)}\n"
                +("Подтверждение клиента: "+confirmation+"\nТребования к заявке: "+"; ".join(offer_requirements({k:v for k,v in offer.check.items() if k not in ("borrower","offer_notes")},offer.loan)) if offer and confirmation else ("Комментарий: "+confirmation if confirmation else "Требования: необходимо уточнить")), parse_mode=None)
        except Exception:
            log.exception("Intake saved; owner notification failed")


async def list_requests(owner):
    async with db.Session() as session:
        result = await session.execute(text("""SELECT request_id, telegram_id, username, display_name, source, interest,
            product_name, offer_id, created_at, status, lead_id, handled_at, confirmation FROM client_requests WHERE owner_id=:owner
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
        if row["interest"] == "guide_partner":
            raise ValueError("Запрос на партнёрство не является заявкой клиента на финансовый продукт")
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
                notes="Обращение из клиентского бота. Telegram ID: " + str(row["telegram_id"])
                    + ("\nПодтверждение клиента: "+row["confirmation"] if row["confirmation"] else ""))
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
    except TRANSIENT_TELEGRAM:
        raise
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
    dispatcher = None
    delay = 2
    while True:
        client = None
        retry_delay = delay
        try:
            manager_username = await resolve_manager_username(owner_bot, settings.owner_telegram_id, settings.manager_username)
            if not manager_username:
                log.warning("Client bot disabled: owner's private chat has no verified public username")
                return
            client = Bot(settings.client_bot_token)
            identity = await client.get_me()
            if (identity.username or "").lower() != BOT_USERNAME:
                log.error("Client bot disabled: unexpected bot identity")
                return
            if (await client.get_webhook_info()).url:
                log.error("Client bot disabled: an existing webhook is configured")
                return
            if dispatcher is None:
                dispatcher = Dispatcher(owner_bot=owner_bot, owner_id=settings.owner_telegram_id,
                                        manager_username=manager_username)
                dispatcher.include_router(router)
            else:
                dispatcher["manager_username"] = manager_username
            if settings.subscription_gate_enabled:
                if not gate_configuration_valid():
                    log.warning("Subscription gate configuration invalid")
                else:
                    for label,chat in (("bridge",settings.storefront_bridge_chat),("main",settings.main_subscription_chat)):
                        try:
                            log.info("Subscription gate admin readiness: %s=%s",label,await subscription_admin(client,chat))
                        except Exception as exc:
                            # Whitelist reason labels, not raw Telegram errors or credentials.
                            reason=next((x for x in ("chat not found","bot is not a member","user not found","not enough rights","chat_admin_required") if x in str(exc).lower()),"unknown")
                            log.warning("Subscription gate readiness: %s failed: %s (%s)",label,type(exc).__name__,reason)
                await resolve_main_subscription_url(client)
            _ready = True
            log.info("Client intake ready: @%s", BOT_USERNAME)
            await dispatcher.start_polling(client, handle_signals=False, handle_as_tasks=False, close_bot_session=False)
            log.warning("Client polling ended; reconnecting")
        except asyncio.CancelledError:
            raise
        except TRANSIENT_TELEGRAM as exc:
            # Retry a temporary Telegram failure, including startup getMe.
            # Do not log the exception message or any tokens.
            if isinstance(exc, TelegramRetryAfter):
                retry_delay = max(retry_delay, float(exc.retry_after))
            log.warning("Client bot temporarily unavailable: %s; retrying", type(exc).__name__)
        except Exception as exc:
            # Permanent configuration/identity/permission failures must not retry blindly.
            log.error("Client bot stopped: %s", type(exc).__name__)
            return
        finally:
            _ready = False
            if client:
                try:
                    await client.session.close()
                except Exception as exc:
                    log.warning("Client bot session cleanup failed: %s", type(exc).__name__)
        await asyncio.sleep(retry_delay)
        delay = min(delay * 2, 60)
