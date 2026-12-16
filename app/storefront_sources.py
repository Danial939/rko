"""Reviewed public-product references. Match explicit product identity, never partner rates.
References were checked against provider pages on 2026-12-16. No numerical promotions
are inferred; confirm the actual campaign and current tariffs before publication.
"""
import re
from copy import deepcopy
from html.parser import HTMLParser
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID
import os
import httpx

CHECKED = "2026-12-16"
PROFILES = (
    {
        "provider":"ПСБ", "public_title":"Дебетовая карта «Твой кешбэк»",
        "identity":r"твой\s+к[еэ]шб[еэ]к", "bank":r"\bпсб\b|промсвязьбанк|psbank",
        "required":"дебет|карт", "excluded":r"кредит|виртуальн|предоплач|зарплат|премиум|бизнес",
        "description":"Дебетовая карта с выбором категорий кешбэка для повседневных покупок.",
        "benefits":["Выбор категорий кешбэка каждый месяц","Бесплатное обслуживание карты","Подача заявки онлайн","Доставка карты в доступных городах"],
        "conditions":"Выпуск и обслуживание бесплатны по опубликованному тарифу. Кешбэк зависит от суммы покупок, выбранных категорий и лимитов программы. Доставка доступна в указанных банком населённых пунктах. Уточните актуальные условия акции и тариф.",
        "source_url":"https://www.psbank.ru/personal/debetcards/yourcashback",
    },
    {
        "provider": "MoneyMan", "public_title": "Онлайн-заём MoneyMan",
        "identity": r"\b(?:money[ -]?man|мани[ -]?мен|манимен)\b",
        "bank": r"\b(?:money[ -]?man|мани[ -]?мен|манимен)\b",
        "required": "мфо|заем|займ|микрокредит",
        "excluded": r"залог|авто|ипотек|бизнес|рефинанс|долгосроч|частями",
        "description": "Потребительский заём с дистанционным оформлением и индивидуальными условиями.",
        "benefits": ["Подача заявки онлайн", "Заявки принимаются круглосуточно", "Получение на карту при одобрении", "Получение через СБП при одобрении"],
        "conditions": "Условия для новых и повторных клиентов различаются. Сумма, срок, ставка и полная стоимость определяются договором. Для первого займа льготные условия действуют только при выполнении правил акции. Перед подписанием проверьте ПСК, график платежей и дополнительные услуги. Оценивайте свои финансовые возможности и риски.",
        "source_url": "https://moneyman.ru/",
    },
    {
        "provider": "Boostra", "public_title": "Онлайн-заём Boostra",
        "identity": r"\b(?:boostra|бустра)\b",
        "bank": r"\b(?:boostra|бустра)\b",
        "required": "мфо|заем|займ|микрокредит",
        "excluded": r"залог|авто|ипотек|бизнес|рефинанс",
        "description": "Сервис оформления займов через интернет. Займы предоставляют МФО-партнёры.",
        "benefits": ["Подача заявки онлайн", "Перевод на банковскую карту после одобрения"],
        "conditions": "На сайте указаны ПСК от 0 до 292% годовых и ставка до 0,8% в день. Конкретную стоимость, срок, кредитора и дополнительные услуги проверьте перед подписанием договора. Требуются паспорт РФ, возраст от 18 лет, телефон и именная банковская карта. Boostra не является кредитором. Оценивайте свои финансовые возможности и риски.",
        "source_url": "https://boostra.ru/",
    },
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


# Category-level facts from reviewed official bank pages. These are deliberately
# qualified service options, not a claim that every card has the same tariff.
BANK_CATEGORIES = (
    (r"\bпсб\b|промсвязьбанк|\bpsbank\b", "ПСБ", "https://www.psbank.ru/personal/debetcards", "https://www.psbank.ru/business/cashservice"),
    (r"\bвтб\b|\bvtb\b", "ВТБ", "https://www.vtb.ru/personal/karty/debetovye/", ""),
    (r"альфа[ -]?банк|альфа[ -]?карт[аы]|\balfabank\b", "Альфа-Банк", "https://alfabank.ru/everyday/debit-cards/", ""),
    (r"т[ -]?банк|тинькофф|\btbank\b|\btinkoff\b", "Т-Банк", "https://www.tbank.ru/cards/debit-cards/", ""),
    (r"сбербанк|\bсбер\b|сберкарт[аы]|\bsberbank\b", "СберБанк", "https://www.sberbank.ru/ru/person/bank_cards/debit", ""),
    (r"газпромбанк|\bгпб\b|\bgazprombank\b", "Газпромбанк", "https://www.gazprombank.ru/personal/cards/", ""),
)

def bank_identity(title, provider=""):
    label=normalized(title)
    supplied=normalized(provider)
    hits=[(pattern,name,debit,rko) for pattern,name,debit,rko in BANK_CATEGORIES
          if re.search(pattern,label) or re.search(pattern,supplied)]
    return hits[0] if len(hits)==1 else None

def category_reference(title, category, provider=""):
    identity=bank_identity(title,provider)
    if not identity:
        return None
    pattern,name,debit,rko=identity
    label=normalized(title)
    context=normalized(f"{title} {category}")
    # Restrict category fallback to generic titles. A named variant, co-brand,
    # salary/premium/credit product must not inherit another product's features.
    remainder=re.sub(pattern," ",label)
    remainder=re.sub(r"\b(?:дебетов\w*|банковск\w*|банк|карт\w*|рко|расчетн\w*|счет\w*|для|бизнес\w*|ип|ооо)\b"," ",remainder)
    if re.sub(r"[\s.,–—:;()«»/+-]","",remainder):
        return None
    if rko and re.search(r"\bрко\b|расчетн\w*\s+счет",context):
        return {"provider":name,"public_title":"Расчётный счёт ПСБ",
                "description":"Расчётный счёт для предпринимателей и компаний.",
                "benefits":["Открытие счёта онлайн при соблюдении условий","Подписание документов дистанционно или на встрече","Управление счётом в интернет-банке"],
                "conditions":"Доступность дистанционного открытия зависит от документов и способа идентификации. Стоимость обслуживания и комиссии определяет тариф.",
                "source_url":rko,"source_checked":CHECKED,"category_reference":True}
    if not re.search(r"дебет|карт",context) or re.search(r"кредит|зарплат|премиум|детск|виртуальн|бизнес|предоплач",context):
        return None
    # A CRM label "Карта" is not proof of a specific debit product. Only
    # general ordering options are used for that label; no cashback/rate promise.
    if not re.search(r"дебет",context) and name!="ПСБ":
        return None
    if name=="ПСБ":
        benefits=["Подача заявки онлайн","Доставка карты в доступных городах","Получение карты в офисе банка"]
        if not re.search(r"дебет",context):
            debit="https://www.psbank.ru/personal/cards"
    elif name=="СберБанк":
        benefits=["Подача заявки онлайн","Управление картой в приложении","Возможность цифрового оформления карты Мир"]
    elif name=="Т-Банк":
        benefits=["Подача заявки онлайн","Управление картой в приложении","Пополнение онлайн и в банкоматах"]
    else:
        benefits=["Подача заявки онлайн","Доставка карты в доступных городах"]
        if name in ("Альфа-Банк","ВТБ"):
            benefits.append("Управление картой в приложении")
    kind="Дебетовая карта" if re.search(r"дебет",context) else "Банковская карта"
    return {"provider":name,"public_title":kind+" "+name,
            "description":kind+" для повседневных покупок и расчётов.",
            "benefits":benefits,"conditions":"Условия выпуска, обслуживания, доставки и программы лояльности зависят от выбранной карты и региона. Уточните актуальный тариф на сайте банка.",
            "source_url":debit,"source_checked":CHECKED,"category_reference":True}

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
        elif tag in ("p","br","li","div","h1","h2","h3","h4","h5","h6","ul","ol","tr","td","th","section","article"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "template"):
            self.skip = max(0,self.skip-1)
        elif tag in ("p","li","div","h1","h2","h3","h4","h5","h6","ul","ol","tr","td","th","section","article"):
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def plain(value, limit=4000):
    if not isinstance(value,str):
        return ""
    p = PlainText()
    try:
        p.feed(value[:max(20000, min(limit*4, 800000))])
    except ValueError:
        return ""
    return "\n".join(" ".join(line.split()) for line in "".join(p.parts).splitlines() if line.strip())[:limit]


def rko_evidence(item):
    """Read the whole bounded product description, including late product sections.

    This is OWNER-only evidence. It may contain private partner instructions;
    it must never be directly passed to the public-card model or public API.
    """
    return {"title":plain(item.get("title"),160),
            "short_description":plain(item.get("short_description"),12000),
            "description":plain(item.get("description"),120000)}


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


# Public provider domains reviewed independently. Ambiguous brands are deliberately
# not included. Do not fetch a referral link, a private cabinet or an arbitrary URL.
PUBLIC_LOAN_SITES = (
    (r"быстро[ -]?деньги|bistrodengi", "Быстроденьги", "https://bistrodengi.ru/online/"),
    (r"умные\s+наличные|smartcash", "Умные Наличные", "https://smartcash.ru/"),
    (r"money[ -]?man|мани[ -]?мен|манимен", "MoneyMan", "https://moneyman.ru/"),
    (r"миг[ -]?кредит|migcredit", "МигКредит", "https://migcredit.ru/zajmy-onlajn/"),
    (r"турбо[ -]?займ|turbozaim", "Турбозайм", "https://turbozaim.ru/zaymy/get-loan-card/"),
    (r"joy[ .-]?money|джой[ -]?мани", "Joymoney", "https://joy.money/how-to-take/"),

)


def official_product_page(title, category, provider, reference=None):
    if reference and reference.get("source_url"):
        return reference["source_url"], reference["provider"]
    label = normalized(title)
    context = normalized(f"{title} {category}")
    if not re.search(r"мфо|микрокредит|микрозайм|заем|займ",context):
        return "", ""
    if re.search(r"залог|авто|ипотек|бизнес|рефинанс",context):
        return "", ""
    matches = [(url,name) for pattern,name,url in PUBLIC_LOAN_SITES if re.search(pattern,label)]
    return matches[0] if len(matches)==1 else ("","")


def official_url_equal(value, expected):
    """Only allow the exact reviewed public product path, with harmless www/trailing slash."""
    try:
        a,b=urlsplit(value),urlsplit(expected)
        return bool(a.scheme=="https" and a.hostname and b.hostname
            and not a.username and not a.password and a.port in (None,443)
            and a.hostname.lower().removeprefix("www.")==b.hostname.lower().removeprefix("www.")
            and a.path.rstrip("/")==b.path.rstrip("/")
            and not a.query and not a.fragment)
    except (ValueError,TypeError):
        return False


async def fetch_official_text(url):
    key = os.environ.get("FIRECRAWL_API_KEY","").strip()
    if not key:
        return "", "not_configured"
    try:
        async with httpx.AsyncClient(timeout=24,follow_redirects=False) as client:
            response=await client.post("https://api.firecrawl.dev/v2/scrape",
                headers={"Authorization":"Bearer "+key},
                json={"url":url,"formats":["markdown"],"onlyMainContent":True,"timeout":20000})
            if response.status_code in (401,403):
                return "", "unauthorized"
            if response.status_code==402:
                return "", "quota"
            if response.status_code==429:
                return "", "rate_limited"
            response.raise_for_status()
            body=response.json()
        data=body.get("data") if isinstance(body,dict) and body.get("success") is True else None
        if not isinstance(data,dict):
            return "", "unavailable"
        metadata=data.get("metadata") or {}
        if not isinstance(metadata,dict) or metadata.get("statusCode",200)!=200 or metadata.get("error"):
            return "", "unavailable"
        # Require the final page identity rather than trusting an unrelated redirect.
        final_url=metadata.get("url") or metadata.get("sourceURL")
        if not isinstance(final_url,str) or not official_url_equal(final_url,url):
            return "", "official_no_facts"
        markdown=data.get("markdown")
        return (markdown[:50000],"found") if isinstance(markdown,str) and markdown.strip() else ("","official_no_facts")
    except (httpx.HTTPError,ValueError,TypeError):
        return "", "unavailable"


def extract_official_features(markdown, name, category):
    """Propose conservative, evidence-backed wording from public page text.
    No rates, amounts, guarantees, urgency or conditional free offers are inferred.
    Return short source excerpts for owner verification, not raw page copy for publication.
    """
    if not isinstance(markdown,str):
        return [], []
    brand=normalized(name).replace("-","").replace(" ","")
    compact=normalized(markdown).replace("-","").replace(" ","")
    aliases = {"moneyman": ("манимен","манимен"), "joymoney": ("джоймани",)}
    aliases["псб"]=("псб","промсвязьбанк")
    if len(brand)<3 or not any(a in compact for a in (brand,*aliases.get(brand,()))):
        return [], []
    is_loan=bool(re.search(r"мфо|заем|займ|микрокредит",normalized(category)))
    is_card=bool(re.search(r"карт",normalized(category)))
    is_rko=bool(re.search(r"рко|расчетн",normalized(category)))
    if not (is_loan or is_card or is_rko):
        return [], []
    patterns = (
        (r"(?:оформ(?:ить|ление|ляется)|под(?:ать|ача)|заполн(?:ить|ение))[^.!?\n]{0,80}(?:заявк|заем|займ)[^.!?\n]{0,65}(?:онлайн|дистанционно)|(?:заявк[ауи]|заем|займ)[^.!?\n]{0,55}(?:онлайн|дистанционно)", "Подача заявки онлайн", is_loan),
        (r"(?:перевод|перечисл|получ)[^.!?\n]{0,75}(?:на (?:банковскую |именную )?карту)", "Получение на карту при одобрении и соблюдении условий", is_loan),
        (r"(?:заявк[^.!?\n]{0,80}(?:круглосуточ|24/7)|круглосуточ[^.!?\n]{0,80}(?:заявк|оформлен))", "Круглосуточный приём заявок", is_loan),
        (r"(?:получ|перевод|перечисл|выдач|поступ)[^.!?\n]{0,85}(?:через|по)\s+сбп", "Получение через СБП при одобрении", is_loan),
        (r"(?:выбир|выбор|выбрат)[^.!?\n]{0,65}категори[^.!?\n]{0,55}к[еэ]шб[еэ]к|категори[^.!?\n]{0,55}к[еэ]шб[еэ]к[^.!?\n]{0,55}(?:выбир|выбор)", "Выбор категорий кешбэка по условиям программы", is_card),
        (r"(?:управля|управление)[^.!?\n]{0,55}карт[^.!?\n]{0,55}(?:приложени|онлайн)", "Управление картой в приложении или онлайн", is_card),
        (r"(?:заявк|оформ(?:ить|ление)|заказ)[^.!?\n]{0,70}(?:онлайн|на сайте)|онлайн[^.!?\n]{0,55}(?:заявк|оформлен)", "Подача заявки онлайн", is_card),
        (r"(?:доставк|доставим|доставляется)[^.!?\n]{0,55}(?:карт|курьер|город|дом)|(?:карт)[^.!?\n]{0,55}доставк", "Доставка карты по условиям банка", is_card),
        (r"бесплатн[^.!?\n]{0,40}обслужив|обслужив[^.!?\n]{0,40}бесплатн", "Бесплатное обслуживание при выполнении условий", is_card),
        (r"(?:открыть|открытие)[^.!?\n]{0,80}(?:счет|рко)[^.!?\n]{0,50}онлайн|(?:счет|рко)[^.!?\n]{0,60}онлайн", "Открытие счёта онлайн при соблюдении условий", is_rko),
        (r"(?:управля|управление|контрол)[^.!?\n]{0,75}(?:счет|финанс)[^.!?\n]{0,60}(?:интернет.банк|онлайн|приложени)", "Управление счётом в интернет-банке", is_rko),
    )
    benefits,evidence=[],[]
    # Reject navigation, links and numerical/conditional offers as sources of automatic claims.
    for raw in markdown.splitlines():
        line=re.sub(r"[*_#\x60]","",raw).strip(" \t-•")
        if not 8<=len(line)<=140 or "[" in line or "http" in line or "|" in line:
            continue
        if INTERNAL.search(line) or re.search(r"без отказ|гарантир|не\s+(?:предостав|доступ|возмож|начисл|включ|явля|осуществ|получ)|недоступ|исключ|не\s+бесплат",line,re.I):
            continue
        for pattern,claim,enabled in patterns:
            if enabled and claim not in benefits and re.search(pattern,normalized(line)):
                benefits.append(claim)
                evidence.append(line[:180])
        if len(benefits)>=4:
            break
    return benefits[:4],evidence[:4]


def named_bank_source(title, category, provider, links):
    """Select a uniquely matching product page on a reviewed official bank host.
    Search snippets are discovery only. Exact named-product words must survive
    in the result title and in the subsequently fetched page."""
    bank=bank_identity(title,provider)
    if not bank:
        return "", "", []
    pattern,name,debit,rko=bank
    context=normalized(f"{title} {category}")
    label=re.sub(pattern," ",normalized(title))
    tokens=re.findall(r"[a-zа-я0-9]+",label)
    generic=re.compile(r"^(?:дебетов\w*|кредитн\w*|банковск\w*|карт\w*|банк|счет\w*|расчетн\w*|рко|для|бизнес\w*|ип|ооо|оформлен\w*|онлайн|выдач\w*|открыти\w*)$")
    words=list(dict.fromkeys(t for t in tokens if len(t)>=3 and not generic.fullmatch(t)))
    if not words or len(words)>5 or any(t.isdigit() for t in words):
        return "", "", []
    domain=urlsplit(debit).hostname.removeprefix("www.")
    matches=set()
    for entry in links:
        try:
            u=urlsplit(entry["url"])
            if u.scheme!="https" or not u.hostname or u.hostname.removeprefix("www.")!=domain or u.username or u.password or u.port not in (443,None) or u.query or u.fragment:
                continue
            path=u.path.casefold()
            if re.search(r"/(?:help|faq|blog|news|article|articles|promo|promotion|press|rules)(?:/|$)",path):
                continue
            if re.search(r"карт",context):
                if not re.search(r"card|kart",path) or ("дебет" in context and re.search(r"credit|kredit",path)) or ("кредит" in context and re.search(r"debit|debet",path)):
                    continue
            elif re.search(r"рко|расчетн",context):
                if not re.search(r"business|rko|cashservice|raschetn",path):
                    continue
            elif re.search(r"регистрац",context):
                if not re.search(r"registration|registr|business",path):
                    continue
            else:
                continue
            result_title=normalized(entry.get("title",""))
            if not all(re.search(r"(?<!\w)"+re.escape(w)+r"(?!\w)",result_title) for w in words):
                continue
            matches.add(urlunsplit((u.scheme,u.netloc,u.path.rstrip("/") or "/","","")))
        except (ValueError,TypeError,KeyError):
            continue
    return (next(iter(matches)),name,words) if len(matches)==1 else ("","",[])

async def research_official_product(title, category, provider, reference=None):
    url,name=official_product_page(title,category,provider,reference)
    words=[]
    if not url:
        links,status=await find_web_sources(title,provider)
        url,name,words=named_bank_source(title,category,provider,links)
        if not url:
            return {"web_sources":links,"web_status":status}
    markdown,status=await fetch_official_text(url)
    if status!="found":
        return {"web_sources":[{"url":url,"title":name+" · официальный сайт","description":""}],"web_status":status}
    if words and not all(re.search(r"(?<!\w)"+re.escape(w)+r"(?!\w)",normalized(markdown)) for w in words):
        return {"web_sources":[{"url":url,"title":name+" · официальный сайт","description":""}],"web_status":"official_no_facts"}
    from .storefront_ai import official_facts
    benefits,evidence=extract_official_features(markdown,name,category)
    result={"web_sources":[{"url":url,"title":name+" · официальный сайт","description":""}],
            "web_status":"official_extracted" if benefits else "official_no_facts",
            "official_evidence":evidence,
            "_public_ai_facts":official_facts(markdown)}
    result.update({"provider":name,"source_url":url})
    if benefits:
        result["official_benefits"]=benefits
    return result



def concise_card_copy(result, category):
    """Select short facts from the same product's source evidence.

    Keep conditions, don't use search snippets or partner instructions, and
    never introduce a promotion, approval probability, price or delivery time.
    """
    cat=normalized(category)
    loan=bool(re.search(r"мфо|микрокредит|микрозайм|заем|займ",cat))
    card=bool(re.search(r"карт",cat))
    evidence=result.get("rko_evidence") or {}
    explicit=[x for x in result.get("benefits",[]) if isinstance(x,str)]
    explicit+=rko_benefit_candidates(evidence)
    official=[x for x in result.get("official_evidence",[]) if isinstance(x,str)]
    short=evidence.get("short_description","")
    short_lines=short.splitlines() if isinstance(short,str) else []
    selected=[]
    details=[]
    original=str(result.get("conditions") or "")
    def add(label, source, keep=False):
        if label in selected or len(selected)>=4:
            return
        if keep and source not in original and source not in details:
            if len(original)+sum(len(x)+1 for x in details)+len(source)+40>2500:
                return
            details.append(source)
        selected.append(label)
    for raw,allow_generic in [(x,False) for x in official+short_lines]+[(x,True) for x in explicit]:
        value=" ".join(raw.split()).strip(" .")
        n=normalized(value)
        if not 8<=len(value)<=140 or INTERNAL.search(value) or re.search(r"не\s+(?:предостав|доступ|возмож|начисл|включ|явля|осуществ|получ)|недоступ|исключ|не\s+бесплат|без отказ|гарантир",n):
            continue
        # A shortened claim must not discard a qualification or a numerical condition.
        qualified=bool(re.search(r"\d|[%₽$€]|\bесли\b|\bпри\b|только|кроме|зависит|после",n))
        if loan and re.search(r"заявк.*онлайн|онлайн.*заявк|дистанционн.*оформ",n):
            add("Заявка онлайн",value,qualified)
        elif loan and re.search(r"заявк.*круглосуточ|круглосуточ.*заявк",n):
            add("Заявки 24/7",value,qualified)
        elif loan and re.search(r"(?:получ|перевод|перечисл|выдач).*сбп",n):
            add("Через СБП после одобрения",value,True)
        elif loan and re.search(r"(?:получ|перевод|перечисл|выдач).*на.*карт",n):
            add("На карту после одобрения",value,qualified)
        elif card and re.search(r"к[еэ]шб[еэ]к",n) and re.search(r"категори|рубл|покупк|программ|повышен",n):
            add("Выбор категорий кешбэка" if re.search(r"выбор|выбира",n) and re.search(r"категори",n) else "Кешбэк по условиям программы",value,True)
        elif card and re.search(r"доставк",n):
            add("Доставка карты в доступных городах" if "город" in n or "регион" in n else "Доставка карты",value,True)
        elif card and re.search(r"бесплатн.*обслужив|обслужив.*бесплатн",n):
            add("Бесплатное обслуживание при выполнении условий",value,True)
        elif card and re.search(r"заявк.*онлайн|онлайн.*заявк|оформлен.*онлайн",n):
            add("Заявка онлайн",value,qualified)
        elif card and re.search(r"управлен.*карт.*(?:приложен|онлайн)|(?:мобильн|интернет).банк",n):
            add("Управление картой в приложении" if "приложен" in n else "Мобильный или интернет-банк",value,qualified)
        elif allow_generic and not re.search(r"\d|[%₽$€]|мгновен|быстр|срочн|бесплат|без процент|без услов|любу[ю]|лучш|максим|повышен",n) and eligible_public_excerpt(value,100):
            add(value,value)
    if not selected:
        # A matched RKO short description can support a modest draft even when
        # there are no supported benefit claims. Do not copy search snippets,
        # infer features, or delete existing terms. Refuse ambiguous/private copy.
        candidate=rko_candidate(evidence)
        if not candidate or len(candidate)>220:
            return None
        return {"description":" ".join(candidate.split()),"benefits":[],
                "conditions":original,"limited":True}
    conditions=original
    if details:
        conditions=(original+"\n\nУточнения из источника:\n"+"\n".join(details)).strip()
    description=" ".join(str(result.get("description") or "").split())
    if loan:
        if result.get("source_url")=="https://boostra.ru/" and normalized(result.get("provider"))=="boostra":
            description="Онлайн-сервис займов. Кредитор — МФО-партнёр."
        else:
            description="Потребительский заём. Сумма, срок и стоимость зависят от индивидуальных условий договора."
    elif card:
        description="Банковская карта для покупок и повседневных расходов."
        if re.search(r"кредит",cat+" "+normalized(result.get("public_title"))):
            description="Кредитная карта. Проверьте стоимость кредита и условия погашения."
    elif len(description)>220:
        return None
    return {"description":description,"benefits":selected,"conditions":conditions}
