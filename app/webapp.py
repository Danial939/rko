import hashlib
import hmac
import json
import re
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl

from aiohttp import web

from . import database as db
from .config import settings

STATUSES = ["В работе", "Ожидание выплаты", "Завершен", "Отказ"]
NOTE_CATEGORIES = ["ЦД", "Выплаты", "Прочее"]
PAGE = Path(__file__).parent / "miniapp" / "index.html"
LEAD_EDITABLE = {"full_name", "status", "due_at", "expense", "payout", "partner_reward", "notes",
                 "target_action", "url", "source", "phone", "tg_username", "cards"}
OFFER_FIELDS = {"name", "platform", "lead_type", "referral_url", "partner_reward", "client_payout",
                "target_action", "requires", "icon"}
NOTE_FIELDS = {"category", "title", "body"}
NUMERIC = {"expense", "payout", "partner_reward", "client_payout"}


def verify_init_data(init_data: str) -> dict | None:
    """Проверка подписи Telegram WebApp: данные действительны только при верном токене бота."""
    if not init_data or not settings.bot_token:
        return None
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received = pairs.pop("hash", "")
    check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", settings.bot_token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not received or not hmac.compare_digest(expected, received):
        return None
    if time.time() - int(pairs.get("auth_date", 0)) > 86400:
        return None
    try:
        return json.loads(pairs.get("user", "{}"))
    except json.JSONDecodeError:
        return None


def parse_num(v) -> float:
    return float(str(v if v not in (None, "") else 0).replace(" ", "").replace(",", "."))


def parse_dt(v):
    return datetime.fromisoformat(v) if v else None


def as_list(v) -> str:
    """Список карт/требований хранится строкой через запятую."""
    if isinstance(v, list):
        return ",".join(x.strip() for x in v if x and str(x).strip())
    return (v or "").strip()


def split_list(s) -> list[str]:
    return [x for x in (s or "").split(",") if x]


def clean_phone(v) -> str:
    return re.sub(r"[^\d+]", "", v or "")


def clean_username(v) -> str:
    return (v or "").strip().lstrip("@").strip()


def lead_json(x) -> dict:
    partner, payout, expense = x.partner_reward or 0, x.payout or 0, x.expense or 0
    return {
        "id": x.id, "offer_id": x.offer_id, "platform": x.platform, "lead_type": x.lead_type,
        "offer": x.offer, "url": x.url, "full_name": x.full_name, "payout": payout,
        "partner_reward": partner, "expense": expense, "target_action": x.target_action,
        "status": x.status, "due_at": x.due_at.isoformat(timespec="minutes") if x.due_at else None,
        "notes": x.notes, "source": x.source or "", "phone": x.phone or "",
        "tg_username": x.tg_username or "", "cards": split_list(x.cards),
        "profit": partner - payout - expense, "created_at": x.created_at.isoformat(),
    }


def offer_json(o) -> dict:
    return {
        "id": o.id, "platform": o.platform, "lead_type": o.lead_type, "name": o.name,
        "referral_url": o.referral_url, "partner_reward": o.partner_reward,
        "client_payout": o.client_payout, "target_action": o.target_action,
        "requires": split_list(o.requires), "icon": o.icon or "🏦",
    }


def note_json(n) -> dict:
    return {"id": n.id, "category": n.category, "title": n.title, "body": n.body}


@web.middleware
async def errors(request, handler):
    try:
        return await handler(request)
    except web.HTTPException:
        raise
    except (ValueError, TypeError, KeyError) as exc:
        return web.json_response({"error": f"Неверные данные: {exc}"}, status=400)


@web.middleware
async def owner_only(request, handler):
    if request.path.startswith("/api/"):
        user = verify_init_data(request.headers.get("X-Init-Data", ""))
        if not user or settings.owner_telegram_id is None or user.get("id") != settings.owner_telegram_id:
            return web.json_response({"error": "Доступ только владельцу. Откройте приложение из Telegram."}, status=403)
        request["uid"] = user["id"]
    return await handler(request)


async def index(request):
    return web.FileResponse(PAGE, headers={"Cache-Control": "no-store"})


async def list_leads(request):
    return web.json_response([lead_json(x) for x in await db.list_leads(request["uid"], limit=5000)])


async def create_lead(request):
    uid = request["uid"]
    d = await request.json()
    offer = await db.get_offer(uid, int(d["offer_id"]))
    if not offer:
        return web.json_response({"error": "Оффер не найден"}, status=400)
    name = (d.get("full_name") or "").strip()
    x = await db.add_lead(
        uid, offer_id=offer.id, platform=offer.platform, lead_type=offer.lead_type, offer=offer.name,
        url=offer.referral_url, full_name=name,
        payout=0.0 if name.lower() == "я" else offer.client_payout,
        partner_reward=offer.partner_reward, expense=parse_num(d.get("expense")),
        target_action=offer.target_action, status="В работе",
        due_at=parse_dt(d.get("due_at")), notes=(d.get("notes") or "").strip(),
        source=(d.get("source") or "").strip(), phone=clean_phone(d.get("phone")),
        tg_username=clean_username(d.get("tg_username")), cards=as_list(d.get("cards")),
    )
    return web.json_response(lead_json(x))


async def patch_lead(request):
    uid = request["uid"]
    d = await request.json()
    values = {}
    for key, value in d.items():
        if key not in LEAD_EDITABLE:
            continue
        if key == "status":
            if value not in STATUSES:
                raise ValueError("неизвестный статус")
            values[key] = value
        elif key == "due_at":
            values[key] = parse_dt(value)
        elif key in NUMERIC:
            values[key] = parse_num(value)
        elif key == "phone":
            values[key] = clean_phone(value)
        elif key == "tg_username":
            values[key] = clean_username(value)
        elif key == "cards":
            values[key] = as_list(value)
        else:
            values[key] = (value or "").strip()
    # Клиент «Я»: выплаты клиенту нет, если выплату явно не меняли
    if values.get("full_name", "").lower() == "я" and "payout" not in d:
        values["payout"] = 0.0
    x = await db.update_lead(uid, int(request.match_info["id"]), **values)
    if not x:
        return web.json_response({"error": "Лид не найден"}, status=404)
    return web.json_response(lead_json(x))


async def remind(request):
    uid = request["uid"]
    d = await request.json()
    x = await db.get_lead(uid, int(request.match_info["id"]))
    if not x:
        return web.json_response({"error": "Лид не найден"}, status=404)
    when = parse_dt(d.get("at"))
    if not when:
        raise ValueError("укажите дату напоминания")
    text = (d.get("text") or "").strip() or "Напоминание по лиду"
    await request.app["schedule_reminder"](x, uid, when, text)
    return web.json_response({"ok": True})


async def list_offers(request):
    return web.json_response([offer_json(o) for o in await db.list_offers(request["uid"])])


async def create_offer(request):
    uid = request["uid"]
    d = await request.json()
    o = await db.add_offer(
        uid, platform=(d.get("platform") or "").strip(), lead_type=(d.get("lead_type") or "РКО").strip(),
        name=(d.get("name") or "").strip(), referral_url=(d.get("referral_url") or "").strip(),
        partner_reward=parse_num(d.get("partner_reward")), client_payout=parse_num(d.get("client_payout")),
        target_action=(d.get("target_action") or "").strip(), requires=as_list(d.get("requires")),
        icon=(d.get("icon") or "🏦").strip()[:8],
    )
    return web.json_response(offer_json(o))


async def patch_offer(request):
    uid = request["uid"]
    d = await request.json()
    values = {}
    for key, value in d.items():
        if key not in OFFER_FIELDS:
            continue
        if key in NUMERIC:
            values[key] = parse_num(value)
        elif key == "requires":
            values[key] = as_list(value)
        elif key == "icon":
            values[key] = (value or "🏦").strip()[:8]
        else:
            values[key] = (value or "").strip()
    o = await db.update_offer(uid, int(request.match_info["id"]), **values)
    if not o:
        return web.json_response({"error": "Оффер не найден"}, status=404)
    return web.json_response(offer_json(o))


async def delete_offer(request):
    """Мягкое удаление: оффер скрывается, а лиды, которые на него ссылаются, остаются."""
    o = await db.update_offer(request["uid"], int(request.match_info["id"]), active=False)
    if not o:
        return web.json_response({"error": "Оффер не найден"}, status=404)
    return web.json_response({"ok": True})


async def list_notes(request):
    return web.json_response([note_json(n) for n in await db.list_notes(request["uid"])])


async def create_note(request):
    d = await request.json()
    category = d.get("category") if d.get("category") in NOTE_CATEGORIES else "Прочее"
    n = await db.add_note(request["uid"], category=category,
                          title=(d.get("title") or "").strip() or "Без названия",
                          body=(d.get("body") or "").strip())
    return web.json_response(note_json(n))


async def patch_note(request):
    d = await request.json()
    values = {k: (v or "").strip() for k, v in d.items() if k in NOTE_FIELDS}
    if "category" in values and values["category"] not in NOTE_CATEGORIES:
        values["category"] = "Прочее"
    n = await db.update_note(request["uid"], int(request.match_info["id"]), **values)
    if not n:
        return web.json_response({"error": "Заметка не найдена"}, status=404)
    return web.json_response(note_json(n))


async def delete_note(request):
    ok = await db.delete_note(request["uid"], int(request.match_info["id"]))
    if not ok:
        return web.json_response({"error": "Заметка не найдена"}, status=404)
    return web.json_response({"ok": True})


def make_app(schedule_reminder) -> web.Application:
    app = web.Application(middlewares=[errors, owner_only])
    app["schedule_reminder"] = schedule_reminder
    app.router.add_get("/", index)
    app.router.add_get("/api/leads", list_leads)
    app.router.add_post("/api/leads", create_lead)
    app.router.add_patch(r"/api/leads/{id:\d+}", patch_lead)
    app.router.add_post(r"/api/leads/{id:\d+}/remind", remind)
    app.router.add_get("/api/offers", list_offers)
    app.router.add_post("/api/offers", create_offer)
    app.router.add_patch(r"/api/offers/{id:\d+}", patch_offer)
    app.router.add_delete(r"/api/offers/{id:\d+}", delete_offer)
    app.router.add_get("/api/notes", list_notes)
    app.router.add_post("/api/notes", create_note)
    app.router.add_patch(r"/api/notes/{id:\d+}", patch_note)
    app.router.add_delete(r"/api/notes/{id:\d+}", delete_note)
    return app
