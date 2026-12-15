"""Public offer projection, separate from private CRM economics."""
from urllib.parse import urlsplit
from pathlib import Path
from aiohttp import web
from sqlalchemy import text
from . import database as db
from .config import settings
from . import client_bot

async def init_storefront():
    async with db.engine.begin() as conn:
        await conn.execute(text("""CREATE TABLE IF NOT EXISTS storefront_offers (
            owner_id BIGINT NOT NULL, offer_id INTEGER NOT NULL,
            description TEXT NOT NULL, mode VARCHAR(12) NOT NULL,
            published BOOLEAN NOT NULL DEFAULT FALSE,
            PRIMARY KEY (owner_id, offer_id)
        )"""))

def safe_url(value):
    try:
        u = urlsplit(value or "")
        return value if u.scheme == "https" and u.hostname and not u.username and not u.password else ""
    except ValueError:
        return ""

async def rows(owner):
    async with db.Session() as session:
        result = await session.execute(text("SELECT offer_id, description, mode, published FROM storefront_offers WHERE owner_id=:owner"), {"owner": owner})
        return {r.offer_id: dict(r._mapping) for r in result}

async def admin_list(request):
    owner = request["uid"]
    saved = await rows(owner)
    return web.json_response([{"id": o.id, "name": o.name, "category": o.lead_type, "assisted_available": client_bot.is_ready(),
        **saved.get(o.id, {"description": "", "mode": "assisted", "published": False})}
        for o in await db.list_offers(owner)])

async def admin_save(request):
    owner = request["uid"]
    oid = int(request.match_info["id"])
    offer = await db.get_offer(owner, oid)
    if not offer or not offer.active:
        return web.json_response({"error": "Активный оффер не найден"}, status=404)
    try:
        data = await request.json()
    except ValueError:
        return web.json_response({"error": "Некорректные данные"}, status=400)
    if not isinstance(data, dict):
        return web.json_response({"error": "Некорректные данные"}, status=400)
    description = data.get("description", "")
    mode = data.get("mode", "assisted")
    published = data.get("published", False)
    if not isinstance(description, str) or len(description) > 4000 or mode not in ("direct", "assisted") or type(published) is not bool:
        return web.json_response({"error": "Проверь описание и способ обращения"}, status=400)
    if published and mode == "assisted" and not client_bot.is_ready():
        return web.json_response({"error": "Клиентский бот пока не запущен"}, status=400)
    if published and (not description.strip() or (mode == "direct" and not safe_url(offer.referral_url))):
        return web.json_response({"error": "Для публикации нужны описание и действительная HTTPS-ссылка"}, status=400)
    async with db.engine.begin() as conn:
        await conn.execute(text("""INSERT INTO storefront_offers (owner_id, offer_id, description, mode, published)
            VALUES (:owner, :oid, :description, :mode, :published)
            ON CONFLICT (owner_id, offer_id) DO UPDATE SET description=excluded.description,
            mode=excluded.mode, published=excluded.published"""),
            dict(owner=owner, oid=oid, description=description.strip(), mode=mode, published=published))
    return web.json_response({"ok": True})

async def public_icon(request):
    return web.FileResponse(Path(__file__).parent / "miniapp" / "storefront-icon.svg",
        headers={"Cache-Control": "public, max-age=3600", "Content-Type": "image/svg+xml",
                 "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'"})


async def public_page(request):
    return web.FileResponse(Path(__file__).parent / "miniapp" / "storefront.html",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                 "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
                 "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"})


async def public_offers(request):
    owner = settings.owner_telegram_id
    if not owner:
        return web.json_response([])
    saved = await rows(owner)
    result = []
    for o in await db.list_offers(owner):
        p = saved.get(o.id)
        if not p or not p["published"] or p["mode"] not in ("direct", "assisted"):
            continue
        if p["mode"] == "assisted" and not client_bot.is_ready():
            continue
        url = safe_url(o.referral_url) if p["mode"] == "direct" else f"https://t.me/{client_bot.BOT_USERNAME}?start=offer_{o.id}"
        if not url:
            continue
        result.append({"id": o.id, "name": o.name, "category": o.lead_type,
            "description": p["description"], "mode": p["mode"], "url": url})
    return web.json_response(result, headers={"Cache-Control": "no-store"})

async def client_requests(request):
    return web.json_response({"ready": client_bot.is_ready(), "items": await client_bot.list_requests(request["uid"])}, headers={"Cache-Control": "no-store"})

async def startup(app):
    await init_storefront()
    await client_bot.init_intake()

async def rko_search(request):
    from .rko_group import search_catalog, CatalogError
    try:
        items, meta = await search_catalog(request.query.get("q", ""))
        return web.json_response({"items": [{"uuid": x.get("uuid"), "title": x.get("title"), "state": x.get("state")} for x in items[:50]], **meta})
    except CatalogError as e:
        return web.json_response({"error": str(e)}, status=400)

async def rko_drafts(request):
    return web.json_response(await db.list_rko_drafts(request["uid"]))

async def rko_import(request):
    from .rko_group import import_draft, CatalogError
    try:
        data = await request.json()
        ident, created = await import_draft(request["uid"], data.get("uuid", ""))
        return web.json_response({"id": ident, "created": created})
    except (CatalogError, ValueError) as e:
        return web.json_response({"error": str(e)}, status=400)

def register(app):
    app.router.add_get('/api/rko/search', rko_search)
    app.router.add_get('/api/rko/drafts', rko_drafts)
    app.router.add_post('/api/rko/import', rko_import)
    app.on_startup.append(startup)
    app.router.add_get("/api/client-requests", client_requests)
    app.router.add_get("/api/storefront", admin_list)
    app.router.add_put(r"/api/storefront/{id:\d+}", admin_save)
    app.router.add_get("/storefront", public_page)
    app.router.add_get("/storefront-icon.svg", public_icon)
    app.router.add_get("/public/offers", public_offers)
