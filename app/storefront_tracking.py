"""Anonymous, disclosed storefront handoff records, not submitted loan applications."""
from uuid import UUID
from aiohttp import web
from sqlalchemy import select, text
from . import database as db
from .config import settings
from .models import Lead
from .storefront_analytics import normalize_source

CLICK_STATUS = "Переход"

async def init_tracking():
    async with db.engine.begin() as conn:
        await conn.execute(text("""CREATE TABLE IF NOT EXISTS storefront_clicks (
            owner_id BIGINT NOT NULL, offer_id INTEGER NOT NULL,
            click_id TEXT NOT NULL, lead_id INTEGER, source TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(owner_id, offer_id, click_id))"""))

async def register_click(owner, oid, click_id, source):
    from .storefront import effective_client_link
    from .models import OfferTemplate
    async with db.Session() as session:
        # Reserve once, under SQLite's write lock; no visitor identity or fingerprint.
        reservation = await session.execute(text("""INSERT INTO storefront_clicks
            (owner_id,offer_id,click_id,source)
            SELECT :owner,:oid,:cid,:source
            WHERE (SELECT COUNT(*) FROM storefront_clicks WHERE owner_id=:owner
                   AND created_at>=datetime('now','-1 minute')) < 120
            ON CONFLICT(owner_id,offer_id,click_id) DO NOTHING"""),
            dict(owner=owner,oid=oid,cid=click_id,source=source))
        offer = await session.scalar(select(OfferTemplate).where(OfferTemplate.id==oid,
            OfferTemplate.owner_id==owner,OfferTemplate.active.is_(True)))
        card = (await session.execute(text("""SELECT * FROM storefront_offers
            WHERE owner_id=:owner AND offer_id=:oid AND published=TRUE AND mode='direct'"""),
            dict(owner=owner,oid=oid))).mappings().one_or_none()
        url = effective_client_link(offer,card) if offer and card else ""
        if not url:
            await session.rollback()
            return ""
        if reservation.rowcount==1:
            lead=Lead(owner_id=owner,offer_id=offer.id,platform=offer.platform,
                lead_type=offer.lead_type,offer=offer.name,full_name="Переход "+click_id[:12],
                url=url,partner_url=offer.partner_url or "",source=source,
                status=CLICK_STATUS,payout=0,partner_reward=0,expense=0,
                notes="Переход с витрины. Отправка заявки и вознаграждение не подтверждены. ID перехода: "+click_id)
            session.add(lead)
            await session.flush()
            await session.execute(text("""UPDATE storefront_clicks SET lead_id=:lid
                WHERE owner_id=:owner AND offer_id=:oid AND click_id=:cid"""),
                dict(lid=lead.id,owner=owner,oid=oid,cid=click_id))
        await session.commit()
        return url

async def click(request):
    owner=settings.owner_telegram_id
    if not owner or request.content_length is None or request.content_length>512:
        raise web.HTTPBadRequest()
    if request.headers.get("Sec-Fetch-Site") not in (None,"same-origin"):
        raise web.HTTPForbidden()
    try:
        data=await request.json()
        oid=data["offer_id"]
        raw=data["click_id"]
        if type(oid) is not int or oid<=0 or not isinstance(raw,str) or len(raw)!=36:
            raise ValueError()
        ident=UUID(raw)
        if ident.version!=4 or str(ident)!=raw:
            raise ValueError()
        if data.get("acknowledged") is not True:
            raise ValueError()
    except (ValueError,TypeError,KeyError):
        raise web.HTTPBadRequest()
    url=await register_click(owner,oid,raw,normalize_source(data.get("source"),"storefront"))
    if not url:
        raise web.HTTPNotFound()
    return web.json_response({"url":url},headers={"Cache-Control":"no-store"})
