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


async def init_analytics():
    async with db.engine.begin() as conn:
        await conn.execute(text("""CREATE TABLE IF NOT EXISTS storefront_daily (
            owner_id BIGINT NOT NULL, day TEXT NOT NULL, source TEXT NOT NULL,
            offer_id INTEGER NOT NULL, event TEXT NOT NULL, count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (owner_id, day, source, offer_id, event))"""))


async def event(request):
    from .storefront import rows, safe_url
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
            if not safe_url(offer.referral_url):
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
    raw_days = getattr(request, "query", {}).get("days", "30")
    if raw_days not in ("7", "30", "90"):
        raise web.HTTPBadRequest(text="Unsupported report period")
    days = int(raw_days)
    today = datetime.now(timezone.utc).date()
    start = (today - timedelta(days=days - 1)).isoformat()
    end = (today + timedelta(days=1)).isoformat()
    params = dict(owner=owner, start=start, end=end)
    async with db.Session() as session:
        counts = (await session.execute(text("""SELECT source, event, SUM(count) AS count FROM storefront_daily
            WHERE owner_id=:owner AND day>=:start AND day<:end GROUP BY source,event"""), params)).mappings().all()
        requests = (await session.execute(text("""SELECT source, COUNT(*) AS count,
            SUM(CASE WHEN status='converted' AND lead_id IS NOT NULL THEN 1 ELSE 0 END) AS converted
            FROM client_requests WHERE owner_id=:owner AND created_at>=:start AND created_at<:end
            GROUP BY source"""), params)).mappings().all()
        product_clicks = (await session.execute(text("""SELECT offer_id, SUM(count) AS count
            FROM storefront_daily WHERE owner_id=:owner AND day>=:start AND day<:end AND event='click'
            GROUP BY offer_id"""), params)).mappings().all()
        product_requests = (await session.execute(text("""SELECT COALESCE(offer_id,0) AS offer_id,
            COUNT(*) AS count, SUM(CASE WHEN status='converted' AND lead_id IS NOT NULL THEN 1 ELSE 0 END) AS converted
            FROM client_requests WHERE owner_id=:owner AND created_at>=:start AND created_at<:end
            GROUP BY COALESCE(offer_id,0)"""), params)).mappings().all()
        titles = (await session.execute(text("""SELECT o.id, o.name, p.public_title
            FROM offer_templates o LEFT JOIN storefront_offers p ON p.offer_id=o.id AND p.owner_id=o.owner_id
            WHERE o.owner_id=:owner"""), params)).mappings().all()
    result = {source: {"source":source,"views":0,"clicks":0,"requests":0,"converted":0} for source in SOURCES}
    for row in counts:
        source = normalize_source(row["source"],"other")
        field = "views" if row["event"] == "view" else "clicks"
        result[source][field] += int(row["count"])
    for row in requests:
        item = result[normalize_source(row["source"],"other")]
        item["requests"] += int(row["count"])
        item["converted"] += int(row["converted"] or 0)
    names = {row["id"]: row["public_title"] or row["name"] for row in titles}
    products = {}
    def product(oid):
        # Deleted or foreign IDs never resolve to another owner's title.
        name = "Общие обращения" if oid == 0 else names.get(oid, "Недоступный оффер #" + str(oid))
        return products.setdefault(oid, {"offer_id":oid,"name":name,"clicks":0,"requests":0,"converted":0})
    for row in product_clicks:
        product(row["offer_id"])["clicks"] += int(row["count"])
    for row in product_requests:
        item = product(row["offer_id"])
        item["requests"] += int(row["count"])
        item["converted"] += int(row["converted"] or 0)
    ordered = sorted(products.values(), key=lambda x: (-x["requests"], -x["clicks"], x["offer_id"]))
    totals = {key: sum(item[key] for item in result.values()) for key in ("views", "clicks", "requests", "converted")}
    return web.json_response({"days":days,"sources":list(result.values()),"totals":totals,
        "products":ordered},headers={"Cache-Control":"no-store"})
