"""Bounded public brand image lookup. Never fetch CRM/referral URLs."""
import base64
import re
import time
import httpx

# Only public, reviewed domains; no arbitrary URLs or search-result images.
LOAN_DOMAINS = (
    (r"boostra|бустра", "boostra.ru"),
    (r"быстро[ -]?деньги|bistrodengi", "bistrodengi.ru"),
    (r"умные\s+наличные|smartcash", "smartcash.ru"),
    (r"займер|zaymer|zaimer", "zaymer.ru"),
    (r"money[ -]?man|мани[ -]?мен", "moneyman.ru"),
    (r"екапуста|ekapusta", "ekapusta.ru"),
    (r"webbankir|в[еэ]б[ -]?банкир", "webbankir.ru"),
    (r"миг[ -]?кредит|migcredit", "migcredit.ru"),
    (r"турбо[ -]?займ|turbozaim", "turbozaim.ru"),
    (r"лайм[ -]?займ|lime[ -]?zaim", "lime-zaim.ru"),
    (r"joy[ .-]?money|джой[ -]?мани", "joy.money"),
)
BANK_ALIASES = {
    "tbank": r"т[ -]?банк|т[ -]?бизнес|тинькофф|tbank|tinkoff",
    "alfabank": r"альфа[ -]?(?:банк|карта|карт[ыу]|бизнес)|alfabank",
    "sberbank": r"сбербанк|сбер|sberbank",
    "vtb": r"втб|vtb",
    "gazprombank": r"газпромбанк|гпб",
    "psbank": r"промсвязьбанк|псб",
    "tochka": r"банк\s+точка|точка[ -]?банк",
    "open": r"банк\s+открытие",
    "mtsbank": r"мтс[ -]?банк",
    "ozon": r"озон[ -]?банк|ozon[ -]?банк",
    "wb-bank": r"wb[ -]?банк|вб[ -]?банк|вайлдберриз[ -]?банк",
    "otpbank": r"отп[ -]?банк",
    "lockobank": r"локо[ -]?банк",
    "yandex": r"яндекс[ -]?банк",
    "bcs-bank": r"бкс[ -]?банк",
    "ingobank": r"инго[ -]?банк",
}
# Fallback for frequently used banks if the existing pack has no image.
BANK_DOMAINS = {
    "tbank":"tbank.ru", "alfabank":"alfabank.ru", "sberbank":"sberbank.ru",
    "vtb":"vtb.ru", "gazprombank":"gazprombank.ru", "psbank":"psbank.ru",
    "tochka":"tochka.com", "sovcombank":"sovcombank.ru", "mtsbank":"mtsbank.ru",
    "ozon":"bank.ozon.ru", "otpbank":"otpbank.ru", "modulbank":"modulbank.ru",
    "rshb":"rshb.ru", "domrfbank":"bank.domrf.ru", "akbars":"akbars.ru",
}
# Do not match generic words in product titles.
AMBIGUOUS = {"open","tochka","mtsbank","ozon","wb-bank","otpbank","lockobank",
             "yandex","bcs-bank","ingobank","oney","sbp","ing","qiwibank"}
_cache = {}

def match_brand(title, slug="", advertiser=""):
    from .webapp import LOGOS, LOGO_SLUGS
    def norm(s):
        return " ".join(str(s or "").casefold().replace("ё","е").split())
    title, advertiser = norm(title), norm(advertiser)
    def hits(label, exact=False):
        found = set()
        for key, name in LOGOS:
            pattern = BANK_ALIASES.get(key)
            if (label == norm(name) or (pattern and re.search(r"(?<!\w)(?:"+pattern+r")(?!\w)",label))
                or (key not in AMBIGUOUS and not exact and re.search(r"(?<!\w)"+re.escape(norm(name))+r"(?!\w)",label))):
                found.add(("bank",key))
        for pattern, domain in LOAN_DOMAINS:
            if re.search(r"(?<!\w)(?:"+pattern+r")(?!\w)",label):
                found.add(("domain",domain))
        return found
    matches = hits(title) | hits(advertiser, True)
    if slug in LOGO_SLUGS:
        matches.add(("bank",slug))
    return next(iter(matches)) if len(matches)==1 else None

def logo_urls(brand):
    from .webapp import LOGO_URL, LOGO_SLUGS
    if not brand:
        return []
    kind, key = brand
    if kind == "bank" and key in LOGO_SLUGS:
        urls = [LOGO_URL.format(slug=key)]
        domain = BANK_DOMAINS.get(key)
    elif kind == "domain" and key in {d for _,d in LOAN_DOMAINS}:
        urls, domain = [], key
    else:
        return []
    if domain:
        urls.append("https://logoapi.sh/"+domain+".png?size=128")
    return urls

async def fetch_png(url):
    """Fixed source only, bounded response, no redirects and no fabricated tiles."""
    try:
        async with httpx.AsyncClient(timeout=6, follow_redirects=False) as client:
            async with client.stream("GET",url,headers={"Accept":"image/png"}) as response:
                if response.status_code!=200 or response.headers.get("content-type","").split(";")[0].strip().lower()!="image/png":
                    return ""
                if response.headers.get("X-Logo-Fallback","").lower()=="tile":
                    return ""
                raw=bytearray()
                async for chunk in response.aiter_bytes(chunk_size=16384):
                    raw.extend(chunk)
                    if len(raw)>300000:
                        return ""
        if len(raw)<33 or raw[:8]!=b"\x89PNG\r\n\x1a\n" or raw[12:16]!=b"IHDR":
            return ""
        width,height=int.from_bytes(raw[16:20],"big"),int.from_bytes(raw[20:24],"big")
        if not (16<=width<=2048 and 16<=height<=2048 and max(width,height)>=32):
            return ""
        return "data:image/png;base64,"+base64.b64encode(raw).decode()
    except (httpx.HTTPError,ValueError):
        return ""

async def suggest_logo(offer, advertiser=""):
    brand=match_brand(getattr(offer,"name",""),getattr(offer,"logo_slug",""),advertiser)
    if not brand:
        return ""
    cached=_cache.get(brand)
    if cached and time.monotonic()<cached[0]:
        return cached[1]
    result=""
    for url in logo_urls(brand):
        result=await fetch_png(url)
        if result:
            break
    _cache[brand]=(time.monotonic()+(86400 if result else 300),result)
    return result
