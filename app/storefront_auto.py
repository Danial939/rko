"""Automatic draft preparation from confirmed RKO detail and public product evidence.

No partner reward, raw target-action text, arbitrary URL fetching or invented terms
in the public card. Unknowns remain unknown and are visible to the owner.
"""
import re
from uuid import UUID
from .storefront_sources import plain, normalized, INTERNAL, concise_card_copy, eligible_public_excerpt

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
    candidates=list(result.get("benefits") or [])
    for raw in (evidence.get("short_description","")+"\n"+evidence.get("description","")).splitlines():
        # Keep source sentences intact, don't strip numeric conditions.
        for value in re.split(r"(?<=[.!?])\s+",raw):
            value=" ".join(value.split()).strip(" •–—-")
            n=normalized(value)
            if not 12<=len(value)<=140 or INTERNAL.search(value):
                continue
            if re.search(r"гарантир|без отказ|одобрен[ие]\s+\d|мгновен|лучший|самый|до\s+\d+\s*(?:секунд|минут)",n):
                continue
            if re.search(r"заявк.*онлайн|онлайн.*заявк|дистанционн.*оформ|круглосуточ|(?:получ|перевод|перечисл|выдач).*карт|сбп|кешб|кэшб|доставк|обслужив|льготн.*период|(?:открытие|открыть).*онлайн|интернет.банк|мобильн.*приложен|регистрац.*онлайн",n):
                if value not in candidates:
                    candidates.append(value)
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

async def prepare(result,item,offer,saved):
    from .storefront import effective_client_link
    from .storefront_loan import is_loan
    loan=is_loan(offer.lead_type,offer.name)
    result["customer_copy"]=enrich_copy(result,item,offer.lead_type)
    result["loan_suggestion"]=eligibility(result,item,loan)
    url,landing,tracking=await resolve_client_link(item,effective_client_link(offer,saved))
    result["auto_client_url"]=url
    result["auto_landing_uuid"]=landing
    result["auto_tracking_available"]=tracking
    result["auto_mode"]="direct" if url else "assisted"
    missing=[]
    check=result["loan_suggestion"]
    if check["new_customer"]=="unknown": missing.append("статус нового клиента не указан однозначно")
    if loan and not check["min_amount"]: missing.append("минимальная сумма по ЦД не подтверждена")
    if loan and not check["min_days"]: missing.append("минимальный срок по ЦД не подтверждён")
    if not result["customer_copy"].get("benefits"): missing.append("преимущества не подтверждены")
    if not url: missing.append("прямая партнёрская ссылка не найдена; доступно обращение через менеджера")
    result["auto_missing"]=missing
    return result
