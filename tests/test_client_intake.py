import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from aiogram.exceptions import TelegramNetworkError
from aiogram.methods import GetMe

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

    async def test_client_bot_recovers_transient_startup_failure(self):
        failed=SimpleNamespace(get_me=AsyncMock(side_effect=TelegramNetworkError(GetMe(),"temporary")),session=SimpleNamespace(close=AsyncMock()))
        healthy=SimpleNamespace(get_me=AsyncMock(return_value=SimpleNamespace(username=client_bot.BOT_USERNAME)),
            get_webhook_info=AsyncMock(return_value=SimpleNamespace(url="")),session=SimpleNamespace(close=AsyncMock()))
        async def polling(*args,**kwargs):
            self.assertTrue(client_bot.is_ready())
            raise asyncio.CancelledError()
        dispatcher=MagicMock()
        dispatcher.start_polling=AsyncMock(side_effect=polling)
        with patch.object(client_bot.settings,"client_bot_token","synthetic-client"),patch.object(client_bot.settings,"bot_token","synthetic-owner"),patch.object(client_bot.settings,"owner_telegram_id",101),patch.object(client_bot.settings,"manager_username","manager_test"),patch.object(client_bot,"Bot",side_effect=[failed,healthy]),patch.object(client_bot,"Dispatcher",return_value=dispatcher),patch.object(client_bot.asyncio,"sleep",AsyncMock()) as sleep:
            with self.assertRaises(asyncio.CancelledError):
                await client_bot.run_client_bot(SimpleNamespace())
            sleep.assert_awaited_once_with(2)
        failed.session.close.assert_awaited_once()
        healthy.session.close.assert_awaited_once()
        dispatcher.include_router.assert_called_once()
        self.assertFalse(client_bot.is_ready())

    async def test_client_bot_never_retries_unexpected_identity(self):
        wrong=SimpleNamespace(get_me=AsyncMock(return_value=SimpleNamespace(username="unexpected_bot")),session=SimpleNamespace(close=AsyncMock()))
        with patch.object(client_bot.settings,"client_bot_token","synthetic-client"),patch.object(client_bot.settings,"bot_token","synthetic-owner"),patch.object(client_bot.settings,"owner_telegram_id",101),patch.object(client_bot.settings,"manager_username","manager_test"),patch.object(client_bot,"Bot",return_value=wrong),patch.object(client_bot.asyncio,"sleep",AsyncMock()) as sleep:
            await client_bot.run_client_bot(SimpleNamespace())
            sleep.assert_not_awaited()
        wrong.session.close.assert_awaited_once()
        self.assertFalse(client_bot.is_ready())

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
