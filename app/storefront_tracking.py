"""Anonymous storefront transitions and authenticated RKO conversion notifications."""
import re
import secrets
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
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
        await conn.execute(text("""CREATE TABLE IF NOT EXISTS storefront_tracking_settings (
            owner_id BIGINT NOT NULL, offer_id INTEGER NOT NULL, rko_uuid TEXT NOT NULL,
            landing_uuid TEXT NOT NULL, base_url TEXT NOT NULL, secret TEXT NOT NULL,
            postback_uuid TEXT NOT NULL DEFAULT '', PRIMARY KEY(owner_id,offer_id))"""))
        await conn.execute(text("""CREATE TABLE IF NOT EXISTS storefront_conversions (
            owner_id BIGINT NOT NULL, offer_id INTEGER NOT NULL, order_id TEXT NOT NULL,
            click_id TEXT NOT NULL, partner_status TEXT NOT NULL,
            received_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(owner_id,offer_id,order_id))"""))

def click_url(url, click_id):
    parts=urlsplit(url)
    query=[(k,v) for k,v in parse_qsl(parts.query,keep_blank_values=True) if k!="click_id"]
    query.append(("click_id",click_id))
    return urlunsplit(parts._replace(query=urlencode(query)))

async def register_click(owner, oid, click_id, source):
    from .storefront import effective_client_link
    from .models import OfferTemplate
    async with db.Session() as session:
        params=dict(owner=owner,oid=oid,cid=click_id,source=source)
        # Reserve once under SQLite's write lock; no visitor identity or fingerprint.
        reservation = await session.execute(text("""INSERT INTO storefront_clicks
            (owner_id,offer_id,click_id,source)
            SELECT :owner,:oid,:cid,:source
            WHERE (SELECT COUNT(*) FROM storefront_clicks WHERE owner_id=:owner
                   AND created_at>=datetime('now','-1 minute')) < 120
            ON CONFLICT(owner_id,offer_id,click_id) DO NOTHING"""),params)
        offer = await session.scalar(select(OfferTemplate).where(OfferTemplate.id==oid,
            OfferTemplate.owner_id==owner,OfferTemplate.active.is_(True)))
        card = (await session.execute(text("""SELECT * FROM storefront_offers
            WHERE owner_id=:owner AND offer_id=:oid AND published=TRUE AND mode='direct'"""),params)).mappings().one_or_none()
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
                WHERE owner_id=:owner AND offer_id=:oid AND click_id=:cid"""),dict(params,lid=lead.id))
        tracked=(await session.execute(text("""SELECT lead_id FROM storefront_clicks
            WHERE owner_id=:owner AND offer_id=:oid AND click_id=:cid"""),params)).scalar_one_or_none()
        cfg=(await session.execute(text("""SELECT * FROM storefront_tracking_settings
            WHERE owner_id=:owner AND offer_id=:oid"""),params)).mappings().one_or_none()
        if tracked and cfg and cfg["postback_uuid"] and cfg["base_url"]==url and cfg["rko_uuid"]==card.get("rko_uuid"):
            url=click_url(url,click_id)
        await session.commit()
        return url

async def click(request):
    if settings.subscription_gate_enabled:
        raise web.HTTPNotFound()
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
        if ident.version!=4 or str(ident)!=raw or data.get("acknowledged") is not True:
            raise ValueError()
    except (ValueError,TypeError,KeyError):
        raise web.HTTPBadRequest()
    url=await register_click(owner,oid,raw,normalize_source(data.get("source"),"storefront"))
    if not url:
        raise web.HTTPNotFound()
    return web.json_response({"url":url},headers={"Cache-Control":"no-store"})

async def configuration_state(owner, oid, card, url):
    """Owner-only status projection; never return postback secrets or private URLs."""
    async with db.Session() as session:
        cfg=(await session.execute(text("""SELECT landing_uuid,postback_uuid,base_url,rko_uuid
            FROM storefront_tracking_settings WHERE owner_id=:owner AND offer_id=:oid"""),
            dict(owner=owner,oid=oid))).mappings().one_or_none()
    if not cfg:
        return {"status":"not_connected","landing_uuid":""}
    state="pending"
    if cfg["postback_uuid"]:
        state="connected" if card.get("mode")=="direct" and cfg["base_url"]==url and cfg["rko_uuid"]==card.get("rko_uuid") else "changed"
    return {"status":state,"landing_uuid":cfg["landing_uuid"]}


async def configure(request):
    """Owner explicitly enables one postback for one verified landing."""
    from .storefront import effective_client_link
    from .models import OfferTemplate
    from .rko_group import request as rko_request, CatalogError
    owner=request["uid"]
    oid=int(request.match_info["id"])
    body=await request.json()
    try:
        landing=str(UUID(str(body["landing_uuid"])))
    except (KeyError,ValueError,TypeError):
        raise web.HTTPBadRequest(text="Нужен UUID лендинга RKO")
    params=dict(owner=owner,oid=oid)
    async with db.Session() as session:
        offer=await session.scalar(select(OfferTemplate).where(OfferTemplate.id==oid,OfferTemplate.owner_id==owner,OfferTemplate.active.is_(True)))
        card=(await session.execute(text("SELECT * FROM storefront_offers WHERE owner_id=:owner AND offer_id=:oid"),params)).mappings().one_or_none()
        cfg=(await session.execute(text("SELECT landing_uuid,postback_uuid,base_url,rko_uuid FROM storefront_tracking_settings WHERE owner_id=:owner AND offer_id=:oid"),params)).mappings().one_or_none()
    if not offer or not card or offer.platform!="RKO Group" or card["mode"]!="direct" or not card["rko_uuid"]:
        raise web.HTTPBadRequest(text="Сначала сохраните карточку RKO с прямой ссылкой и UUID оффера")
    url=effective_client_link(offer,card)
    if not url:
        raise web.HTTPBadRequest(text="Сначала сохраните действительную прямую реферальную ссылку для клиента")
    if cfg:
        if cfg["landing_uuid"]==landing and cfg["postback_uuid"] and cfg["base_url"]==url and cfg["rko_uuid"]==card["rko_uuid"]:
            return web.json_response({"enabled":True,"already":True})
        raise web.HTTPConflict(text="Для этого оффера уже есть настройка или незавершённое подключение. Не создаём дубликат постбэка.")
    base=settings.webapp_base
    parts=urlsplit(base)
    if parts.scheme!="https" or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment or parts.path not in ("","/"):
        raise web.HTTPBadRequest(text="Не задан публичный HTTPS-адрес витрины")
    try:
        links=await rko_request("GET","/offer/get-links",params={"o":card["rko_uuid"],"l":landing})
    except CatalogError:
        raise web.HTTPBadGateway(text="Не удалось проверить ссылку и метки RKO")
    if not isinstance(links,dict) or links.get("short")!=url:
        raise web.HTTPBadRequest(text="Сохранённая клиентская ссылка не совпадает с короткой ссылкой этого лендинга RKO")
    markers=links.get("markers")
    if not isinstance(markers,list) or not any(isinstance(m,dict) and m.get("key")=="click_id" for m in markers):
        raise web.HTTPBadRequest(text="RKO не подтвердил метку click_id для данного лендинга")
    secret=secrets.token_urlsafe(32)
    async with db.engine.begin() as conn:
        reserved=await conn.execute(text("""INSERT INTO storefront_tracking_settings
            (owner_id,offer_id,rko_uuid,landing_uuid,base_url,secret)
            VALUES (:owner,:oid,:rko,:landing,:url,:secret)
            ON CONFLICT(owner_id,offer_id) DO NOTHING"""),dict(params,rko=card["rko_uuid"],landing=landing,url=url,secret=secret))
        if reserved.rowcount!=1:
            raise web.HTTPConflict(text="Настройка уже существует")
    # Static secret in the payload, not in the URL or public frontend. Never send the API key to the receiver.
    try:
        created=await rko_request("POST","/user-postback",json={
            "title":f"Storefront CRM #{oid}","url":base+"/public/rko-postback",
            "offer_uuid":card["rko_uuid"],"http_method":"POST","trigger_name":"status",
            "field_mapping":{"click_id":"{click_id}","order_id":"{order_id}","status":"{order_status}","secret":secret},
            "is_active":True,"max_attempts":3})
        ident=str(UUID(str(created["uuid"])))
    except (CatalogError,KeyError,ValueError,TypeError):
        # The request may have been accepted upstream. Keep the reservation, don't blindly retry.
        raise web.HTTPBadGateway(text="RKO не подтвердил создание постбэка. Проверьте раздел постбэков, повторно не создаём.")
    async with db.engine.begin() as conn:
        await conn.execute(text("UPDATE storefront_tracking_settings SET postback_uuid=:uuid WHERE owner_id=:owner AND offer_id=:oid"),dict(params,uuid=ident))
    return web.json_response({"enabled":True})

async def configure_route(request):
    """Expose the owner-safe diagnostic in the JSON protocol the editor uses."""
    try:
        return await configure(request)
    except web.HTTPException as exc:
        return web.json_response({"error":exc.text or exc.reason},status=exc.status)


async def postback(request):
    if request.content_length is None or request.content_length>4096:
        raise web.HTTPBadRequest()
    try:
        data=await request.json()
        secret,cid,order,status=(data[k] for k in ("secret","click_id","order_id","status"))
        if not all(isinstance(v,(str,int)) and not isinstance(v,bool) for v in (secret,cid,order,status)):
            raise ValueError()
        secret,cid,order,status=map(str,(secret,cid,order,status))
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}",secret):
            raise ValueError()
        if str(UUID(cid))!=cid or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}",order):
            raise ValueError()
        status=" ".join(status.split())
        if not status or len(status)>160 or "{" in status or "}" in status:
            raise ValueError()
    except (KeyError,ValueError,TypeError):
        raise web.HTTPBadRequest()
    owner=settings.owner_telegram_id
    async with db.Session() as session:
        cfg=(await session.execute(text("""SELECT owner_id,offer_id,secret FROM storefront_tracking_settings
            WHERE owner_id=:owner AND secret=:secret AND postback_uuid!=''"""),dict(owner=owner,secret=secret))).mappings().one_or_none()
        if not cfg or not secrets.compare_digest(cfg["secret"],secret):
            raise web.HTTPForbidden()
        params=dict(owner=owner,oid=cfg["offer_id"],cid=cid,order=order,status=status)
        # Lock before reading, so duplicates and conflicting correlations cannot race.
        await session.execute(text("UPDATE storefront_clicks SET source=source WHERE owner_id=:owner AND offer_id=:oid AND click_id=:cid"),params)
        lid=(await session.execute(text("SELECT lead_id FROM storefront_clicks WHERE owner_id=:owner AND offer_id=:oid AND click_id=:cid"),params)).scalar_one_or_none()
        if not lid:
            await session.rollback()
            return web.Response(status=204)
        previous=(await session.execute(text("SELECT click_id,partner_status FROM storefront_conversions WHERE owner_id=:owner AND offer_id=:oid AND order_id=:order"),params)).mappings().one_or_none()
        if previous and previous["click_id"]!=cid:
            await session.rollback()
            raise web.HTTPConflict()
        await session.execute(text("""INSERT INTO storefront_conversions
            (owner_id,offer_id,order_id,click_id,partner_status)
            VALUES (:owner,:oid,:order,:cid,:status)
            ON CONFLICT(owner_id,offer_id,order_id) DO UPDATE SET
            partner_status=excluded.partner_status,received_at=CURRENT_TIMESTAMP
            WHERE partner_status!=excluded.partner_status"""),params)
        if not previous or previous["partner_status"]!=status:
            lead=await session.scalar(select(Lead).where(Lead.owner_id==owner,Lead.id==lid,Lead.offer_id==cfg["offer_id"]))
            if lead:
                # The raw partner status is shown; never infer reward, approval, or payment from an unknown alias.
                if lead.status==CLICK_STATUS:
                    lead.status="В работе"
                label=f"RKO — конверсия {order}: "
                lines=[line for line in (lead.notes or "").splitlines() if not line.startswith(label)]
                lines.append(label+status+" (последнее полученное уведомление)")
                lead.notes="\n".join(lines)
        await session.commit()
    return web.Response(status=204)
