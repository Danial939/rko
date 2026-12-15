import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from app import client_bot, storefront


class ClientIntakeTests(unittest.IsolatedAsyncioTestCase):
    async def test_resolve_manager_contact_from_verified_private_chat(self):
        owner = SimpleNamespace(get_chat=AsyncMock(return_value=SimpleNamespace(id=101, type="private", username="manager_test")))
        self.assertEqual(await client_bot.resolve_manager_username(owner, 101), "manager_test")
        owner.get_chat.assert_awaited_once_with(101)
        self.assertEqual(await client_bot.resolve_manager_username(owner, 101, "@other_manager"), "other_manager")
        owner.get_chat.assert_awaited_once_with(101)
        owner.get_chat.return_value = SimpleNamespace(id=102, type="private", username="other_manager")
        self.assertEqual(await client_bot.resolve_manager_username(owner, 101), "")
        owner.get_chat.return_value = SimpleNamespace(id=101, type="supergroup", username="other_manager")
        self.assertEqual(await client_bot.resolve_manager_username(owner, 101), "")
        owner.get_chat.return_value = SimpleNamespace(id=101, type="private", username=None)
        self.assertEqual(await client_bot.resolve_manager_username(owner, 101), "")
        owner.get_chat.side_effect = RuntimeError("private error")
        self.assertEqual(await client_bot.resolve_manager_username(owner, 101), "")
        with self.assertRaises(ValueError):
            await client_bot.resolve_manager_username(owner, 101, "https://example.test")

    async def test_storefront_links_exact_published_offer(self):
        offer = SimpleNamespace(id=12, name="Test offer", lead_type="РКО", referral_url="", active=True)
        publication = {12: {"published": True, "mode": "assisted", "description": "Public text", "public_title": "Client-facing title"}}
        with patch.object(storefront.settings, "owner_telegram_id", 101), \
             patch.object(client_bot, "is_ready", return_value=True), \
             patch.object(storefront, "rows", AsyncMock(return_value=publication)), \
             patch.object(storefront.db, "list_offers", AsyncMock(return_value=[offer])), \
             patch.object(storefront.db, "get_offer", AsyncMock(return_value=offer)):
            result = json.loads((await storefront.public_offers(None)).text)
            self.assertEqual(result[0]["url"], "https://t.me/clientrkobot?start=offer_12")
            self.assertEqual((await client_bot.published_offer("offer_12")).name, "Client-facing title")
            publication[12]["published"] = False
            self.assertIsNone(await client_bot.published_offer("offer_12"))

    async def test_repeated_click_does_not_duplicate_request(self):
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        try:
            with patch.object(client_bot.db, "engine", engine), \
                 patch.object(client_bot.db, "Session", async_sessionmaker(engine)):
                await client_bot.init_intake()
                user = SimpleNamespace(id=456, username="test_user", full_name="Synthetic")
                first = SimpleNamespace(id="first", from_user=user)
                second = SimpleNamespace(id="second", from_user=user)
                self.assertTrue(await client_bot.record_request(first, 101, "rko", "threads", None, "РКО"))
                self.assertFalse(await client_bot.record_request(second, 101, "rko", "threads", None, "РКО"))
                self.assertEqual(len(await client_bot.list_requests(101)), 1)
                self.assertEqual(await client_bot.list_requests(102), [])
        finally:
            await engine.dispose()
