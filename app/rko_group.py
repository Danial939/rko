"""Read-only official RKO Group catalog integration."""
import os
from uuid import UUID
import httpx

BASE = "https://rko-group.ru/api/app/v1"

class CatalogError(Exception):
    pass

async def request(method, path, **kwargs):
    key = os.environ.get("RKO_GROUP_API_KEY", "").strip()
    if not key:
        raise CatalogError("RKO_GROUP_API_KEY не настроен")
    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=False) as client:
            response = await client.request(method, BASE + path,
                headers={"X-API-Key": key, "Accept": "application/json"}, **kwargs)
        if response.status_code != 200:
            raise CatalogError(f"RKO Group: HTTP {response.status_code}")
        body = response.json()
        if not isinstance(body, dict) or body.get("error") or "data" not in body:
            raise CatalogError("Неожиданный ответ каталога")
        return body["data"]
    except (httpx.HTTPError, ValueError):
        raise CatalogError("Не удалось получить данные RKO Group") from None

async def offer_detail(offer_uuid):
    try:
        ident = str(UUID(str(offer_uuid)))
    except ValueError:
        raise CatalogError("Для карточки API требуется UUID оффера") from None
    return await request("GET", "/offer/" + ident)

async def offer_list(filters=None):
    return await request("POST", "/offer/list", json=filters or {})

async def categories():
    return await request("GET", "/offer/category-tree")

async def search_first_page(query):
    """Search the returned catalog page; never claim an exhaustive search."""
    data = await offer_list()
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise CatalogError("Неожиданная структура каталога")
    q = str(query).strip().casefold()
    if not q:
        raise CatalogError("Введите название или UUID")
    matches = [item for item in data["items"] if isinstance(item, dict)
               and (q == str(item.get("uuid", "")).casefold()
                    or q in str(item.get("title", "")).casefold())]
    return matches, data.get("pagination", {})

def catalog_preview(item):
    """Private CRM preview; not a public product description."""
    category = item.get("category") or {}
    advertiser = item.get("advertiser") or {}
    return {"uuid": item.get("uuid"), "title": item.get("title"),
            "category": category, "advertiser": advertiser,
            "state": item.get("state"), "access_level": item.get("access_level"),
            "logo_uuid": item.get("logo_uuid"),
            "target_actions": item.get("target_actions"),
            "user_rate": item.get("user_rate")}
