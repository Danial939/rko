"""Reviewed public-product references. Match explicit product identity, never partner rates.
References were checked against provider pages on 2026-12-16. No numerical promotions
are inferred; confirm the actual campaign and current tariffs before publication.
"""
import re
from copy import deepcopy

CHECKED = "2026-12-16"
PROFILES = (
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
        and re.search(p["bank"], bank) and p["required"] in context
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
