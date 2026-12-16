"""Automatic draft preparation from confirmed RKO detail and public product evidence.

No partner reward, raw target-action text, arbitrary URL fetching or invented terms
in the public card. Unknowns remain unknown and are visible to the owner.
"""
import re
from uuid import UUID
from .storefront_sources import plain, normalized, INTERNAL, concise_card_copy, eligible_public_excerpt, bank_identity

def action_excerpt(item, loan=False):
    from .storefront_loan import _action_texts
    # Short, explicit customer-facing obligations. Do not copy entire internal actions.
    # Preserve the amount, deadline and qualifiers together in a sentence.
    patterns = (
        r"не\s+(?:имел|открывал|оформлял|получал|имеет|иметь)|отсутствие\s+(?:действующ|открыт)|нов(?:ый|ого|ому|ым|ые|ых)\s+(?:клиент|заемщик)",
        r"(?:активаци[яию]|активировать)\s+карт|(?:совершить|совершение|первая|первую|оплата)\s+[^;]{0,40}(?:покупк|операци|платеж)",
        r"(?:открытие|открыть|пополнение|пополнить)\s+(?:расчетн\w+\s+)?счет|(?:регистрация|зарегистрировать)\s+(?:ип|ооо)",
        r"(?:оборот|покупк|трат|транзакц|операци|платеж)[^;]{0,70}(?:сумм|руб|₽|дней|месяц)",
        r"(?:срок|сумма|выдача|получение)\s+(?:за[йе]м|микрозайм)|(?:первый|первого)\s+за[йе]м",
    )
    texts=_action_texts(item,"")
    if len(texts)!=1:
        return ""
    out=[]
    for clause in re.split(r"[\n;!?]|\.(?=\s|$)",texts[0]):
        value=" ".join(clause.split()).strip(" .–—-")
        n=normalized(value)
        if not 12<=len(value)<=220 or INTERNAL.search(value) or re.search(r"\b(?:или|либо|кроме)\b|не требуется|необязатель|без отказ|гарантир",n):
            continue
        if not loan and re.search(r"за[йе]м|микрокредит",n):
            continue
        if any(re.search(p,n) for p in patterns) and value not in out:
            out.append(value)
        if len(";\n".join(out))>480:
            out.pop()
            break
    return ";\n".join(out)

def enrich_copy(result, item, category):
    evidence=result.get("rko_evidence") or {}
    # Use short labelled facts and full short public sentences rather than raw search snippets.
    candidates=[]
    fallback=list(result.get("benefits") or [])
    for raw in (evidence.get("short_description","")+"\n"+evidence.get("description","")).splitlines():
        # Keep source sentences intact, don't strip numeric conditions.
        for value in re.split(r"(?<=[.!?])\s+",raw):
            value=" ".join(value.split()).strip(" •–—-")
            n=normalized(value)
            if not 8<=len(value)<=140 or INTERNAL.search(value):
                continue
            if re.search(r"гарантир|без отказ|одобрен[ие]\s+\d|мгновен|лучший|самый|до\s+\d+\s*(?:секунд|минут)",n):
                continue
            if re.search(r"заявк.*онлайн|онлайн.*заявк|дистанционн.*оформ|круглосуточ|(?:получ|перевод|перечисл|выдач).*карт|сбп|кешб|кэшб|доставк|обслужив|льготн.*период|(?:открытие|открыть).*онлайн|интернет.банк|мобильн.*приложен|регистрац.*онлайн",n):
                if value not in candidates:
                    candidates.append(value)
    # Explicit RKO product facts take priority over generic bank service options.
    candidates=list(dict.fromkeys(candidates+fallback))
    copy=concise_card_copy({**result,"benefits":candidates},category)
    if copy and not copy.get("limited"):
        # Prefer specific facts over generic restatements; retain qualifications in conditions.
        copy["benefits"]=list(dict.fromkeys(copy["benefits"]))[:4]
        return copy
    # For categories without a dedicated shortening rule, keep only short non-numerical
    # supported sentences. No false claims just to fill a minimum number of bullets.
    supported=[]
    for value in candidates:
        if eligible_public_excerpt(value,140) and not re.search(r"бесплат|без процент|быстр|срочн|мгновен|повышен|гарантир",normalized(value)):
            if value not in supported:
                supported.append(value)
    if copy and supported:
        copy={**copy,"benefits":supported[:4],"limited":False}
    elif not copy:
        desc=" ".join(str(result.get("description") or "").split())
        copy={"description":desc[:220] if len(desc)<=220 else "", "benefits":supported[:4],
              "conditions":str(result.get("conditions") or ""), "limited":not bool(supported)}
    # Preserve a neutral product description even when no selling points are supported.
    if not copy.get("description"):
        copy["description"]=" ".join(str(result.get("description") or "").split())[:220]
    return copy

def eligibility(result,item,is_loan):
    from .storefront_loan import validate
    check=validate(result.get("loan_suggestion") or {})
    extra=action_excerpt(item,is_loan)
    # Structured values already render as concise facts; do not repeat them in notes.
    if extra:
        kept=[]
        for part in re.split(r"[;\n]+",extra):
            value=part.strip()
            n=normalized(value).strip(".")
            if check["new_customer"]=="required" and re.fullmatch(r"(?:только )?нов(?:ый|ого|ому) клиент[ау]?|(?:выдача|получение) за[йе]ма новому клиенту",n):
                continue
            if value: kept.append(value)
        extra=";\n".join(kept)
    if extra:
        current=check["offer_notes"]
        if not current:
            check["offer_notes"]=extra
        elif extra not in current and len(current)+len(extra)+1<=500:
            check["offer_notes"]=current+"\n"+extra
    return check

def landing_ids(item):
    # Only explicit landing IDs in named API fields. Never recursively scan UUIDs.
    if not isinstance(item,dict):
        return []
    data=item.get("landings")
    if not isinstance(data,list):
        return []
    result=[]
    for row in data[:20]:
        if not isinstance(row,dict) or row.get("is_active") is False or row.get("state") in ("closed","inactive","disabled"):
            continue
        try:
            ident=str(UUID(str(row.get("uuid") or "")))
        except ValueError:
            continue
        if ident not in result:
            result.append(ident)
    return result

async def resolve_client_link(item, existing):
    """Reuse configured referral link. Otherwise use only one unambiguous API landing."""
    from .rko_group import request, CatalogError
    from .storefront import client_link
    ids=landing_ids(item)
    if not ids or (not existing and len(ids)!=1):
        return existing,"",False
    if len(ids)>5:
        return existing,"",False
    matches=[]
    for ident in ids:
        try:
            data=await request("GET","/offer/get-links",params={"o":item["uuid"],"l":ident})
        except CatalogError:
            continue
        if not isinstance(data,dict):
            continue
        url=client_link(data.get("short"))
        if not url or (existing and url!=existing):
            continue
        markers=data.get("markers")
        tracked=isinstance(markers,list) and any(isinstance(m,dict) and m.get("key")=="click_id" for m in markers)
        matches.append((url,ident,tracked))
    return matches[0] if len(matches)==1 else (existing,"",False)

def product_context(offer,item):
    category=item.get("category") if isinstance(item,dict) else None
    title=item.get("title","") if isinstance(item,dict) else ""
    return " ".join(dict.fromkeys(x for x in (str(offer.lead_type or ""),plain(category.get("title"),80) if isinstance(category,dict) else "",plain(title,160)) if x))

async def match_by_referral(offer, saved, catalog, complete):
    """Match an old manually named CRM record only through the exact short link.
    No scraping redirects, no guess by bank alone; bounded lookups."""
    import asyncio
    from urllib.parse import urlsplit
    from .storefront import effective_client_link
    from .rko_group import offer_detail, CatalogError
    existing=effective_client_link(offer,saved)
    if not existing or not complete:
        return None
    u=urlsplit(existing)
    if u.hostname not in ("rko-group.ru","www.rko-group.ru") or not u.path.startswith("/s/"):
        return None
    bank=bank_identity(offer.name)
    if not bank:
        return None
    candidates=[]
    for row in catalog:
        if not isinstance(row,dict) or row.get("state")!="open":
            continue
        category=row.get("category") or {}
        title=str(row.get("title") or "")
        advertiser=row.get("advertiser") or {}
        other=bank_identity(title,advertiser.get("title","") if isinstance(advertiser,dict) else "")
        if not other or other[1]!=bank[1]:
            continue
        ctx=normalized(title+" "+str(category.get("title","") if isinstance(category,dict) else ""))
        old=normalized(offer.lead_type)
        if "карт" in old and "карт" not in ctx:
            continue
        if "рко" in old and not re.search(r"рко|расчетн",ctx):
            continue
        if "дебет" in old and "кредит" in ctx:
            continue
        if "кредит" in old and "дебет" in ctx:
            continue
        try: ident=str(UUID(str(row.get("uuid"))))
        except (ValueError,TypeError): continue
        candidates.append(ident)
    if not 1<=len(candidates)<=5:
        return None
    async def verify(ident):
        try:
            item=await offer_detail(ident)
            if not isinstance(item,dict) or item.get("state")!="open" or str(item.get("uuid"))!=ident:
                return None
            url,landing,_=await resolve_client_link(item,existing)
            return item if url==existing and landing else None
        except CatalogError:
            return None
    try:
        # Keep the optional fallback bounded; don't leave the editor stuck.
        results=await asyncio.wait_for(asyncio.gather(*(verify(i) for i in candidates)),timeout=12)
    except asyncio.TimeoutError:
        return None
    matches=[x for x in results if x]
    return matches[0] if len(matches)==1 else None

async def prepare(result,item,offer,saved,public_ai_facts=None):
    from .storefront import effective_client_link
    from .storefront_loan import is_loan, participation, participation_conflict, stored
    loan=is_loan(offer.lead_type,offer.name)
    context=product_context(offer,item)
    result["customer_copy"]=enrich_copy(result,item,context)
    from .storefront_ai import enhance, rko_product_facts, INTERNAL_TITLE
    local_facts=rko_product_facts(result.get("rko_evidence")) if item else []
    result["customer_copy"]["_product_context"]=context
    result["customer_copy"]["description"]=INTERNAL_TITLE.sub("",result["customer_copy"].get("description","")).strip()
    result["product_evidence_count"]=len(local_facts)
    import asyncio
    raw_check=eligibility(result,item,loan)
    if loan:
        previous=stored(saved)
        # Never erase a reviewed stricter requirement when a later lookup is incomplete.
        if previous["reviewed"]:
            for k in ("min_amount","min_days"):
                if not raw_check[k]: raw_check[k]=previous[k]
            if not raw_check["offer_notes"]: raw_check["offer_notes"]=previous["offer_notes"]
    result["loan_suggestion"]=participation(raw_check,loan)
    existing=effective_client_link(offer,saved)
    async def referral():
        try:
            return await asyncio.wait_for(resolve_client_link(item,existing),timeout=15)
        except asyncio.TimeoutError:
            return existing,"",False
    (result["customer_copy"],result["ai_status"]),(url,landing,tracking)=await asyncio.gather(
        enhance(result["customer_copy"],public_ai_facts or [],local_facts),referral())
    result["auto_client_url"]=url
    result["auto_landing_uuid"]=landing
    result["auto_tracking_available"]=tracking
    result["auto_mode"]="direct" if url else "assisted"
    missing=[]
    if not item and getattr(offer,"platform","")=="RKO Group": missing.append("точный оффер RKO не сопоставлен; ЦД из CRM не подтверждены актуальным API")
    check=result["loan_suggestion"]
    if check["new_customer"]=="unknown": missing.append("статус нового клиента не указан однозначно")
    if loan and participation_conflict(raw_check): missing.append("точный срок оффера несовместим с условиями участия от 5 дней")
    if loan and not raw_check["min_amount"]: missing.append("сумма по ЦД не подтверждена; действует наше условие участия от 5 000 ₽")
    if loan and not raw_check["min_days"]: missing.append("срок по ЦД не подтверждён; действует наше условие участия от 5 дней")
    if not result["customer_copy"].get("benefits"): missing.append("существенные преимущества не извлечены из доступного текста; стандартные функции не выдаются за выгоду")
    if not url: missing.append("прямая партнёрская ссылка не найдена; доступно обращение через менеджера")
    result["auto_missing"]=missing
    return result
