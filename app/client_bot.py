"""Public intake bot; deliberately isolated from owner CRM handlers."""
import re
import logging
from urllib.parse import quote
from aiogram import Bot, Dispatcher, Router, F
from aiogram.filters import CommandStart
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from sqlalchemy import text
from .database import engine

router = Router()
log = logging.getLogger(__name__)
PRODUCTS = {"card": "Дебетовая карта", "rko": "РКО", "business": "Регистрация бизнеса", "other": "Другой продукт"}

async def init_intake():
    async with engine.begin() as conn:
        await conn.execute(text("""CREATE TABLE IF NOT EXISTS client_intake (
            telegram_id BIGINT PRIMARY KEY, username VARCHAR(80),
            display_name VARCHAR(200), source VARCHAR(64), interest VARCHAR(40),
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )"""))

def manager_keyboard(username):
    if not re.fullmatch(r"[A-Za-z0-9_]{5,32}", username):
        raise ValueError("Invalid manager username")
    message = quote("Здравствуйте! Хотел бы узнать подробнее об условиях сотрудничества.")
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
        text="Обсудить сотрудничество", url=f"https://t.me/{username}?text={message}")]])

@router.message(CommandStart(), F.chat.type == "private")
async def start(message: Message):
    source = (message.text or "").partition(" ")[2]
    source = source if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", source) else "direct"
    await message.answer(
        "Здравствуйте! Здесь можно узнать о банковских продуктах и условиях партнёрского сотрудничества. "
        "Выберите интересующий продукт. При выборе мы сохраним ваш Telegram-контакт и интерес, "
        "чтобы менеджер мог ответить на обращение. Выплаты зависят от условий конкретного предложения.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=label, callback_data=f"intake:{key}:{source[:40]}")]
            for key, label in PRODUCTS.items()
        ]))

@router.callback_query(F.data.startswith("intake:"))
async def intake(callback: CallbackQuery, owner_bot: Bot, owner_id: int, manager_username: str):
    if not callback.message or callback.message.chat.type != "private":
        await callback.answer()
        return
    _, key, source = callback.data.split(":", 2)
    if key not in PRODUCTS or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", source):
        await callback.answer("Некорректный выбор")
        return
    user = callback.from_user
    async with engine.begin() as conn:
        await conn.execute(text("""INSERT INTO client_intake
            (telegram_id, username, display_name, source, interest)
            VALUES (:uid, :username, :name, :source, :interest)
            ON CONFLICT (telegram_id) DO UPDATE SET username=excluded.username,
            display_name=excluded.display_name, interest=excluded.interest,
            updated_at=CURRENT_TIMESTAMP"""), dict(uid=user.id, username=user.username or "",
            name=user.full_name[:200], source=source, interest=key))
    await callback.answer("Обращение принято")
    await callback.message.answer("Спасибо! Обсудите условия с менеджером.",
        reply_markup=manager_keyboard(manager_username))
    try:
        await owner_bot.send_message(owner_id,
            f"Новое обращение: {user.full_name}\nTelegram: @{user.username or 'не указан'}\n"
            f"ID: {user.id}\nПродукт: {PRODUCTS[key]}\nИсточник: {source}", parse_mode=None)
    except Exception:
        log.exception("Intake saved; owner notification failed")

def make_dispatcher(owner_bot, owner_id, manager_username):
    dp = Dispatcher(owner_bot=owner_bot, owner_id=owner_id, manager_username=manager_username)
    dp.include_router(router)
    return dp
