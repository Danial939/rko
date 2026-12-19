"""Smoke tests for the public boundary using synthetic records only."""
import json
import base64
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app import storefront


class StorefrontTests(unittest.IsolatedAsyncioTestCase):
    def test_autofill_never_copies_internal_partner_terms(self):
        offer = SimpleNamespace(lead_type="РКО", name="Альфа AG — Регбиз internal", target_action="PRIVATE CONDITION", partner_reward=99999)
        result = storefront.draft_suggestion(offer, "Альфа-Банк")
        self.assertEqual(result["public_title"], "Регистрация бизнеса")
        self.assertEqual(result["provider"], "Альфа-Банк")
        self.assertEqual(result["recommended_mode"], "assisted")
        self.assertEqual(result["benefits"], [])
        self.assertEqual(result["conditions"], "")
        self.assertNotIn("PRIVATE CONDITION", str(result))
        self.assertNotIn("99999", str(result))
        self.assertNotIn("internal", str(result))

    def test_readiness_and_loan_templates(self):
        offer = SimpleNamespace(lead_type="МФО", name="Private test", referral_url="")
        self.assertEqual(storefront.draft_suggestion(offer)["recommended_mode"], "direct")
        issues = storefront.publication_issues(offer, {"mode":"direct"}, True)
        self.assertEqual(set(issues), {"Нет публичного названия", "Нет описания", "Нет HTTPS-ссылки"})
        offer.referral_url = "https://example.test/offer"
        self.assertEqual(storefront.publication_issues(offer, {"mode":"direct", "public_title":"Заём", "description":"Условия"}, True), [])

    async def test_publish_requires_public_title(self):
        offer = SimpleNamespace(active=True, referral_url="https://example.test/offer")
        request = SimpleNamespace(match_info={"id":"1"}, json=AsyncMock(return_value={"mode":"direct","description":"Public text","source_url":"https://example.test/tariff","published":True}))
        class Request(dict):
            pass
        req = Request(uid=101)
        req.match_info, req.json = request.match_info, request.json
        with patch.object(storefront.db, "get_offer", AsyncMock(return_value=offer)), patch.object(storefront, "rows", AsyncMock(return_value={})):
            response = await storefront.admin_save(req)
        self.assertEqual(response.status, 400)
        self.assertIn("название", json.loads(response.text)["error"])

    async def test_publish_manual_other_partner_without_rko_or_source_url(self):
        class Request(dict):
            match_info = {"id": "1"}
        req = Request(uid=101)
        benefits = ["Заявка онлайн", "Бесплатное обслуживание", "Пятый пункт", "Четвёртый пункт", "Ещё одно преимущество"]
        body = {"published": True, "public_title": "Карта", "description": "Условия проверены",
                "mode": "direct", "benefits": benefits}
        req.json = AsyncMock(return_value=body)
        offer = SimpleNamespace(id=1, active=True, platform="Альфа-Банк", name="Карта",
                                lead_type="Карты", referral_url="https://example.test/card")
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        try:
            with patch.object(storefront.db, "engine", engine), patch.object(storefront.db, "Session", async_sessionmaker(engine)), patch.object(storefront.db, "get_offer", AsyncMock(return_value=offer)), patch.object(storefront.db, "list_offers", AsyncMock(return_value=[offer])), patch.object(storefront.settings, "owner_telegram_id", 101), patch.object(storefront.settings, "subscription_gate_enabled", False), patch("app.rko_group.offer_detail", AsyncMock()) as detail:
                await storefront.init_storefront()
                self.assertEqual((await storefront.admin_save(req)).status, 400)
                body["conditions_confirmed"] = True
                self.assertEqual((await storefront.admin_save(req)).status, 200)
                row = (await storefront.rows(101))[1]
                self.assertEqual(row["rko_uuid"], "")
                self.assertEqual(row["source_url"], "")
                self.assertEqual(row["source_checked"], "")
                data = json.loads((await storefront.public_offers(None)).text)
                self.assertEqual(data[0]["benefits"], benefits)
                detail.assert_not_awaited()
        finally:
            await engine.dispose()

    def test_https_links(self):
        for value in ("javascript:alert(1)", "http://example.test", "https://user:pass@example.test", "//example.test", ""):
            self.assertEqual(storefront.safe_url(value), "")
        self.assertEqual(storefront.safe_url("https://example.test/offer"), "https://example.test/offer")

    def test_logo_rejects_svg_and_disguised_markup(self):
        svg = base64.b64encode(b"<svg></svg>").decode()
        self.assertIsNone(storefront.safe_raster("data:image/svg+xml;base64," + svg))
        self.assertIsNone(storefront.safe_raster("data:image/png;base64," + svg))
        self.assertEqual(storefront.card_fields({"benefits_json": '["One","Two"]'})["benefits"], ["One", "Two"])

    async def test_existing_storefront_migration_preserves_publication(self):
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        try:
            async with engine.begin() as conn:
                await conn.execute(text("CREATE TABLE storefront_offers (owner_id INTEGER, offer_id INTEGER, description TEXT, mode TEXT, published BOOLEAN, PRIMARY KEY(owner_id, offer_id))"))
                await conn.execute(text("INSERT INTO storefront_offers VALUES (1, 2, 'Existing', 'direct', 1)"))
            with patch.object(storefront.db, "engine", engine), patch.object(storefront.db, "Session", async_sessionmaker(engine)):
                await storefront.init_storefront()
                await storefront.init_storefront()
                row = (await storefront.rows(1))[2]
                self.assertEqual(row["description"], "Existing")
                self.assertTrue(row["published"])
                self.assertEqual(storefront.card_fields(row)["benefits"], [])
        finally:
            await engine.dispose()

    async def test_only_published_direct_offers_and_public_fields(self):
        def offer(i, url="https://example.test/offer"):
            return SimpleNamespace(id=i, name=f"Test {i}", lead_type="Test",
                referral_url=url, partner_reward=999, client_payout=123, owner_id=101)
        offers = [offer(1), offer(2), offer(3), offer(4, "javascript:alert(1)")]
        saved = {
            1: {"published": True, "mode": "direct", "description": "Public text"},
            2: {"published": False, "mode": "direct", "description": "Hidden"},
            3: {"published": True, "mode": "assisted", "description": "Not ready"},
            4: {"published": True, "mode": "direct", "description": "Invalid link"},
        }
        with patch.object(storefront.settings, "owner_telegram_id", 101), \
             patch.object(storefront, "rows", AsyncMock(return_value=saved)), \
             patch.object(storefront.db, "list_offers", AsyncMock(return_value=offers)):
            response = await storefront.public_offers(None)
        data = json.loads(response.text)
        self.assertEqual([x["id"] for x in data], [1])
        self.assertEqual(set(data[0]), {"id", "name", "category", "description", "mode", "url", "provider", "benefits", "conditions", "logo_url", "is_loan", "loan_check", "contact_available"})
        self.assertFalse(data[0]["is_loan"])
        self.assertEqual(data[0]["loan_check"]["account_rule"],"")
        self.assertNotIn("reviewed",data[0]["loan_check"])
        self.assertNotIn("partner_reward",data[0]["loan_check"])
        self.assertEqual(response.headers["Cache-Control"], "no-store")


if __name__ == "__main__":
    unittest.main()
