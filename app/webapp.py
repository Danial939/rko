import asyncio
import base64
import hashlib
import hmac
import json
import re
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl

import aiohttp
from aiohttp import web

from . import database as db
from .ai import ask_ai
from .config import settings

STATUSES = ["Переход", "В работе", "Ожидание выплаты", "Завершен", "Отказ"]
NOTE_CATEGORIES = ["ЦД", "Выплаты", "Прочее"]
PAGE = Path(__file__).parent / "miniapp" / "index.html"
LEAD_EDITABLE = {"full_name", "status", "due_at", "expense", "payout", "partner_reward", "notes",
                 "target_action", "url", "partner_url", "source", "phone", "tg_username", "cards"}
OFFER_FIELDS = {"name", "platform", "lead_type", "referral_url", "partner_url", "partner_reward", "client_payout",
                "target_action", "requires", "icon"}
NOTE_FIELDS = {"category", "title", "body"}
NUMERIC = {"expense", "payout", "partner_reward", "client_payout"}
# Логотипы берутся из репозитория melpnz/rblp (тёмная версия, цветной кружок).
# Файл скачивается на сервер только при сохранении оффера, в приложении сторонних ссылок нет.
LOGO_URL = "https://raw.githubusercontent.com/melpnz/rblp/master/dark/png/icon%20%2B%20colored%20background/{slug}.png"
LOGOS = [
    ("alfabank", "Альфа-Банк"), ("tbank", "Т-Банк"), ("vtb", "ВТБ"), ("sberbank", "Сбербанк"),
    ("ozon", "ОЗОН Банк"), ("psbank", "Промсвязьбанк"), ("raiffeisen", "Райффайзен"),
    ("gazprombank", "ГПБ"), ("open", "Открытие"), ("rosbank", "РосБанк"), ("pochtabank", "Почта Банк"),
    ("mkb", "МКБ"), ("tochka", "Точка"), ("sovcombank", "Совкомбанк"), ("rencredit", "Ренессанс Кредит"),
    ("homecredit", "ХКФ Банк"), ("rsb", "Русский Стандарт"), ("uralsib", "Уралсиб"),
    ("modulbank", "Модульбанк"), ("yoomoney", "ЮMoney"), ("yandex", "Яндекс"), ("wb-bank", "Вайлдберриз"),
    ("akbars", "Ак Барс"), ("lockobank", "Локо"), ("oney", "Оней"), ("mtsbank", "МТС"), ("domrfbank", "ДОМ.РФ"),
    ("rshb", "Россельхозбанк"), ("sbp", "СБП"), ("otpbank", "ОТП"), ("bcs-bank", "БКС"),
    ("kontur-bank", "Контур.Банк"), ("ubrr", "УБРиР"), ("rncb", "РНКБ"), ("qiwibank", "Киви"),
    ("ingobank", "Ингосстрах"), ("avangard", "Авангард"), ("ing", "ИНГ Банк"), ("citibank", "Ситибанк"),
]
LOGO_SLUGS = {slug for slug, _ in LOGOS}
ALIASES = {"client_payout": "payout", "reward": "partner_reward", "client": "full_name",
           "cd": "target_action", "link": "url", "bank_cards": "cards", "deadline": "due_at"}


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
    try:
        age = time.time() - int(pairs.get("auth_date", 0))
        user = json.loads(pairs.get("user", "{}"))
    except (ValueError, TypeError):
        return None
    if not -60 <= age <= 86400 or not isinstance(user, dict):
        return None
    if type(user.get("id")) is not int or user["id"] <= 0:
        return None
    return user


def parse_num(v) -> float:
    return float(str(v if v not in (None, "") else 0).replace(" ", "").replace(",", "."))


def parse_dt(v):
    return datetime.fromisoformat(v) if v else None


def as_list(v) -> str:
    if isinstance(v, list):
        return ",".join(x.strip() for x in v if x and str(x).strip())
    return (v or "").strip()


def split_list(s) -> list[str]:
    return [x for x in (s or "").split(",") if x]


def clean_phone(v) -> str:
    return re.sub(r"[^\d+]", "", v or "")


def clean_username(v) -> str:
    return (v or "").strip().lstrip("@").strip()


def lead_values(d: dict) -> dict:
    """Переводит данные от мини-аппа или помощника в поля лида. Неизвестные поля пропускаются."""
    values = {}
    for raw_key, value in d.items():
        key = ALIASES.get(raw_key, raw_key)
        if key not in LEAD_EDITABLE:
            continue
        if key == "status":
            if value not in STATUSES:
                raise ValueError(f"неизвестный статус «{value}»")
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
    if values.get("full_name", "").lower() == "я" and "payout" not in values:
        values["payout"] = 0.0
    return values


OFFER_ALIASES = {"reward": "partner_reward", "cd": "target_action", "link": "referral_url", "payout": "client_payout", "logo": "logo_slug"}


def offer_values(d: dict) -> dict:
    values = {}
    for key, value in d.items():
        key = OFFER_ALIASES.get(key, key)
        if key not in OFFER_FIELDS:
            continue
        if key in NUMERIC:
            values[key] = parse_num(value)
        elif key == "requires":
            values[key] = as_list(value)
        elif key == "icon":
            values[key] = (value or "🏦").strip()[:8]
        elif key == "logo_slug":
            values[key] = (value or "").strip() if (value or "").strip() in LOGO_SLUGS else ""
        else:
            values[key] = (value or "").strip()
    return values


def valid_upload(v) -> bool:
    """Свой логотип, загруженный в форме оффера: картинка до ~300 КБ."""
    return isinstance(v, str) and v.startswith("data:image/") and len(v) <= 400_000


async def fetch_logo(slug: str) -> str:
    """Скачивает логотип один раз и возвращает data-URL. При ошибке — пустая строка (покажем букву)."""
    if not slug:
        return ""
    try:
        timeout = aiohttp.ClientTimeout(total=10)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(LOGO_URL.format(slug=slug)) as r:
                if r.status != 200:
                    return ""
                data = await r.read()
                if len(data) > 300_000:
                    return ""
                return "data:image/png;base64," + base64.b64encode(data).decode()
    except (aiohttp.ClientError, TimeoutError):
        return ""


def lead_json(x) -> dict:
    partner, payout, expense = x.partner_reward or 0, x.payout or 0, x.expense or 0
    return {
        "id": x.id, "offer_id": x.offer_id, "platform": x.platform, "lead_type": x.lead_type,
        "offer": x.offer, "url": x.url, "partner_url": x.partner_url or "", "full_name": x.full_name, "payout": payout,
        "partner_reward": partner, "expense": expense, "target_action": x.target_action,
        "status": x.status, "due_at": x.due_at.isoformat(timespec="minutes") if x.due_at else None,
        "notes": x.notes, "source": x.source or "", "phone": x.phone or "",
        "tg_username": x.tg_username or "", "cards": split_list(x.cards),
        "profit": partner - payout - expense, "created_at": x.created_at.isoformat(),
    }


def offer_json(o) -> dict:
    return {
        "id": o.id, "active": bool(o.active), "platform": o.platform, "lead_type": o.lead_type, "name": o.name,
        "referral_url": o.referral_url, "partner_url": o.partner_url or "", "partner_reward": o.partner_reward,
        "client_payout": o.client_payout, "target_action": o.target_action,
        "requires": split_list(o.requires), "icon": o.icon or "",
        "logo_slug": o.logo_slug or "", "logo": o.logo_data or "",
    }


def note_json(n) -> dict:
    return {"id": n.id, "category": n.category, "title": n.title, "body": n.body}


async def create_lead_from(uid: int, d: dict):
    offer = await db.get_offer(uid, int(d["offer_id"]))
    if not offer:
        raise ValueError("оффер не найден")
    name = (d.get("full_name") or "").strip()
    return await db.add_lead(
        uid, offer_id=offer.id, platform=offer.platform, lead_type=offer.lead_type, offer=offer.name,
        url=offer.referral_url, partner_url=offer.partner_url or "", full_name=name,
        payout=0.0 if name.lower() == "я" else offer.client_payout,
        partner_reward=offer.partner_reward, expense=parse_num(d.get("expense")),
        target_action=offer.target_action, status="В работе",
        due_at=parse_dt(d.get("due_at")), notes=(d.get("notes") or "").strip(),
        source=(d.get("source") or "").strip(), phone=clean_phone(d.get("phone")),
        tg_username=clean_username(d.get("tg_username")), cards=as_list(d.get("cards")),
    )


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
    x = await create_lead_from(request["uid"], await request.json())
    return web.json_response(lead_json(x))


async def patch_lead(request):
    x = await db.update_lead(request["uid"], int(request.match_info["id"]), **lead_values(await request.json()))
    if not x:
        return web.json_response({"error": "Лид не найден"}, status=404)
    return web.json_response(lead_json(x))


async def delete_lead(request):
    ok = await db.delete_lead(request["uid"], int(request.match_info["id"]))
    if not ok:
        return web.json_response({"error": "Лид не найден"}, status=404)
    return web.json_response({"ok": True})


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


async def list_logos(request):
    return web.json_response([{"slug": slug, "name": name, "url": LOGO_URL.format(slug=slug)} for slug, name in LOGOS])


async def create_offer(request):
    d = await request.json()
    v = offer_values(d)
    if valid_upload(d.get("logo_data")):
        v["logo_slug"], v["logo_data"] = "", d["logo_data"]
    else:
        v["logo_data"] = await fetch_logo(v.get("logo_slug", ""))
    o = await db.add_offer(
        request["uid"], platform=v.get("platform", ""), lead_type=v.get("lead_type") or "РКО",
        name=v.get("name", ""), referral_url=v.get("referral_url", ""), partner_url=v.get("partner_url", ""),
        partner_reward=v.get("partner_reward", 0.0), client_payout=v.get("client_payout", 0.0),
        target_action=v.get("target_action", ""), requires=v.get("requires", ""), icon="",
        logo_slug=v.get("logo_slug", ""), logo_data=v["logo_data"],
    )
    from .storefront import prepare_owner_drafts
    await prepare_owner_drafts(request["uid"])
    return web.json_response(offer_json(o))


async def get_offer(request):
    o = await db.get_offer(request["uid"], int(request.match_info["id"]))
    if not o:
        return web.json_response({"error": "Оффер не найден"}, status=404)
    return web.json_response(offer_json(o))


async def patch_offer(request):
    body = await request.json()
    v = offer_values(body)
    v.pop("icon", None)
    if body.get("activate") is True:
        ident = int(request.match_info["id"])
        current = await db.get_offer(request["uid"], ident)
        if not current:
            return web.json_response({"error": "Оффер не найден"}, status=404)
        if not current.active:
            drafts = await db.list_rko_drafts(request["uid"])
            if not any(d["id"] == ident for d in drafts):
                return web.json_response({"error": "Это не черновик RKO Group"}, status=400)
        if not (v.get("name", current.name) or "").strip():
            return web.json_response({"error": "Введите название"}, status=400)
        v["active"] = True
    if valid_upload(body.get("logo_data")):
        v["logo_slug"], v["logo_data"] = "", body["logo_data"]
    elif "logo_slug" in v:
        v["logo_data"] = await fetch_logo(v["logo_slug"])
    o = await db.update_offer(request["uid"], int(request.match_info["id"]), **v)
    if not o:
        return web.json_response({"error": "Оффер не найден"}, status=404)
    if o.active:
        from .storefront import prepare_owner_drafts
        await prepare_owner_drafts(request["uid"])
    return web.json_response(offer_json(o))


async def delete_offer(request):
    """Мягкое удаление: оффер скрывается, лиды по нему остаются."""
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


async def send_backup(request):
    await request.app["send_backup"]()
    return web.json_response({"ok": True})


async def assistant(request):
    """Помощник: отвечает и предлагает изменения. Ничего не меняет без подтверждения."""
    uid = request["uid"]
    d = await request.json()
    text = (d.get("message") or "").strip()
    if not text:
        raise ValueError("пустое сообщение")
    offers = await db.list_offers(uid)
    leads = await db.list_leads(uid, limit=500)
    ctx = "Офферы:\n" + "\n".join(
        f"#{o.id} {o.name} | {o.platform} | {o.lead_type} | вознаграждение {o.partner_reward} | выплата клиенту {o.client_payout} | банки: {o.requires or 'без ограничений'}"
        for o in offers) + "\n\nЛиды:\n" + "\n".join(
        f"#{x.id} {x.full_name or 'без имени'} | оффер {x.offer} ({x.platform}) | статус {x.status} | срок {x.due_at or '-'} | "
        f"выплата {x.payout} | вознаграждение {x.partner_reward} | расход {x.expense} | источник {x.source or '-'} | "
        f"банки клиента {x.cards or '-'} | заметка {x.notes or '-'}" for x in leads)
    result = await ask_ai(text, ctx, (d.get("history") or "")[-2000:])
    return web.json_response({"reply": result.get("reply", ""), "proposal": result.get("proposal")})


async def assistant_apply(request):
    uid = request["uid"]
    p = (await request.json()).get("proposal") or {}
    kind, fields = p.get("kind"), p.get("fields") or {}
    if kind == "update_lead":
        if not p.get("lead_id"):
            raise ValueError("не указан номер лида")
        x = await db.update_lead(uid, int(p["lead_id"]), **lead_values(fields))
        if not x:
            raise ValueError("лид не найден")
        return web.json_response({"text": f"Лид #{x.id} обновлён"})
    if kind == "create_lead":
        x = await create_lead_from(uid, {**fields, "offer_id": p.get("offer_id")})
        return web.json_response({"text": f"Лид #{x.id} создан"})
    if kind == "create_offer":
        o = await db.add_offer(uid, platform=fields.get("platform", ""), lead_type=fields.get("lead_type", "РКО"),
                               name=fields.get("name", ""), referral_url=fields.get("referral_url", ""),
                               partner_reward=parse_num(fields.get("partner_reward")),
                               client_payout=parse_num(fields.get("client_payout")),
                               target_action=fields.get("target_action", ""), requires=as_list(fields.get("requires")), icon="")
        return web.json_response({"text": f"Оффер «{o.name}» создан"})
    raise ValueError("это предложение нельзя применить автоматически")


async def backup_file(request):
    """Download a verified snapshot, never the changing live database or WAL."""
    from tempfile import TemporaryDirectory
    from .backup import snapshot_sqlite
    source = settings.database_url.split(":///", 1)[1]
    with TemporaryDirectory(prefix="rko-web-backup-") as directory:
        path = Path(directory) / "rko_manager.db"
        await asyncio.to_thread(snapshot_sqlite, source, str(path))
        response = web.StreamResponse(headers={
            "Content-Disposition": "attachment; filename=rko_manager.db",
            "Content-Type": "application/octet-stream",
            "Content-Length": str(path.stat().st_size),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        })
        await response.prepare(request)
        with path.open("rb") as stream:
            while chunk := await asyncio.to_thread(stream.read, 256 * 1024):
                await response.write(chunk)
        await response.write_eof()
        return response


def make_app(schedule_reminder, send_backup_fn) -> web.Application:
    app = web.Application(middlewares=[errors, owner_only])
    app["schedule_reminder"] = schedule_reminder
    app["send_backup"] = send_backup_fn
    app.router.add_get("/", index)
    app.router.add_get("/api/leads", list_leads)
    app.router.add_post("/api/leads", create_lead)
    app.router.add_patch(r"/api/leads/{id:\d+}", patch_lead)
    app.router.add_delete(r"/api/leads/{id:\d+}", delete_lead)
    app.router.add_post(r"/api/leads/{id:\d+}/remind", remind)
    app.router.add_get("/api/offers", list_offers)
    app.router.add_get("/api/logos", list_logos)
    app.router.add_post("/api/offers", create_offer)
    app.router.add_get(r"/api/offers/{id:\d+}", get_offer)
    app.router.add_patch(r"/api/offers/{id:\d+}", patch_offer)
    app.router.add_delete(r"/api/offers/{id:\d+}", delete_offer)
    app.router.add_get("/api/notes", list_notes)
    app.router.add_post("/api/notes", create_note)
    app.router.add_patch(r"/api/notes/{id:\d+}", patch_note)
    app.router.add_delete(r"/api/notes/{id:\d+}", delete_note)
    app.router.add_post("/api/backup/send", send_backup)
    app.router.add_get("/api/backup", backup_file, allow_head=False)
    app.router.add_post("/api/assistant", assistant)
    app.router.add_post("/api/assistant/apply", assistant_apply)
    from .storefront import register
    register(app)
    return app
