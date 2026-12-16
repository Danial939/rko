"""HTTP integration of public and owner-only endpoints using synthetic data."""
import hashlib
import hmac
import json
import time
import unittest
from types import SimpleNamespace
from urllib.parse import urlencode
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import TestClient, TestServer
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from app import database as db, webapp, storefront, client_bot
from app.models import Base

TOKEN = "synthetic-token-not-valid-in-telegram"


def signed(uid, age=0):
    fields = {"auth_date": str(int(time.time()) - age), "user": json.dumps({"id": uid})}
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return {"X-Init-Data": urlencode(fields)}


class HttpFlowTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_routes_and_owner_boundary(self):
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            with patch.object(db, "engine", engine), patch.object(db, "Session", async_sessionmaker(engine, expire_on_commit=False)), patch.object(webapp.settings, "owner_telegram_id", 101), patch.object(webapp.settings, "bot_token", TOKEN), patch.object(client_bot, "is_ready", return_value=True):
                offer = await db.add_offer(101, platform="Test", lead_type="РКО", name="PRIVATE NAME", target_action="PRIVATE INSTRUCTION", partner_reward=98765)
                app = webapp.make_app(AsyncMock(), AsyncMock())
                async with TestClient(TestServer(app)) as client:
                    page = await client.get("/storefront")
                    self.assertEqual(page.status, 200)
                    self.assertIn("no-store", page.headers["Cache-Control"])
                    font = await client.get("/storefront-font/manrope.ttf")
                    self.assertEqual(font.status, 200)
                    self.assertGreater(len(await font.read()), 1000)
                    self.assertEqual(await (await client.get("/public/contact")).json(), {"consultation_available": True})
                    self.assertEqual(await (await client.get("/public/offers")).json(), [])
                    for headers in ({}, signed(102), signed(101, age=-3600), signed(101, age=90000)):
                        self.assertEqual((await client.get("/api/storefront", headers=headers)).status,403)
                        self.assertEqual((await client.get("/api/client-requests", headers=headers)).status,403)
                    headers = signed(101)
                    response=await client.post(f"/api/storefront/{offer.id}/tracking",headers=headers,json={"landing_uuid":"bad"})
                    self.assertEqual(response.status,400)
                    self.assertIn("UUID лендинга",(await response.json())["error"])
                    self.assertEqual((await client.post(f"/api/storefront/{offer.id}/tracking",headers=signed(102),json={"landing_uuid":"bad"})).status,403)
                    cards = await (await client.get("/api/storefront", headers=headers)).json()
                    self.assertTrue(cards[0]["has_card"])
                    self.assertFalse(cards[0]["published"])
                    detail = await client.get(f"/api/storefront/{offer.id}",headers=headers)
                    self.assertEqual(detail.status,200)
                    card = await detail.json()
                    self.assertEqual(card["id"],offer.id)
                    self.assertEqual(card["name"],"PRIVATE NAME")
                    self.assertNotIn("PRIVATE INSTRUCTION",str(card))
                    self.assertNotIn("98765",str(card))
                    self.assertEqual((await client.get(f"/api/storefront/{offer.id}",headers=signed(102))).status,403)
                    self.assertEqual((await client.get("/api/storefront/999999",headers=headers)).status,404)

                    response = await client.put(f"/api/storefront/{offer.id}",headers=headers,json={"public_title":"Расчётный счёт","description":"Synthetic public text","mode":"assisted","source_url":"https://example.test/tariff","published":True})
                    self.assertEqual(response.status,200)
                    public = await (await client.get("/public/offers")).json()
                    self.assertEqual(len(public),1)
                    self.assertEqual(public[0]["name"],"Расчётный счёт")
                    self.assertNotIn("PRIVATE",str(public))
                    self.assertNotIn("98765",str(public))
                    logo = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jR1sAAAAASUVORK5CYII="
                    body={"public_title":"Расчётный счёт","description":"Synthetic public text","mode":"assisted","source_url":"https://example.test/tariff","published":True,"show_logo":True,"public_logo_data":logo}
                    self.assertEqual((await client.put(f"/api/storefront/{offer.id}",headers=headers,json={**body,"public_logo_data":"data:image/svg+xml;base64,AAAA"})).status,400)
                    self.assertEqual((await client.put(f"/api/storefront/{offer.id}",headers=headers,json=body)).status,200)
                    public = await (await client.get("/public/offers")).json()
                    self.assertEqual(public[0]["logo_url"],f"/public/offers/{offer.id}/logo")
                    self.assertNotIn("public_logo_data",public[0])
                    self.assertEqual((await client.get(f"/public/offers/{offer.id}/logo")).status,200)
                    self.assertEqual((await client.get(f"/api/storefront/{offer.id}/preview-logo",headers=signed(102))).status,403)
                    self.assertEqual((await (await client.get(f"/api/storefront/{offer.id}/preview-logo",headers=headers)).json())["data"],logo)
                    self.assertFalse((await db.get_offer(101,offer.id)).logo_data)

                    # A storefront-only URL must not alter the CRM record or leak source details.
                    url = "https://example.test/customer"
                    response = await client.put(f"/api/storefront/{offer.id}",headers=headers,json={"public_title":"Расчётный счёт","description":"Synthetic public text","mode":"direct","source_url":"https://example.test/tariff","client_url":url,"published":True})
                    self.assertEqual(response.status,200)
                    public = await (await client.get("/public/offers")).json()
                    self.assertEqual(public[0]["url"],url)
                    self.assertNotIn("source_url",public[0])
                    self.assertNotIn("rko_uuid",public[0])
                    self.assertFalse((await db.get_offer(101,offer.id)).referral_url)
                    click=await client.post("/public/analytics",json={"event":"click","source":"storefront","offer_id":offer.id})
                    self.assertEqual(click.status,204)
                    response = await client.put(f"/api/storefront/{offer.id}",headers=headers,json={"public_title":"Расчётный счёт","description":"Synthetic public text","mode":"direct","source_url":"https://example.test/tariff","client_url":"https://rko-group.ru/lk/offer/123","published":True})
                    self.assertEqual(response.status,400)
                    # Restore assisted mode so the remainder of the client-request test is realistic.
                    response = await client.put(f"/api/storefront/{offer.id}",headers=headers,json={"public_title":"Расчётный счёт","description":"Synthetic public text","mode":"assisted","source_url":"https://example.test/tariff","published":True})
                    self.assertEqual(response.status,200)

                    cb = SimpleNamespace(id="http-test", from_user=SimpleNamespace(id=501, username="synthetic_user", full_name="Synthetic"))
                    await client_bot.record_request(cb,101,f"offer_{offer.id}","storefront",offer.id,"Расчётный счёт")
                    requests = await (await client.get("/api/client-requests",headers=headers)).json()
                    self.assertEqual(requests["items"][0]["status"],"new")
                    for created in (True,False):
                        response = await client.post("/api/client-requests/convert",headers=headers,json={"request_id":"http-test","offer_id":offer.id})
                        self.assertEqual(response.status,200)
                        self.assertEqual((await response.json())["created"],created)
                    self.assertEqual(len(await (await client.get("/api/leads",headers=headers)).json()),1)
        finally:
            await engine.dispose()
