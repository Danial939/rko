"""Low-cardinality, aggregate storefront attribution. No visitor IDs or cookies."""
from datetime import datetime, timedelta, timezone
from aiohttp import web
from sqlalchemy import text
from . import database as db
from .config import settings

SOURCES = ("threads", "tiktok", "instagram", "telegram", "vk", "other", "direct", "storefront")


def normalize_source(value, default="direct"):
    value = value.strip().lower() if isinstance(value, str) else ""
    return value if value in SOURCES else default


SOURCE_LABELS = {"threads":"Threads","tiktok":"TikTok","instagram":"Instagram","telegram":"Telegram","vk":"VK","other":"Другой источник","direct":"Прямое обращение / без метки","storefront":"Витрина Bondarev Finance (без UTM)"}

def source_label(source):
    return SOURCE_LABELS.get(source,"Другой источник")


async def init_analytics():
    async with db.engine.begin() as conn:
        await conn.execute(text("""CREATE TABLE IF NOT EXISTS storefront_daily (
            owner_id BIGINT NOT NULL, day TEXT NOT NULL, source TEXT NOT NULL,
            offer_id INTEGER NOT NULL, event TEXT NOT NULL, count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (owner_id, day, source, offer_id, event))"""))


async def event(request):
    from .storefront import rows, effective_client_link
    from .client_bot import is_ready
    owner = settings.owner_telegram_id
    if not owner or request.content_length is None or request.content_length > 512:
        raise web.HTTPBadRequest()
    if request.headers.get("Sec-Fetch-Site") not in (None, "same-origin"):
        raise web.HTTPForbidden()
    try:
        data = await request.json()
    except (ValueError, TypeError):
        raise web.HTTPBadRequest()
    if not isinstance(data, dict):
        raise web.HTTPBadRequest()
    kind = data.get("event")
    if kind not in ("view", "click"):
        raise web.HTTPBadRequest()
    source = normalize_source(data.get("source"))
    oid = data.get("offer_id", 0)
    if type(oid) is not int or oid < 0:
        raise web.HTTPBadRequest()
    if kind == "view":
        oid = 0
    else:
        row = (await rows(owner)).get(oid)
        offer = await db.get_offer(owner, oid)
        if not row or not row["published"] or not offer or not offer.active:
            raise web.HTTPNotFound()
        if row["mode"] == "direct":
            if not effective_client_link(offer,row):
                raise web.HTTPNotFound()
        elif row["mode"] != "assisted" or not is_ready():
            raise web.HTTPNotFound()
    day = datetime.now(timezone.utc).date().isoformat()
    async with db.engine.begin() as conn:
        await conn.execute(text("""INSERT INTO storefront_daily (owner_id, day, source, offer_id, event, count)
            VALUES (:owner,:day,:source,:oid,:event,1)
            ON CONFLICT(owner_id,day,source,offer_id,event) DO UPDATE SET count=count+1"""),
            dict(owner=owner,day=day,source=source,oid=oid,event=kind))
    return web.Response(status=204)


async def report(request):
    owner = request["uid"]
    start = (datetime.now(timezone.utc).date() - timedelta(days=29)).isoformat()
    async with db.Session() as session:
        counts = (await session.execute(text("""SELECT source, event, SUM(count) AS count FROM storefront_daily
            WHERE owner_id=:owner AND day>=:start GROUP BY source,event"""),dict(owner=owner,start=start))).mappings().all()
        requests = (await session.execute(text("""SELECT source, COUNT(*) AS count FROM client_requests
            WHERE owner_id=:owner AND created_at>=:start AND COALESCE(interest,'')!='guide_partner' GROUP BY source"""),dict(owner=owner,start=start))).mappings().all()
        guides = (await session.execute(text("""SELECT source, interest, COUNT(*) AS count FROM client_requests
            WHERE owner_id=:owner AND created_at>=:start AND interest IN ('guide_partner','guide_rko')
            GROUP BY source,interest"""),dict(owner=owner,start=start))).mappings().all()
    result = {source: {"source":source,"views":0,"clicks":0,"requests":0} for source in SOURCES}
    for row in counts:
        source = normalize_source(row["source"],"other")
        field = "views" if row["event"] == "view" else "clicks"
        result[source][field] += int(row["count"])
    for row in requests:
        result[normalize_source(row["source"],"other")]["requests"] += int(row["count"])
    guide_requests = {source: {"source":source,"partner":0,"rko":0} for source in SOURCES}
    for row in guides:
        source = normalize_source(row["source"],"other")
        field = "partner" if row["interest"]=="guide_partner" else "rko"
        guide_requests[source][field] += int(row["count"])
    return web.json_response({"days":30,"sources":list(result.values()),"guide_requests":list(guide_requests.values())},headers={"Cache-Control":"no-store"})
