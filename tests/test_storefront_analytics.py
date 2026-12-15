import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiohttp import web
from sqlalchemy import text
from app.models import Base
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from app import storefront, storefront_analytics as analytics, client_bot


class AnalyticsTests(unittest.IsolatedAsyncioTestCase):
    def test_allowed_sources(self):
        self.assertEqual(analytics.normalize_source(" Threads "), "threads")
        self.assertEqual(analytics.normalize_source("person@example.test"), "direct")
        self.assertEqual(analytics.normalize_source(None, "storefront"), "storefront")

    async def test_source_from_telegram_start(self):
        message = SimpleNamespace(text="/start offer_12_threads", answer=AsyncMock())
        with patch.object(client_bot, "published_offer", AsyncMock(return_value=SimpleNamespace(name="Test"))):
            await client_bot.start(message)
        keyboard = message.answer.call_args.kwargs["reply_markup"]
        self.assertEqual(keyboard.inline_keyboard[0][0].callback_data, "intake:offer_12:threads")

    async def test_aggregate_counts_and_owner_boundary(self):
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        try:
            with patch.object(analytics.db, "engine", engine), patch.object(analytics.db, "Session", async_sessionmaker(engine)), patch.object(analytics.settings, "owner_telegram_id", 101), patch.object(storefront, "rows", AsyncMock(return_value={1:{"published":True,"mode":"direct"}})), patch.object(analytics.db, "get_offer", AsyncMock(return_value=SimpleNamespace(active=True,referral_url="https://partner.test"))):
                async with engine.begin() as conn:
                    await conn.run_sync(Base.metadata.create_all)
                await storefront.init_storefront()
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
                self.assertEqual(threads, {"source":"threads","views":2,"clicks":1,"requests":1,"converted":0})
                self.assertEqual(result["totals"], {"views":2,"clicks":1,"requests":1,"converted":0})
                self.assertEqual({x["offer_id"] for x in result["products"]}, {0,1})
                async with engine.begin() as conn:
                    await conn.execute(text("UPDATE client_requests SET status='converted',lead_id=42 WHERE request_id='test'"))
                    await conn.execute(text("INSERT INTO storefront_daily VALUES (101,date('now','-15 days'),'threads',0,'view',4)"))
                class Report(dict):
                    query = {"days":"7"}
                week = json.loads((await analytics.report(Report(uid=101))).text)
                self.assertEqual(week["days"],7)
                self.assertEqual(week["totals"], {"views":2,"clicks":1,"requests":1,"converted":1})
                month = json.loads((await analytics.report({"uid":101})).text)
                self.assertEqual(month["totals"]["views"],6)
                foreign = json.loads((await analytics.report({"uid":102})).text)
                self.assertTrue(all(not (x["views"] or x["clicks"] or x["requests"]) for x in foreign["sources"]))
        finally:
            await engine.dispose()
