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
