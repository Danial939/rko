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

async def search_catalog(query, max_pages=30):
    """Bounded catalog search; report incomplete scans explicitly."""
    q = str(query).strip().casefold()
    if not q:
        raise CatalogError("Введите название или UUID")
    matches, seen = [], set()
    for page in range(1, max_pages + 1):
        data = await offer_list({"page": page, "per_page": 10})
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            raise CatalogError("Неожиданная структура каталога")
        pagination = data.get("pagination") or {}
        if pagination.get("page") != page:
            raise CatalogError("API не подтвердил номер страницы")
        for item in data["items"]:
            if not isinstance(item, dict):
                continue
            ident = str(item.get("uuid") or "")
            if not ident or ident in seen:
                continue
            seen.add(ident)
            if q == ident.casefold() or q in str(item.get("title", "")).casefold():
                matches.append(item)
        pages = pagination.get("pages")
        if isinstance(pages, int) and page >= pages:
            return matches, {"scanned": len(seen), "complete": True}
        if not data["items"]:
            break
    return matches, {"scanned": len(seen), "complete": False}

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
