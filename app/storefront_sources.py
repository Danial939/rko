"""Reviewed public-product references. Match explicit product identity, never partner rates.
References were checked against provider pages on 2026-12-16. No numerical promotions
are inferred; confirm the actual campaign and current tariffs before publication.
"""
import re
from copy import deepcopy
from html.parser import HTMLParser
from urllib.parse import urlsplit
from uuid import UUID
import os
import httpx

CHECKED = "2026-12-16"
PROFILES = (
    {
        "provider": "Быстроденьги", "public_title": "Онлайн-заём Быстроденьги",
        "identity": r"быстро[ -]?деньги|bistrodengi",
        "bank": r"быстро[ -]?деньги|bistrodengi", "required": "мфо|заем|займ|микрокредит",
        "excluded": r"залог|авто|ипотек|бизнес",
        "description": "Потребительский заём с дистанционной подачей заявки. После одобрения возможен перевод на банковскую карту.",
        "benefits": ["Подача заявки онлайн", "Знакомство с индивидуальными условиями до подписания договора"],
        "conditions": "Полная стоимость займа по сведениям официального сайта: 0–292% годовых. Конкретная ставка, сумма и срок зависят от договора. Оценивайте свои финансовые возможности и риски.",
        "source_url": "https://bistrodengi.ru/online/",
    },
    {
        "provider": "Т-Банк", "public_title": "Дебетовая карта Black",
        "identity": r"\b(?:black|бл[эе]к)\b",
        "bank": r"т[ -]?банк|тинькофф|tinkoff|tbank",
        "required": "дебет", "excluded": r"premium|премиум|junior|джуниор|business|бизнес|metal",
        "description": "Карта для ежедневных покупок с возможностью выбирать категории повышенного кешбэка.",
        "benefits": ["Выбор категорий повышенного кешбэка каждый месяц", "Управление картой и бонусами в приложении"],
        "conditions": "Категории и размеры кешбэка зависят от предложений банка и условий программы. Проверьте стоимость обслуживания, лимиты и актуальный тариф.",
        "source_url": "https://www.tbank.ru/cards/debit-cards/tinkoff-black/",
    },
    {
        "provider": "Альфа-Банк", "public_title": "Дебетовая Альфа-Карта",
        "identity": r"альфа[ -]?карт[аы]|alfa[ -]?card",
        "bank": r"альфа|alfa", "required": "дебет",
        "excluded": r"premium|премиум|only|детск|молод[её]ж|travel|бизнес|кредит",
        "description": "Дебетовая карта для повседневных расходов с кешбэком в выбранных категориях.",
        "benefits": ["Ежемесячный выбор категорий кешбэка", "Кешбэк в рублях по условиям программы"],
        "conditions": "Размеры кешбэка, категории и лимиты меняются. Ознакомьтесь с актуальным тарифом и правилами программы лояльности.",
        "source_url": "https://alfabank.ru/everyday/debit-cards/alfacard/",
    },
    {
        "provider": "Т-Банк", "public_title": "Кредитная карта Платинум",
        "identity": r"\b(?:platinum|платинум)\b",
        "bank": r"т[ -]?банк|тинькофф|tinkoff|tbank",
        "required": "кредит", "excluded": r"premium|премиум|бизнес|business",
        "description": "Кредитная карта с льготным периодом на предусмотренные тарифом операции.",
        "benefits": ["Льготный период при соблюдении условий погашения"],
        "conditions": "Проверьте полную стоимость кредита, процентную ставку, комиссии и исключения из льготного периода. При нарушении условий возможны проценты и иные расходы.",
        "source_url": "https://www.tbank.ru/cards/credit-cards/platinum/tariffs/",
    },
)


def normalized(value):
    return " ".join(str(value or "").casefold().replace("ё","е").split())


def find_reference(title, category, provider):
    label = normalized(title)
    context = normalized(f"{title} {category}")
    bank = normalized(f"{title} {provider}")
    matches = [p for p in PROFILES if re.search(p["identity"], label)
        and re.search(p["bank"], bank) and re.search(p["required"], context)
        and not re.search(p["excluded"], context)]
    if len(matches) != 1:
        return None
    profile = matches[0]
    return {k:deepcopy(profile[k]) for k in ("provider","public_title","description","benefits","conditions","source_url")} | {"source_checked":CHECKED}


def match_catalog(offer, mappings, catalog, complete):
    """Match mapped UUID first; otherwise exact full catalog title only in complete scan."""
    if len(mappings)>1:
        return None
    if mappings:
        matches = [x for x in catalog if str(x.get("uuid")) == str(mappings[0])]
    elif complete:
        title = normalized(offer.name)
        matches = [x for x in catalog if title and normalized(x.get("title")) == title]
    else:
        return None
    if len(matches)!=1 or matches[0].get("state")!="open":
        return None
    return matches[0]


def advertiser_name(item):
    advertiser = item.get("advertiser") if isinstance(item,dict) else None
    if not isinstance(advertiser,dict):
        return ""
    name = advertiser.get("title") or advertiser.get("name")
    return name.strip()[:100] if isinstance(name,str) else ""


def rko_offer_uuid(value):
    """Parse only the canonical partner cabinet route or a bare UUID; no URL fetching."""
    if not isinstance(value, str) or len(value) > 1024:
        return ""
    value = value.strip()
    try:
        return str(UUID(value))
    except ValueError:
        pass
    try:
        u = urlsplit(value)
        if u.scheme != "https" or u.hostname not in ("rko-group.ru", "www.rko-group.ru") or u.username or u.password or u.port not in (None, 443):
            return ""
        m = re.fullmatch(r"/lk/offer/([0-9a-fA-F-]{36})/?", u.path)
        return str(UUID(m.group(1))) if m else ""
    except ValueError:
        return ""


class PlainText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "template"):
            self.skip += 1
        elif tag in ("p","br","li","div","h1","h2","h3"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "template"):
            self.skip = max(0,self.skip-1)
        elif tag in ("p","li","div","h1","h2","h3"):
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def plain(value, limit=4000):
    if not isinstance(value,str):
        return ""
    p = PlainText()
    try:
        p.feed(value[:20000])
    except ValueError:
        return ""
    return "\n".join(" ".join(line.split()) for line in "".join(p.parts).splitlines() if line.strip())[:limit]


def rko_evidence(item):
    """Only content fields of the official detail response; never compensation or target actions."""
    return {"title":plain(item.get("title"),160),
            "short_description":plain(item.get("short_description"),1200),
            "description":plain(item.get("description"),4000)}


INTERNAL = re.compile(r"вознагражден|выплат[аы]|партн[её]р|целев[а-я]+ действ|арбитраж|трафик|лид[а-я]*\b|ставк[аи] за|конверси|холд|оплат[аы] за|кабинет|запрещ|разреш[её]н|сверк|срез|провер[коч]+[аи] лида|гарантир|без отказ|одобрим всем|https?://|@\w|паспорт[а-я]*\s*[:№]|\d{5,}",re.I)


def eligible_public_excerpt(value, limit):
    return (isinstance(value,str) and 12 <= len(value) <= limit
            and not INTERNAL.search(value) and not re.search(r"\d|[%₽$€]",value))


def rko_candidate(evidence):
    """Only explicit, non-numerical draft excerpts; no invented benefits or financial rates."""
    value = evidence.get("short_description","")
    return value if eligible_public_excerpt(value,500) else ""


def rko_benefit_candidates(evidence):
    """Recognize explicitly labelled benefits, with mandatory owner review."""
    result = []
    active = False
    for line in evidence.get("description","").splitlines():
        stripped = line.strip(" \t•–—-")
        if re.fullmatch(r"(?:основные |ключевые )?преимущества(?: продукта| карты| сервиса| займа)?\s*:?",stripped,re.I):
            active = True
            continue
        if not active:
            continue
        if stripped.endswith(":") or re.match(r"^(условия|требования|ограничения|тарифы|целевые|как оформить|документы)\b",stripped,re.I):
            break
        if not eligible_public_excerpt(stripped,140):
            continue
        if stripped not in result:
            result.append(stripped)
        if len(result)>=5:
            break
    return result


async def firecrawl_search(query, limit=5, country="RU"):
    """Read-only public search; never log the credential or response body."""
    key = os.environ.get("FIRECRAWL_API_KEY", "").strip()
    if not key:
        return [], "not_configured"
    try:
        async with httpx.AsyncClient(timeout=22, follow_redirects=False) as client:
            response = await client.post("https://api.firecrawl.dev/v2/search",
                headers={"Authorization": "Bearer " + key},
                json={"query":query,"limit":limit,"sources":["web"],"country":country,
                      "safe":True,"timeout":18000})
            if response.status_code in (401,403):
                return [], "unauthorized"
            if response.status_code == 402:
                return [], "quota"
            if response.status_code == 429:
                return [], "rate_limited"
            response.raise_for_status()
            body = response.json()
        if not isinstance(body,dict) or body.get("success") is not True:
            return [], "unavailable"
        data = body.get("data",{})
        entries = data.get("web",[]) if isinstance(data,dict) else []
        results = []
        for entry in entries[:limit] if isinstance(entries,list) else []:
            if not isinstance(entry,dict):
                continue
            url = entry.get("url","")
            if not isinstance(url,str) or len(url)>1024:
                continue
            try:
                u = urlsplit(url)
                if u.scheme!="https" or not u.hostname or u.username or u.password or u.port not in (443,None):
                    continue
            except ValueError:
                continue
            results.append({"url":url,"title":plain(entry.get("title"),160),"description":plain(entry.get("description"),400)})
        return results, "found" if results else "empty"
    except (httpx.HTTPError,ValueError,TypeError):
        return [], "unavailable"


async def find_web_sources(title, provider):
    """Only public catalogue product identity goes to Firecrawl."""
    if not os.environ.get("FIRECRAWL_API_KEY","").strip():
        return [], "not_configured"
    if not title or INTERNAL.search(title) or INTERNAL.search(provider):
        return [], "identity_unavailable"
    query = " ".join((provider,title,"официальный сайт условия тарифы"))[:260]
    return await firecrawl_search(query)
