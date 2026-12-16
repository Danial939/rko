"""Opt-in channel subscription links and owner-only attribution for @bank1r."""
import asyncio
import re
from urllib.parse import urlsplit
from sqlalchemy import text
from aiohttp import web
from . import database as db
from .config import settings
from .storefront_analytics import SOURCES, normalize_source

CHANNEL="@bank1r"
LABELS={"threads":"Threads","tiktok":"TikTok","instagram":"Instagram","telegram":"Telegram","vk":"VK","other":"Другое","direct":"Прямые","storefront":"Витрина"}
_setup_lock=asyncio.Lock()


async def init_channel():
    async with db.engine.begin() as conn:
        await conn.execute(text("""CREATE TABLE IF NOT EXISTS channel_invites (
            owner_id BIGINT NOT NULL, chat_id BIGINT NOT NULL, source TEXT NOT NULL,
            invite_link TEXT NOT NULL, PRIMARY KEY(owner_id,source))"""))
        await conn.execute(text("""CREATE TABLE IF NOT EXISTS channel_join_requests (
            owner_id BIGINT NOT NULL, chat_id BIGINT NOT NULL, telegram_id BIGINT NOT NULL,
            source TEXT NOT NULL, requested_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            joined_at TIMESTAMP, PRIMARY KEY(owner_id,chat_id,telegram_id))"""))
        await conn.execute(text("""CREATE TABLE IF NOT EXISTS channel_clicks (
            owner_id BIGINT NOT NULL, source TEXT NOT NULL, count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(owner_id,source))"""))


def valid_invite(value):
    if not isinstance(value,str):
        return False
    try:
        u=urlsplit(value)
        return bool(u.scheme=="https" and u.hostname=="t.me" and not u.username and not u.password
            and u.port is None and re.fullmatch(r"/(?:\+|joinchat/)[A-Za-z0-9_-]{1,128}",u.path)
            and not u.query and not u.fragment)
    except ValueError:
        return False


async def links(owner):
    async with db.Session() as session:
        result=await session.execute(text("SELECT chat_id,source,invite_link FROM channel_invites WHERE owner_id=:owner"),{"owner":owner})
        return {r["source"]:dict(r) for r in result.mappings() if r["source"] in SOURCES and valid_invite(r["invite_link"])}


async def ensure_links(bot, owner):
    """Only invoked by the owner; never approve users or replace existing links."""
    if not owner or owner!=settings.owner_telegram_id:
        raise ValueError("Доступ только владельцу")
    async with _setup_lock:
        chat=await bot.get_chat(CHANNEL)
        if chat.type!="channel" or (chat.username or "").lower()!=CHANNEL[1:]:
            raise ValueError("Не удалось подтвердить канал @bank1r")
        me=await bot.get_me()
        member=await bot.get_chat_member(chat.id,me.id)
        if member.status!="administrator" or not getattr(member,"can_invite_users",False):
            raise ValueError("Добавьте @clientrkobot в администраторы @bank1r с правом приглашать пользователей")
        owner_member=await bot.get_chat_member(chat.id,owner)
        if owner_member.status not in ("creator","administrator"):
            raise ValueError("Владелец CRM должен быть администратором канала")
        saved=await links(owner)
        if any(row["chat_id"]!=chat.id for row in saved.values()):
            raise ValueError("Канал отличается от сохранённой привязки")
        for source in SOURCES:
            if source in saved:
                continue
            invite=await bot.create_chat_invite_link(chat_id=chat.id,name="BF "+source,creates_join_request=True)
            if not invite.creates_join_request or invite.is_revoked or not valid_invite(invite.invite_link):
                raise ValueError("Telegram не подтвердил ссылку с заявкой")
            async with db.engine.begin() as conn:
                await conn.execute(text("""INSERT INTO channel_invites (owner_id,chat_id,source,invite_link)
                    VALUES (:owner,:chat,:source,:link) ON CONFLICT(owner_id,source) DO NOTHING"""),
                    dict(owner=owner,chat=chat.id,source=source,link=invite.invite_link))
        return await links(owner)


async def subscription_url(owner, source):
    saved=await links(owner)
    row=saved.get(normalize_source(source))
    return row["invite_link"] if row else ""


async def record_join_request(owner, chat_id, user_id, invite_link):
    if not valid_invite(invite_link):
        return False
    async with db.engine.begin() as conn:
        result=await conn.execute(text("""INSERT INTO channel_join_requests
            (owner_id,chat_id,telegram_id,source)
            SELECT owner_id,chat_id,:uid,source FROM channel_invites
            WHERE owner_id=:owner AND chat_id=:chat AND invite_link=:link
            ON CONFLICT(owner_id,chat_id,telegram_id) DO NOTHING"""),
            dict(owner=owner,chat=chat_id,uid=user_id,link=invite_link))
        return result.rowcount==1


async def record_joined(owner, chat_id, user_id, invite_link=None):
    """Count first observed membership after a tracked request, never auto-approve."""
    async with db.engine.begin() as conn:
        result=await conn.execute(text("""UPDATE channel_join_requests SET joined_at=CURRENT_TIMESTAMP
            WHERE owner_id=:owner AND chat_id=:chat AND telegram_id=:uid AND joined_at IS NULL
            AND (:link IS NULL OR EXISTS (SELECT 1 FROM channel_invites i
                WHERE i.owner_id=:owner AND i.chat_id=:chat AND i.source=channel_join_requests.source AND i.invite_link=:link))"""),
            dict(owner=owner,chat=chat_id,uid=user_id,link=invite_link))
        return result.rowcount==1


async def report(owner):
    saved=await links(owner)
    async with db.Session() as session:
        counts=(await session.execute(text("""SELECT source,COUNT(*) AS requests,COUNT(joined_at) AS joined
            FROM channel_join_requests WHERE owner_id=:owner GROUP BY source"""),{"owner":owner})).mappings().all()
        clicks=(await session.execute(text("SELECT source,count FROM channel_clicks WHERE owner_id=:owner"),{"owner":owner})).mappings().all()
    requests={r["source"]:r for r in counts}
    click_counts={r["source"]:r["count"] for r in clicks}
    return [{"source":source,"label":LABELS[source],"invite_link":saved.get(source,{}).get("invite_link",""),
        "requests":requests.get(source,{}).get("requests",0),"joined":requests.get(source,{}).get("joined",0),
        "clicks":click_counts.get(source,0)} for source in SOURCES]


async def redirect(request):
    """Optional tracked share URL; no cookies, IDs, or arbitrary redirect targets."""
    source=request.match_info["source"]
    owner=settings.owner_telegram_id
    if not owner or source not in SOURCES:
        raise web.HTTPNotFound()
    url=await subscription_url(owner,source)
    if not url:
        raise web.HTTPNotFound(text="Ссылка на канал ещё не настроена.")
    async with db.engine.begin() as conn:
        await conn.execute(text("""INSERT INTO channel_clicks(owner_id,source,count)
            VALUES (:owner,:source,1) ON CONFLICT(owner_id,source) DO UPDATE SET count=count+1"""),
            dict(owner=owner,source=source))
    raise web.HTTPFound(location=url,headers={"Cache-Control":"no-store","Referrer-Policy":"no-referrer"})


async def owner_report(request):
    return web.json_response({"channel":CHANNEL,"sources":await report(request["uid"])},headers={"Cache-Control":"no-store"})

async def public_status(request):
    owner=settings.owner_telegram_id
    source=request.query.get("source","storefront")
    ready=bool(owner and source in SOURCES and await subscription_url(owner,source))
    return web.json_response({"available":ready},headers={"Cache-Control":"no-store"})


async def owner_setup(request):
    from aiogram import Bot
    if not settings.client_bot_token or settings.client_bot_token==settings.bot_token:
        return web.json_response({"error":"Клиентский бот не настроен"},status=409)
    try:
        async with Bot(settings.client_bot_token) as bot:
            identity=await bot.get_me()
            if (identity.username or "").lower()!="clientrkobot":
                raise ValueError("Настроен другой клиентский бот")
            await ensure_links(bot,request["uid"])
        return await owner_report(request)
    except ValueError as exc:
        return web.json_response({"error":str(exc)},status=409)
    except Exception:
        return web.json_response({"error":"Проверьте права @clientrkobot в @bank1r и повторите настройку"},status=503)
