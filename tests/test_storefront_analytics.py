import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiohttp import web
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from app import storefront, storefront_analytics as analytics, client_bot


class AnalyticsTests(unittest.IsolatedAsyncioTestCase):
    def test_allowed_sources(self):
        self.assertEqual(analytics.normalize_source(" Threads "), "threads")
        self.assertEqual(analytics.normalize_source("person@example.test"), "direct")
        self.assertEqual(analytics.normalize_source(None, "storefront"), "storefront")

    async def test_source_from_telegram_start(self):
        message = SimpleNamespace(text="/start offer_12_threads", answer=AsyncMock())
        with patch.object(client_bot, "published_offer", AsyncMock(return_value=SimpleNamespace(name="Test",description="Test product",benefits=[],conditions="",check={},loan=False,digest="0123456789ab"))):
            await client_bot.start(message)
        keyboard = message.answer.call_args.kwargs["reply_markup"]
        self.assertEqual(keyboard.inline_keyboard[0][0].callback_data, "intake:offer_12:threads:0123456789ab")

    async def test_aggregate_counts_and_owner_boundary(self):
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        try:
            with patch.object(analytics.db, "engine", engine), patch.object(analytics.db, "Session", async_sessionmaker(engine)), patch.object(analytics.settings, "owner_telegram_id", 101), patch.object(storefront, "rows", AsyncMock(return_value={1:{"published":True,"mode":"direct"}})), patch.object(analytics.db, "get_offer", AsyncMock(return_value=SimpleNamespace(active=True,referral_url="https://partner.test"))):
                await analytics.init_analytics()
                await client_bot.init_intake()
                def request(event, oid=0, source="threads", site="same-origin"):
                    return SimpleNamespace(content_length=90, headers={"Sec-Fetch-Site":site},
                        json=AsyncMock(return_value={"event":event,"offer_id":oid,"source":source}))
                self.assertEqual((await analytics.event(request("view"))).status, 204)
                self.assertEqual((await analytics.event(request("view"))).status, 204)
                self.assertEqual((await analytics.event(request("click",1))).status, 204)
                with self.assertRaises(web.HTTPNotFound):
                    await analytics.event(request("click",2))
                with self.assertRaises(web.HTTPForbidden):
                    await analytics.event(request("view",site="cross-site"))
                user = SimpleNamespace(id=456, username="test_user", full_name="Synthetic")
                await client_bot.record_request(SimpleNamespace(id="test",from_user=user),101,"rko","threads",None,"РКО")
                result = json.loads((await analytics.report({"uid":101})).text)
                threads = next(x for x in result["sources"] if x["source"]=="threads")
                self.assertEqual(threads, {"source":"threads","views":2,"clicks":1,"requests":1})
                foreign = json.loads((await analytics.report({"uid":102})).text)
                self.assertTrue(all(not (x["views"] or x["clicks"] or x["requests"]) for x in foreign["sources"]))
        finally:
            await engine.dispose()
