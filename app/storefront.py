"""Public offer projection, separate from private CRM economics."""
import asyncio
import base64
import binascii
import json
import logging
from urllib.parse import urlsplit, unquote
from pathlib import Path
from aiohttp import web
from sqlalchemy import text
from . import database as db
from .config import settings
from . import client_bot, storefront_analytics, storefront_loan, storefront_tracking

CARD_COLUMNS = {
    "public_title": "TEXT NOT NULL DEFAULT ''",
    "provider": "TEXT NOT NULL DEFAULT ''",
    "benefits_json": "TEXT NOT NULL DEFAULT '[]'",
    "conditions": "TEXT NOT NULL DEFAULT ''",
    "show_logo": "BOOLEAN NOT NULL DEFAULT FALSE",
    "source_url": "TEXT NOT NULL DEFAULT ''",
    "source_checked": "TEXT NOT NULL DEFAULT ''",
    "client_url": "TEXT NOT NULL DEFAULT ''",
    "rko_uuid": "TEXT NOT NULL DEFAULT ''",
    "public_logo_data": "TEXT NOT NULL DEFAULT ''",
    "loan_check_json": "TEXT NOT NULL DEFAULT '{}'",
}


def card_fields(row):
    try:
        benefits = json.loads(row.get("benefits_json") or "[]")
    except (ValueError, TypeError):
        benefits = []
    return {"public_title": row.get("public_title") or "", "provider": row.get("provider") or "",
            "benefits": [b for b in benefits if isinstance(b, str)][:5] if isinstance(benefits, list) else [],
            "conditions": row.get("conditions") or "", "show_logo": bool(row.get("show_logo"))}


def safe_raster(value):
    """Allow only bounded raster images already stored in the owner's CRM."""
    if not isinstance(value, str) or len(value) > 400000:
        return None
    prefix, sep, payload = value.partition(",")
    allowed = {"data:image/png;base64": "image/png", "data:image/jpeg;base64": "image/jpeg",
               "data:image/webp;base64": "image/webp"}
    if not sep or prefix not in allowed:
        return None
    try:
        raw = base64.b64decode(payload, validate=True)
    except (ValueError, binascii.Error):
        return None
    mime = allowed[prefix]
    if not raw or len(raw) > 300000:
        return None
    if mime == "image/png" and not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return None
    if mime == "image/jpeg" and not raw.startswith(b"\xff\xd8\xff"):
        return None
    if mime == "image/webp" and not (raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"):
        return None
    return raw, mime


async def init_storefront():
    async with db.engine.begin() as conn:
        await conn.execute(text("""CREATE TABLE IF NOT EXISTS storefront_offers (
            owner_id BIGINT NOT NULL, offer_id INTEGER NOT NULL,
            description TEXT NOT NULL, mode VARCHAR(12) NOT NULL,
            published BOOLEAN NOT NULL DEFAULT FALSE,
            PRIMARY KEY (owner_id, offer_id)
        )"""))
        columns = {row[1] for row in (await conn.execute(text("PRAGMA table_info(storefront_offers)"))).fetchall()}
        for name, definition in CARD_COLUMNS.items():
            if name not in columns:
                await conn.execute(text(f"ALTER TABLE storefront_offers ADD COLUMN {name} {definition}"))

def safe_url(value):
    try:
        u = urlsplit(value or "")
        return value if u.scheme == "https" and u.hostname and not u.username and not u.password else ""
    except ValueError:
        return ""

def client_link(value):
    """Client navigation only. Never fetch supplied URLs or publish a private RKO cabinet path."""
    if not isinstance(value, str) or len(value) > 2048 or any(ord(c) < 33 for c in value) or "\\" in value:
        return ""
    if not safe_url(value):
        return ""
    try:
        u = urlsplit(value)
        if u.port not in (None,443):
            return ""
    except ValueError:
        return ""
    host = u.hostname.lower().rstrip(".")
    if "." not in host or host.endswith((".local", ".internal")):
        return ""
    import ipaddress
    try:
        if not ipaddress.ip_address(host).is_global:
            return ""
    except ValueError:
        pass
    if host in ("rko-group.ru", "www.rko-group.ru") and unquote(u.path).lower().startswith(("/lk", "/api", "/spec")):
        return ""
    return value


def effective_client_link(offer, card):
    return client_link(card.get("client_url") or getattr(offer, "referral_url", ""))


async def rows(owner):
    async with db.Session() as session:
        result = await session.execute(text("SELECT offer_id, description, mode, published, public_title, provider, benefits_json, conditions, show_logo, source_url, source_checked, client_url, rko_uuid, public_logo_data, loan_check_json FROM storefront_offers WHERE owner_id=:owner"), {"owner": owner})
        return {r.offer_id: dict(r._mapping) for r in result}

def publication_issues(offer, card, ready):
    fields = card_fields(card)
    issues = []
    if not fields["public_title"].strip():
        issues.append("Нет публичного названия")
    if not (card.get("description") or "").strip():
        issues.append("Нет описания")
    if card.get("mode") == "direct" and not effective_client_link(offer, card):
        issues.append("Нет HTTPS-ссылки")
    if card.get("mode", "assisted") == "assisted" and not ready:
        issues.append("Клиентский бот недоступен")
    if storefront_loan.is_loan(getattr(offer,"lead_type",""),getattr(offer,"name","")) and storefront_loan.participation_conflict(storefront_loan.merge_explicit_crm_minima(storefront_loan.stored(card),getattr(offer,"target_action",""))):
        issues.append("Точный срок оффера несовместим с условиями участия")
    return issues


def card_logo(offer, row):
    return safe_raster(row.get("public_logo_data","")) or safe_raster(getattr(offer,"logo_data",""))


def admin_card(offer, saved):
    ready = client_bot.is_ready()
    row = saved or {}
    return {"id": offer.id, "name": offer.name, "platform": offer.platform, "category": offer.lead_type,
        "source_url": row.get("source_url", ""), "source_checked": row.get("source_checked", ""),
        "assisted_available": ready, "logo_available": card_logo(offer,row) is not None, "custom_logo": bool(safe_raster(row.get("public_logo_data",""))),
        "has_card": bool(saved), "direct_available": bool(effective_client_link(offer, row)),
        "client_url": row.get("client_url", ""), "crm_client_url": client_link(getattr(offer, "referral_url", "")),
        "rko_url": "https://rko-group.ru/lk/offer/"+row["rko_uuid"] if row.get("rko_uuid") else "",
        "publication_issues": publication_issues(offer, row, ready),
        "description": row.get("description", ""), "mode": row.get("mode", "assisted"),
        "published": bool(row.get("published")), **card_fields(row)}


async def admin_list(request):
    owner = request["uid"]
    saved = await rows(owner)
    return web.json_response([admin_card(o, saved.get(o.id)) for o in await db.list_offers(owner)],
                             headers={"Cache-Control": "no-store"})


async def admin_detail(request):
    owner = request["uid"]
    oid = int(request.match_info["id"])
    offer = await db.get_offer(owner, oid)
    if not offer or not offer.active:
        return web.json_response({"error": "Активный оффер не найден"}, status=404)
    saved = (await rows(owner)).get(oid)
    card = admin_card(offer, saved)
    from .storefront_sources import rko_offer_uuid
    if not card["rko_url"]:
        mappings = (await mapped_rko_uuids(owner)).get(oid, [])
        ident = mappings[0] if len(mappings)==1 else rko_offer_uuid(getattr(offer, "partner_url", ""))
        if ident:
            card["rko_url"] = "https://rko-group.ru/lk/offer/"+ident
    if not saved:
        suggestion = sourced_suggestion(offer)
        card.update({key: suggestion[key] for key in ("public_title", "provider", "description", "benefits", "conditions")})
        card["source_url"] = suggestion.get("source_url", "")
        card["source_checked"] = suggestion.get("source_checked", "")
        card["mode"] = suggestion["recommended_mode"]
    card["is_loan"] = storefront_loan.is_loan(offer.lead_type,offer.name)
    card["loan_check"] = storefront_loan.participation(storefront_loan.stored(saved or {}),card["is_loan"])
    card["loan_suggestion"] = storefront_loan.participation(storefront_loan.suggest(crm_action=getattr(offer,"target_action",""),loan=card["is_loan"]),card["is_loan"])
    if card["is_loan"]:
        card["loan_check"]=storefront_loan.participation(storefront_loan.merge_explicit_crm_minima(card["loan_check"],getattr(offer,"target_action","")))
    if offer.platform=="RKO Group":
        card["tracking"]=await storefront_tracking.configuration_state(owner,oid,saved or {},effective_client_link(offer,saved or {}))
    return web.json_response(card, headers={"Cache-Control": "no-store"})


def draft_suggestion(offer, provider=""):
    """Neutral editorial templates. Never publish or copy partner rates/internal instructions."""
    label = f"{offer.lead_type} {offer.name}".casefold()
    if any(k in label for k in ("регбиз", "регистрац", "открытие ип", "открытие ооо", "гос ключ", "госключ")):
        title = "Регистрация бизнеса"
        description = "Узнайте, как зарегистрировать бизнес и какие условия предлагает поставщик услуги."
        mode = "assisted"
    elif any(k in label for k in ("рко", "расчётн", "расчетн")):
        title = "Расчётный счёт для бизнеса"
        description = "Изучите условия открытия и обслуживания расчётного счёта для своего бизнеса."
        mode = "assisted"
    elif "дебет" in label:
        title = "Дебетовая карта"
        description = "Изучите условия выпуска и обслуживания карты для повседневных расходов."
        mode = "direct"
    elif "кредит" in label and "карт" in label:
        title = "Кредитная карта"
        description = "Ознакомьтесь со стоимостью кредита, тарифами и требованиями банка до оформления."
        mode = "direct"
    elif "карт" in label:
        title = "Банковская карта"
        description = "Изучите тарифы, условия использования и требования поставщика до оформления карты."
        mode = "direct"
    elif any(k in label for k in ("мфо", "микрозайм", "микрокредит", "займ", "заём")):
        title = "Заём"
        description = "Перед оформлением изучите полную стоимость займа, сроки и условия погашения."
        mode = "direct"
    elif "кредит" in label:
        title = "Кредит"
        description = "Ознакомьтесь с полной стоимостью кредита, сроком и условиями погашения."
        mode = "direct"
    else:
        title = "Финансовый продукт"
        description = "Ознакомьтесь с официальными условиями поставщика и выберите подходящий продукт."
        mode = "assisted"
    return {"public_title": title, "provider": provider[:100], "description": description,
            "recommended_mode": mode, "benefits": [], "conditions": "",
            "notice": "Черновик без подтверждённых тарифов или преимуществ. Проверьте название, поставщика, условия и право на публикацию."}


async def mapped_rko_uuids(owner):
    async with db.Session() as session:
        exists = (await session.execute(text("SELECT 1 FROM sqlite_master WHERE type='table' AND name='rko_imports'"))).scalar_one_or_none()
        if not exists:
            return {}
        result = await session.execute(text("""SELECT offer_id, external_uuid FROM rko_imports
            WHERE owner_id=:owner"""), {"owner": owner})
        mappings = {}
        for row in result.mappings():
            mappings.setdefault(row["offer_id"], []).append(row["external_uuid"])
        return mappings


async def review_rko(request):
    from .rko_group import scan_catalog, CatalogError
    owner = request["uid"]
    offers = await db.list_offers(owner)
    mappings = await mapped_rko_uuids(owner)
    relevant = {o.id: mappings.get(o.id, []) for o in offers if o.platform == "RKO Group"}
    if not any(relevant.values()):
        return web.json_response({"items":[{"id":oid,"status":"unmapped"} for oid in relevant],
                                  "complete": True, "scanned": 0}, headers={"Cache-Control":"no-store"})
    try:
        catalog, meta = await scan_catalog()
    except CatalogError as exc:
        return web.json_response({"error": str(exc)}, status=503)
    states = {str(item.get("uuid")):item.get("state") for item in catalog}
    items = []
    for oid, uuids in relevant.items():
        if not uuids:
            status = "unmapped"
        elif len(uuids) != 1:
            status = "ambiguous"
        elif uuids[0] not in states:
            status = "not_found" if meta["complete"] else "unknown"
        elif states[uuids[0]] == "open":
            status = "open"
        elif states[uuids[0]]:
            status = "inactive"
        else:
            status = "unknown"
        items.append({"id":oid,"status":status})
    return web.json_response({"items":items, **meta}, headers={"Cache-Control":"no-store"})


def sourced_suggestion(offer, item=None):
    from .webapp import LOGOS
    from .storefront_sources import advertiser_name, find_reference, category_reference, bank_identity
    provider = advertiser_name(item) or dict(LOGOS).get(offer.logo_slug or "", "")
    title = str(item.get("title") or "") if item else offer.name
    from .storefront_auto import product_context
    context = product_context(offer,item)
    bank = bank_identity(title,provider)
    if bank:
        provider = bank[1]
    suggestion = draft_suggestion(offer, provider)
    reference = find_reference(title, context, provider) or category_reference(title,context,provider)
    if reference:
        suggestion.update(reference)
        suggestion["notice"] = "Найдено точное название продукта и справка с официального сайта. Проверьте актуальные тарифы и соответствие партнёрской акции."
    elif item:
        if provider and provider.casefold() not in suggestion["public_title"].casefold():
            suggestion["public_title"] += " · "+provider[:80]
        suggestion["notice"] = "Название сопоставлено с открытым каталогом RKO. Поставщик уточнён; публичные преимущества требуют отдельного источника."
    return suggestion


async def suggest_card(request):
    from .rko_group import offer_detail, scan_catalog, CatalogError
    from .storefront_sources import match_catalog, rko_offer_uuid, rko_evidence, rko_candidate, rko_benefit_candidates, research_official_product, find_reference, category_reference
    owner = request["uid"]
    oid = int(request.match_info["id"])
    offer = await db.get_offer(owner, oid)
    if not offer or not offer.active:
        return web.json_response({"error": "Активный оффер не найден"}, status=404)
    explicit = ""
    include_logo = False
    automatic = False
    if getattr(request, "method", "GET") == "POST":
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"error":"Некорректный запрос"},status=400)
        if not isinstance(body,dict) or not isinstance(body.get("rko_url",""),str):
            return web.json_response({"error":"Укажите ссылку RKO Group"},status=400)
        include_logo = body.get("include_logo") is True
        automatic = body.get("automatic") is True
        explicit = body.get("rko_url","").strip()
        if explicit and not rko_offer_uuid(explicit):
            return web.json_response({"error":"Нужна ссылка https://rko-group.ru/lk/offer/UUID или UUID оффера"},status=400)
    saved = (await rows(owner)).get(oid,{})
    item, notice = None, ""
    mappings = (await mapped_rko_uuids(owner)).get(oid, [])
    ident = rko_offer_uuid(explicit) or saved.get("rko_uuid") or rko_offer_uuid(getattr(offer,"partner_url","")) or (mappings[0] if len(mappings)==1 else "")
    if len(mappings)>1 or (ident and mappings and ident not in mappings):
        return web.json_response({"error":"Ссылка относится к другому офферу RKO; проверьте привязку CRM"},status=409)
    if ident or offer.platform == "RKO Group":
        try:
            if not ident:
                catalog, meta = await scan_catalog()
                matched = match_catalog(offer, [], catalog, meta["complete"])
                if not matched and automatic:
                    from .storefront_auto import match_by_referral
                    matched=await match_by_referral(offer,saved,catalog,meta["complete"])
                ident = str(matched["uuid"]) if matched else ""
            if ident:
                data = await offer_detail(ident)
                item = match_catalog(offer,[ident],[data] if isinstance(data,dict) else [],True)
            if not item:
                if explicit:
                    return web.json_response({"error":"Оффер по ссылке не найден или закрыт"},status=409)
                notice = "Не удалось подтвердить активный оффер RKO. "
        except CatalogError:
            if explicit:
                return web.json_response({"error":"Не удалось получить карточку RKO Group"},status=503)
            notice = "Каталог RKO недоступен. "
    if automatic and explicit and item:
        from .storefront_sources import normalized, advertiser_name
        bound = ident in mappings or saved.get("rko_uuid")==ident or rko_offer_uuid(getattr(offer,"partner_url",""))==ident
        if not bound and normalized(offer.name)!=normalized(item.get("title")):
            incoming=find_reference(str(item.get("title") or ""),offer.lead_type,advertiser_name(item))
            existing=find_reference(offer.name,offer.lead_type,advertiser_name(item))
            from .storefront_auto import resolve_client_link
            referral=effective_client_link(offer,saved)
            verified=bool(referral and (await resolve_client_link(item,referral))[1])
            if not verified and (not incoming or not existing or incoming["source_url"]!=existing["source_url"]):
                return web.json_response({"error":"Ссылка относится к другому названию. Используйте «Добавить по ссылке RKO» в списке офферов, чтобы найти или создать правильную карточку."},status=409)
    result = sourced_suggestion(offer,item)
    from .storefront_ai import reference_facts
    from .storefront_auto import product_context
    public_reference=find_reference(str(item.get("title") or "") if item else offer.name,product_context(offer,item),result["provider"]) or category_reference(str(item.get("title") or "") if item else offer.name,product_context(offer,item),result["provider"])
    public_ai_facts=reference_facts(public_reference)
    if item:
        evidence = rko_evidence(item)
        result["rko_evidence"] = evidence
        result["rko_url"] = "https://rko-group.ru/lk/offer/"+ident
        result["rko_title"] = evidence["title"]
        from .storefront_auto import product_context
        context=product_context(offer,item)
        reference = find_reference(evidence["title"], context, result["provider"]) or category_reference(evidence["title"],context,result["provider"])
        if not reference:
            candidate = rko_candidate(evidence)
            if candidate:
                result["description"] = candidate
            benefits = rko_benefit_candidates(evidence)
            if benefits:
                result["benefits"] = benefits
        # Exact offer content is authoritative for card preparation. Supplemental
        # search is only useful when that content lacks enough material facts.
        from .storefront_ai import rko_product_facts, make_candidates, material, compatible_product
        local_facts=[f for f in rko_product_facts(evidence) if compatible_product(f,context)]
        local_kinds={x["kind"] for x in make_candidates([],local_facts) if material(x)}
        # A category page contains several products. Do not mix their promotional terms.
        if len(local_kinds)>=4:
            research={"web_sources":[],"web_status":"rko_sufficient"}
        elif reference and reference.get("category_reference"):
            research={"web_sources":[{"url":reference["source_url"],"title":reference["provider"]+" · официальный сайт","description":""}],"web_status":"official_category"}
        else:
            research = await research_official_product(evidence["title"],context,result["provider"],reference)
        # The full set of verified public facts stays on the server. Never pass raw RKO evidence to the gateway.
        live_facts=research.pop("_public_ai_facts",[])
        # Prefer current official facts to static reference copy; never merge conflicting tariffs.
        if live_facts:
            public_ai_facts=list(dict.fromkeys(live_facts))
        result.update({k:v for k,v in research.items() if k not in ("official_benefits","provider","source_url")})
        if research.get("source_url") and research.get("provider") and not reference:
            result.update(provider=research["provider"],source_url=research["source_url"])
        if research.get("official_benefits"):
            result["benefits"] = list(dict.fromkeys([*result["benefits"],*research["official_benefits"]]))[:5]
            result["provider"] = research["provider"]
            result["source_url"] = research["source_url"]
            if not reference and any(k in offer.lead_type.casefold() for k in ("мфо","заём","заем","займ","микрокредит")):
                if "Подача заявки онлайн" in research["official_benefits"]:
                    result["public_title"] = "Онлайн-заём · "+research["provider"]
                    result["description"] = "Заявка на потребительский заём оформляется онлайн. Сумма, срок и стоимость определяются индивидуальными условиями договора."
                result["conditions"] = "Перед подписанием договора изучите полную стоимость займа, проценты, срок погашения и дополнительные услуги. Оценивайте свои финансовые возможности и риски."
            result["notice"] = "Оффер RKO найден. Добавлены преимущества из официальной страницы. Проверьте соответствие акции и итоговые условия."
        elif reference:
            result["notice"] = "Оффер RKO найден. Добавлены подтверждённые характеристики банка; условия конкретного тарифа не подменяются."
        elif result["benefits"]:
            result["notice"] = "Оффер RKO найден. Подготовлены преимущества из описания RKO; сверьте их с условиями для клиента."
        else:
            result["notice"] = "Оффер RKO найден. Описание получено; конкретные преимущества пока не подтверждены."
    if notice:
        result["notice"] = notice + result["notice"]
    from .storefront_sources import concise_card_copy
    result["customer_copy"] = concise_card_copy(result, offer.lead_type)
    is_loan = storefront_loan.is_loan(offer.lead_type,offer.name)
    result["loan_suggestion"] = storefront_loan.suggest(item,getattr(offer,"target_action",""),loan=is_loan)
    if is_loan and result.get("source_url")=="https://boostra.ru/" and result.get("provider")=="Boostra":
        result["loan_suggestion"]["borrower"] = "Возраст от 18 лет, паспорт РФ, телефон и именная банковская карта."
    if automatic:
        from .storefront_auto import prepare
        if is_loan and result.get("source_url")=="https://moneyman.ru/" and result.get("provider")=="MoneyMan":
            result["loan_suggestion"]["borrower"] = "Гражданство РФ, паспорт РФ, возраст от 18 до 70 лет (для обычного потребительского займа; уточните возраст на дату погашения по правилам МФО)."
        result = await prepare(result,item,offer,saved,public_ai_facts=public_ai_facts)
        logging.getLogger(__name__).info("Card generation: exact_rko=%s source_facts=%d benefits=%d ai=%s",bool(item),result.get("product_evidence_count",0),len(result["customer_copy"].get("benefits",[])),result.get("ai_status","unknown"))
    if include_logo and not card_logo(offer,saved):
        from .storefront_logos import suggest_logo
        from .storefront_sources import advertiser_name
        logo = await suggest_logo(offer, advertiser_name(item))
        if safe_raster(logo):
            result["suggested_logo_data"] = logo
    return web.json_response(result, headers={"Cache-Control":"no-store"})


async def from_link(request):
    """Resolve or import an active RKO offer using the exact UUID; never publish."""
    from .rko_group import offer_detail, CatalogError
    from .storefront_sources import rko_offer_uuid, normalized, plain
    from .storefront_loan import _action_texts
    owner=request["uid"]
    data=await request.json()
    ident=rko_offer_uuid(data.get("rko_url","")) if isinstance(data,dict) else ""
    if not ident:
        from urllib.parse import urlsplit
        short=client_link(data.get("rko_url","")) if isinstance(data,dict) else ""
        if short:
            u=urlsplit(short)
            if u.hostname in ("rko-group.ru","www.rko-group.ru") and u.path.startswith("/s/"):
                saved=await rows(owner)
                mapped=await mapped_rko_uuids(owner)
                found=[o for o in await db.list_offers(owner) if o.active and o.platform=="RKO Group" and effective_client_link(o,saved.get(o.id,{}))==short]
                if len(found)==1:
                    oid=found[0].id
                    ids=mapped.get(oid,[])
                    if len(ids)>1:
                        return web.json_response({"error":"Найдены конфликтующие привязки RKO"},status=409)
                    known=saved.get(oid,{}).get("rko_uuid") or (ids[0] if ids else rko_offer_uuid(found[0].partner_url))
                    return web.json_response({"id":oid,"rko_url":"https://rko-group.ru/lk/offer/"+known if known else ""},headers={"Cache-Control":"no-store"})
        return web.json_response({"error":"Вставьте ссылку на карточку оффера RKO Group; короткая ссылка подходит, если она уже сохранена в CRM"},status=400)
    try:
        item=await offer_detail(ident)
    except CatalogError:
        return web.json_response({"error":"RKO не вернул данные оффера. Повторите позже."},status=503)
    if not isinstance(item,dict) or str(item.get("uuid"))!=ident or item.get("state")!="open" or not plain(item.get("title"),160):
        return web.json_response({"error":"Оффер не найден или закрыт"},status=409)
    saved=await rows(owner)
    mapped=await mapped_rko_uuids(owner)
    offers=await db.list_offers(owner)
    matches=[o for o in offers if o.platform=="RKO Group" and (ident in mapped.get(o.id,[]) or saved.get(o.id,{}).get("rko_uuid")==ident or rko_offer_uuid(o.partner_url)==ident)]
    if not matches:
        matches=[o for o in offers if o.platform=="RKO Group" and not mapped.get(o.id) and not saved.get(o.id,{}).get("rko_uuid") and not rko_offer_uuid(o.partner_url) and normalized(o.name)==normalized(item["title"])]
    if len(matches)>1:
        return web.json_response({"error":"Найдено несколько карточек CRM с этой привязкой. Откройте нужную карточку."},status=409)
    if matches:
        oid=matches[0].id
        if any(x!=ident for x in mapped.get(oid,[])) or saved.get(oid,{}).get("rko_uuid") not in (None,"",ident):
            return web.json_response({"error":"Привязки RKO конфликтуют; карточка не изменена"},status=409)
    else:
        cat=item.get("category") or {}
        oid,_=await db.import_rko_offer(owner,ident,{"name":plain(item["title"],160),"lead_type":(plain(cat.get("title"),80) or "Прочее") if isinstance(cat,dict) else "Прочее","target_action":"; ".join(_action_texts(item,""))[:4000]})
        offer=await db.get_offer(owner,oid)
        if not offer:
            return web.json_response({"error":"Привязанный оффер удалён. Требуется восстановить привязку."},status=409)
        if not offer.active:
            await db.update_offer(owner,oid,active=True)
    return web.json_response({"id":oid,"rko_url":"https://rko-group.ru/lk/offer/"+ident},headers={"Cache-Control":"no-store"})


async def enrich_owner_drafts(owner):
    """Update only untouched neutral drafts; never publish or overwrite an edited card."""
    from .rko_group import scan_catalog, CatalogError
    from .storefront_sources import match_catalog
    from .webapp import LOGOS
    offers = await db.list_offers(owner)
    saved = await rows(owner)
    mappings = await mapped_rko_uuids(owner)
    catalog, complete = [], False
    if any(o.platform == "RKO Group" for o in offers):
        try:
            catalog, meta = await scan_catalog()
            complete = meta["complete"]
        except CatalogError:
            pass
    updated = unmatched = skipped = 0
    values = []
    for offer in offers:
        old = saved.get(offer.id)
        baseline = draft_suggestion(offer, dict(LOGOS).get(offer.logo_slug or "", ""))
        if not old or old["published"] or old.get("source_url") or old.get("show_logo") or card_fields(old)["benefits"] or old.get("conditions") or old["description"] != baseline["description"] or old["public_title"] != baseline["public_title"] or old["provider"] != baseline["provider"] or old["mode"] != baseline["recommended_mode"]:
            skipped += 1
            continue
        item = match_catalog(offer, mappings.get(offer.id, []), catalog, complete) if offer.platform == "RKO Group" else None
        if offer.platform == "RKO Group" and not item:
            unmatched += 1
            continue
        new = sourced_suggestion(offer, item)
        if not new.get("source_url"):
            unmatched += 1
        if new["provider"] == old["provider"] and not new.get("source_url"):
            continue
        values.append(dict(owner=owner,oid=offer.id,title=new["public_title"],provider=new["provider"],
            description=new["description"],benefits=json.dumps(new["benefits"],ensure_ascii=False),conditions=new["conditions"],
            source=new.get("source_url",""),checked=new.get("source_checked",""),oldtitle=old["public_title"],
            oldprovider=old["provider"],olddesc=old["description"],oldmode=old["mode"]))
    if values:
        async with db.engine.begin() as conn:
            result = await conn.execute(text("""UPDATE storefront_offers SET public_title=:title,provider=:provider,
                description=:description,benefits_json=:benefits,conditions=:conditions,source_url=:source,source_checked=:checked
                WHERE owner_id=:owner AND offer_id=:oid AND published=FALSE AND show_logo=FALSE AND source_url=''
                AND public_title=:oldtitle AND provider=:oldprovider AND description=:olddesc AND mode=:oldmode
                AND benefits_json='[]' AND conditions='' AND EXISTS
                (SELECT 1 FROM offer_templates WHERE id=:oid AND owner_id=:owner AND active=TRUE)"""),values)
            updated = max(0,result.rowcount)
    return {"updated":updated,"unmatched":unmatched,"skipped":skipped}


async def enrich_drafts(request):
    return web.json_response(await enrich_owner_drafts(request["uid"]),headers={"Cache-Control":"no-store"})

async def auto_enrich(owner):
    if not owner:
        return
    try:
        result = await asyncio.wait_for(enrich_owner_drafts(owner), timeout=30)
        logging.getLogger(__name__).info("Draft enrichment: updated=%s unmatched=%s skipped=%s", result["updated"], result["unmatched"], result["skipped"])
    except Exception as exc:
        logging.getLogger(__name__).warning("Draft enrichment unavailable: %s", type(exc).__name__)



async def prepare_missing_cards(owner):
    """Create only missing private drafts for active offers; never alter an existing card."""
    from .webapp import LOGOS
    providers = dict(LOGOS)
    saved = await rows(owner)
    offers = await db.list_offers(owner)
    values = []
    for offer in offers:
        if offer.id in saved or not offer.active:
            continue
        provider = providers.get(offer.logo_slug or "", "")
        draft = draft_suggestion(offer, provider)
        values.append(dict(owner=owner, oid=offer.id, description=draft["description"],
                           mode=draft["recommended_mode"], title=draft["public_title"],
                           provider=draft["provider"]))
    if not values:
        return {"created": 0, "existing": len(offers)}
    async with db.engine.begin() as conn:
        result = await conn.execute(text("""INSERT INTO storefront_offers
            (owner_id, offer_id, description, mode, published, public_title, provider, benefits_json, conditions, show_logo)
            SELECT :owner, :oid, :description, :mode, FALSE, :title, :provider, '[]', '', FALSE
            WHERE EXISTS (SELECT 1 FROM offer_templates WHERE id=:oid AND owner_id=:owner AND active=TRUE)
            ON CONFLICT (owner_id, offer_id) DO NOTHING"""), values)
        count = max(0, result.rowcount)
    return {"created": count, "existing": len(offers)-count}


async def prepare_owner_drafts(owner):
    """Best-effort creation of neutral, hidden cards; never block CRM or publish."""
    if not owner:
        return
    try:
        result = await prepare_missing_cards(owner)
        if result["created"]:
            logging.getLogger(__name__).info("Prepared %s hidden storefront drafts", result["created"])
    except Exception as exc:
        logging.getLogger(__name__).warning("Hidden draft preparation failed: %s", type(exc).__name__)


async def admin_prepare(request):
    return web.json_response(await prepare_missing_cards(request["uid"]), headers={"Cache-Control": "no-store"})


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
    # Explicit public fields only; never derive public claims from private payout or target-action text.
    previous = (await rows(owner)).get(oid, {})
    old = card_fields(previous)
    try:
        loan_check = storefront_loan.validate(data.get("loan_check",storefront_loan.stored(previous)))
    except ValueError as exc:
        return web.json_response({"error":str(exc)},status=400)
    if storefront_loan.is_loan(getattr(offer,"lead_type",""),getattr(offer,"name","")):
        loan_check=storefront_loan.merge_explicit_crm_minima(loan_check,getattr(offer,"target_action",""))
        if published and storefront_loan.participation_conflict(loan_check):
            return web.json_response({"error":"Точный срок оффера несовместим с условиями участия (от 5 дней). Проверьте предложение."},status=400)
        loan_check=storefront_loan.participation(loan_check)
    public_logo_data = data.get("public_logo_data", previous.get("public_logo_data",""))
    if not isinstance(public_logo_data,str) or (public_logo_data and not safe_raster(public_logo_data)):
        return web.json_response({"error":"Логотип должен быть PNG, JPEG или WebP до 300 КБ"},status=400)
    from .storefront_sources import rko_offer_uuid
    raw_client_url = data.get("client_url", previous.get("client_url", ""))
    if not isinstance(raw_client_url,str) or (raw_client_url and not client_link(raw_client_url)):
        return web.json_response({"error":"Введите клиентскую HTTPS-ссылку, не ссылку на личный кабинет"},status=400)
    raw_rko_url = data.get("rko_url", previous.get("rko_uuid", ""))
    if not isinstance(raw_rko_url,str) or (raw_rko_url and not rko_offer_uuid(raw_rko_url)):
        return web.json_response({"error":"Некорректная ссылка на оффер RKO Group"},status=400)
    rko_uuid = rko_offer_uuid(raw_rko_url)
    client_url = raw_client_url if raw_client_url != getattr(offer,"referral_url","") else ""
    if rko_uuid:
        mappings = (await mapped_rko_uuids(owner)).get(oid, [])
        if len(mappings)>1 or (mappings and rko_uuid not in mappings):
            return web.json_response({"error":"Ссылка относится к другому офферу CRM"},status=409)

    source_url = data.get("source_url", previous.get("source_url", ""))
    if not isinstance(source_url, str) or len(source_url) > 1024 or (source_url and not safe_url(source_url)):
        return web.json_response({"error": "Укажите HTTPS-ссылку на официальный источник"}, status=400)
    source_checked = previous.get("source_checked", "") if source_url == previous.get("source_url", "") else ""
    fields = {k: data.get(k, v) for k, v in old.items()}
    for key, limit in (("public_title", 160), ("provider", 100), ("conditions", 2500)):
        if not isinstance(fields[key], str) or len(fields[key]) > limit:
            return web.json_response({"error": "Проверь публичные поля карточки"}, status=400)
        fields[key] = fields[key].strip()
    if not isinstance(fields["benefits"], list) or len(fields["benefits"]) > 5 or any(not isinstance(x, str) or len(x) > 140 for x in fields["benefits"]) or type(fields["show_logo"]) is not bool:
        return web.json_response({"error": "До пяти преимуществ по 140 символов"}, status=400)
    fields["benefits"] = [x.strip() for x in fields["benefits"] if x.strip()]
    if any(fields[k] != old[k] for k in ("public_title","provider","benefits","conditions")) or description.strip() != previous.get("description", ""):
        source_checked = ""
    if not source_checked and source_url:
        from .storefront_sources import PROFILES, CHECKED
        if any(source_url == p["source_url"] and description.strip() == p["description"] and all(fields[k] == p[k] for k in ("public_title","provider","benefits","conditions")) for p in PROFILES):
            source_checked = CHECKED
    if published and (storefront_loan.is_loan(getattr(offer,"lead_type",""),getattr(offer,"name","")) or "loan_check" in data) and not loan_check["reviewed"]:
        return web.json_response({"error":"Сверьте требования предложения и отметьте проверку"},status=400)
    if published and not fields["public_title"]:
        return web.json_response({"error": "Для публикации нужно отдельное название для клиента"}, status=400)
    if published and not source_url and not rko_uuid and data.get("conditions_confirmed") is not True:
        return web.json_response({"error": "Подтвердите проверку условий у поставщика или укажите источник"}, status=400)
    if published and mode == "assisted" and not client_bot.is_ready():
        return web.json_response({"error": "Клиентский бот пока не запущен"}, status=400)
    if published and (not description.strip() or (mode == "direct" and not effective_client_link(offer, {"client_url":client_url}))):
        return web.json_response({"error": "Для публикации нужны описание и действительная HTTPS-ссылка"}, status=400)
    if published and (getattr(offer,"platform","") == "RKO Group" or rko_uuid):
        from .rko_group import offer_detail, CatalogError
        mappings = (await mapped_rko_uuids(owner)).get(oid, [])
        if len(mappings) > 1:
            return web.json_response({"error": "Несколько привязок RKO Group: проверьте соответствие оффера"}, status=409)
        check_uuid = rko_uuid or (mappings[0] if mappings else "")
        if check_uuid:
            try:
                current = await offer_detail(check_uuid)
                if not isinstance(current, dict) or str(current.get("uuid")) != check_uuid:
                    raise CatalogError("Карточка не соответствует UUID")
            except CatalogError:
                return web.json_response({"error": "Не удалось проверить актуальность оффера RKO Group. Сохраните черновик и повторите проверку."}, status=503)
            if current.get("state") != "open":
                return web.json_response({"error": "Оффер RKO Group не активен"}, status=409)

    async with db.engine.begin() as conn:
        await conn.execute(text("""INSERT INTO storefront_offers (owner_id, offer_id, description, mode, published, public_title, provider, benefits_json, conditions, show_logo, source_url, source_checked, client_url, rko_uuid, public_logo_data, loan_check_json)
            VALUES (:owner, :oid, :description, :mode, :published, :public_title, :provider, :benefits_json, :conditions, :show_logo, :source_url, :source_checked, :client_url, :rko_uuid, :public_logo_data, :loan_check_json)
            ON CONFLICT (owner_id, offer_id) DO UPDATE SET description=excluded.description,
            mode=excluded.mode, published=excluded.published, public_title=excluded.public_title, provider=excluded.provider,
            benefits_json=excluded.benefits_json, conditions=excluded.conditions, show_logo=excluded.show_logo,
            source_url=excluded.source_url, source_checked=excluded.source_checked, client_url=excluded.client_url, rko_uuid=excluded.rko_uuid, public_logo_data=excluded.public_logo_data, loan_check_json=excluded.loan_check_json"""),
            dict(owner=owner, oid=oid, description=description.strip(), mode=mode, published=published,
                 public_title=fields["public_title"], provider=fields["provider"], benefits_json=json.dumps(fields["benefits"], ensure_ascii=False),
                 conditions=fields["conditions"], show_logo=fields["show_logo"], source_url=source_url, source_checked=source_checked, client_url=client_url, rko_uuid=rko_uuid, public_logo_data=public_logo_data, loan_check_json=json.dumps(loan_check,ensure_ascii=False)))
    return web.json_response({"ok": True})

async def public_font(request):
    return web.FileResponse(Path(__file__).parent / "miniapp" / "fonts" / "manrope-variable.ttf",
        headers={"Cache-Control": "public, max-age=86400", "Content-Type": "font/ttf",
                 "X-Content-Type-Options": "nosniff"})


async def public_icon(request):
    return web.FileResponse(Path(__file__).parent / "miniapp" / "storefront-icon.svg",
        headers={"Cache-Control": "public, max-age=3600", "Content-Type": "image/svg+xml",
                 "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'"})


async def public_page(request):
    return web.FileResponse(Path(__file__).parent / "miniapp" / "storefront.html",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                 "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
                 "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; img-src 'self'; font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"})


async def public_contact(request):
    ready = bool(settings.owner_telegram_id and client_bot.is_ready())
    return web.json_response({"consultation_available": ready, **({"subscription_gate": True} if settings.subscription_gate_enabled else {})}, headers={"Cache-Control": "no-store"})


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
        if (p["mode"] == "assisted" or settings.subscription_gate_enabled) and not client_bot.is_ready():
            continue
        url = effective_client_link(o,p) if p["mode"] == "direct" else f"https://t.me/{client_bot.BOT_USERNAME}?start=offer_{o.id}"
        if not url:
            continue
        mode = p["mode"]
        if settings.subscription_gate_enabled:
            mode = "assisted"
            url = f"https://t.me/{client_bot.BOT_USERNAME}?start=offer_{o.id}"
        is_loan=storefront_loan.is_loan(o.lead_type,o.name)
        if is_loan and storefront_loan.participation_conflict(storefront_loan.merge_explicit_crm_minima(storefront_loan.stored(p),getattr(o,"target_action",""))):
            continue
        fields = card_fields(p)
        # Published, owner-reviewed benefits must match the saved card exactly.
        result.append({"id": o.id, "name": fields["public_title"] or o.name, "category": o.lead_type,
            "description": p["description"], "mode": mode, "url": url,
            "provider": fields["provider"], "benefits": fields["benefits"], "conditions": fields["conditions"],
            "logo_url": f"/public/offers/{o.id}/logo" if fields["show_logo"] and card_logo(o,p) else "",
            "is_loan":is_loan, "loan_check":storefront_loan.participation_public(p,is_loan,getattr(o,"target_action","")), "contact_available":client_bot.is_ready()})
    return web.json_response(result, headers={"Cache-Control": "no-store"})

async def preview_logo(request):
    offer = await db.get_offer(request["uid"], int(request.match_info["id"]))
    row = (await rows(request["uid"])).get(offer.id,{}) if offer and offer.active else {}
    image = card_logo(offer,row) if offer and offer.active else None
    if not image and offer and offer.active:
        from .storefront_logos import suggest_logo
        data = await suggest_logo(offer)
        if safe_raster(data):
            return web.json_response({"data":data,"suggested":True},headers={"Cache-Control":"no-store"})
    if not image:
        raise web.HTTPNotFound()
    raw, mime = image
    return web.json_response({"data": "data:"+mime+";base64,"+base64.b64encode(raw).decode()}, headers={"Cache-Control":"no-store"})


async def public_logo(request):
    owner = settings.owner_telegram_id
    oid = int(request.match_info["id"])
    if not owner:
        raise web.HTTPNotFound()
    row = (await rows(owner)).get(oid)
    if not row or not row["published"] or not row.get("show_logo") or row["mode"] not in ("direct", "assisted") or (row["mode"] == "assisted" and not client_bot.is_ready()):
        raise web.HTTPNotFound()
    offer = await db.get_offer(owner, oid)
    if not offer or not offer.active or (row["mode"] == "direct" and not effective_client_link(offer,row)):
        raise web.HTTPNotFound()
    image = card_logo(offer,row)
    if not image:
        raise web.HTTPNotFound()
    raw, mime = image
    return web.Response(body=raw, content_type=mime, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'"})


async def client_requests(request):
    return web.json_response({"ready": client_bot.is_ready(), "items": await client_bot.list_requests(request["uid"])}, headers={"Cache-Control": "no-store"})

async def client_request_status(request):
    data = await request.json()
    rid = data.get("request_id")
    if not isinstance(rid, str) or not 1 <= len(rid) <= 128:
        raise ValueError("Некорректное обращение")
    if not await client_bot.update_request(request["uid"], rid, data.get("status")):
        return web.json_response({"error": "Обращение не найдено или уже перенесено"}, status=409)
    return web.json_response({"ok": True})

async def client_request_convert(request):
    from .webapp import lead_json
    data = await request.json()
    rid = data.get("request_id")
    if not isinstance(rid, str) or not 1 <= len(rid) <= 128:
        raise ValueError("Некорректное обращение")
    lead, created = await client_bot.convert_request(request["uid"], rid, data.get("offer_id"))
    return web.json_response({"lead": lead_json(lead), "created": created})


async def probe_firecrawl_once():
    """One bounded public search per database, never including CRM data."""
    import os
    from .storefront_sources import firecrawl_search
    if not os.environ.get("FIRECRAWL_API_KEY", "").strip():
        return
    try:
        async with db.engine.begin() as conn:
            await conn.execute(text("""CREATE TABLE IF NOT EXISTS storefront_integration_checks (
                name TEXT PRIMARY KEY, status TEXT NOT NULL)"""))
            reservation = await conn.execute(text("""INSERT OR IGNORE INTO storefront_integration_checks
                (name,status) VALUES ('firecrawl-search-v1','started')"""))
            if reservation.rowcount != 1:
                return
        results, status = await firecrawl_search("site:docs.firecrawl.dev Firecrawl search API", limit=1, country="US")
        async with db.engine.begin() as conn:
            await conn.execute(text("""UPDATE storefront_integration_checks SET status=:status
                WHERE name='firecrawl-search-v1'"""), {"status":status})
        logging.getLogger(__name__).info("Firecrawl search probe: status=%s results=%d", status, len(results))
    except Exception as exc:
        logging.getLogger(__name__).warning("Firecrawl search probe unavailable: %s", type(exc).__name__)


async def probe_ai_gateway():
    # One synthetic, small request per startup. No offer or CRM information.
    from .ai_gateway import health
    status=await health()
    logging.getLogger(__name__).info("XEROSHARC API probe: status=%s",status)


async def ai_health(request):
    from .ai_gateway import health,config_identity
    return web.json_response({"status":await health(),"model":config_identity()[0]},headers={"Cache-Control":"no-store"})


async def startup(app):
    await init_storefront()
    await client_bot.init_intake()
    await storefront_analytics.init_analytics()
    await storefront_tracking.init_tracking()
    await prepare_owner_drafts(settings.owner_telegram_id)
    app["enrichment_task"] = asyncio.create_task(auto_enrich(settings.owner_telegram_id))
    app["firecrawl_probe_task"] = asyncio.create_task(probe_firecrawl_once())
    app["ai_probe_task"] = asyncio.create_task(probe_ai_gateway())


async def cleanup_enrichment(app):
    tasks = [app.get(name) for name in ("enrichment_task", "firecrawl_probe_task", "ai_probe_task")]
    tasks = [task for task in tasks if task is not None]
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)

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
    app.on_cleanup.append(cleanup_enrichment)
    app.router.add_get("/api/client-requests", client_requests)
    app.router.add_post("/api/client-requests/status", client_request_status)
    app.router.add_post("/api/client-requests/convert", client_request_convert)
    app.router.add_get("/api/storefront", admin_list)
    app.router.add_post("/api/storefront/ai-health", ai_health)
    app.router.add_post("/api/storefront/from-link", from_link)
    app.router.add_get("/api/storefront/review-rko", review_rko)
    app.router.add_post("/api/storefront/prepare", admin_prepare)
    app.router.add_post("/api/storefront/enrich", enrich_drafts)
    app.router.add_get(r"/api/storefront/{id:\d+}/suggest", suggest_card)
    app.router.add_post(r"/api/storefront/{id:\d+}/suggest", suggest_card)
    app.router.add_get(r"/api/storefront/{id:\d+}/preview-logo", preview_logo)
    app.router.add_get(r"/api/storefront/{id:\d+}", admin_detail)
    app.router.add_put(r"/api/storefront/{id:\d+}", admin_save)
    app.router.add_get("/storefront", public_page)
    app.router.add_get("/storefront-icon.svg", public_icon)
    app.router.add_get("/storefront-font/manrope.ttf", public_font)
    app.router.add_get("/public/offers", public_offers)
    app.router.add_get("/public/contact", public_contact)
    app.router.add_post("/public/analytics", storefront_analytics.event)
    app.router.add_post("/public/lead-click", storefront_tracking.click)
    app.router.add_post("/public/rko-postback", storefront_tracking.postback)
    app.router.add_post(r"/api/storefront/{id:\d+}/tracking", storefront_tracking.configure_route)
    app.router.add_get("/api/storefront/analytics", storefront_analytics.report)
    app.router.add_get(r"/public/offers/{id:\d+}/logo", public_logo)
