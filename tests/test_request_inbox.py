"""Request inbox migration, isolation and idempotent conversion on synthetic SQLite."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app import client_bot, database as db
from app.models import Base


class InboxTests(unittest.IsolatedAsyncioTestCase):
    async def test_inbox_and_conversion(self):
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            with patch.object(db, "engine", engine), patch.object(db, "Session", async_sessionmaker(engine, expire_on_commit=False)):
                await client_bot.init_intake()
                await client_bot.init_intake()
                offer = await db.add_offer(101, platform="Test", lead_type="РКО", name="Test offer", client_payout=5, partner_reward=10)
                other = await db.add_offer(102, platform="Test", lead_type="РКО", name="Foreign offer")
                user = SimpleNamespace(id=501, username="synthetic_user", full_name="Synthetic")
                for rid, key, oid in (("a","offer_a",offer.id),("b","offer_b",offer.id),("c","rko",None)):
                    self.assertTrue(await client_bot.record_request(SimpleNamespace(id=rid,from_user=user),101,key,"threads",oid,"Test"))
                self.assertEqual(len(await client_bot.list_requests(101)),3)
                self.assertEqual(await client_bot.list_requests(102),[])
                self.assertFalse(await client_bot.update_request(102,"a","closed"))
                self.assertTrue(await client_bot.update_request(101,"a","contacted"))
                with self.assertRaises(ValueError):
                    await client_bot.convert_request(102,"a",offer.id)
                with self.assertRaises(ValueError):
                    await client_bot.convert_request(101,"a",other.id)
                self.assertTrue(await client_bot.update_request(101,"c","closed"))
                with self.assertRaises(ValueError):
                    await client_bot.convert_request(101,"c",offer.id)
                lead, created = await client_bot.convert_request(101,"a",offer.id)
                self.assertTrue(created)
                self.assertEqual(lead.tg_username,"synthetic_user")
                self.assertEqual(lead.source,"threads")
                self.assertEqual(lead.payout,5)
                for rid in ("a","b"):
                    linked, created = await client_bot.convert_request(101,rid,offer.id)
                    self.assertFalse(created)
                    self.assertEqual(linked.id,lead.id)
                self.assertFalse(await client_bot.update_request(101,"a","new"))
                self.assertTrue(await client_bot.update_request(101,"c","new"))
                linked, created = await client_bot.convert_request(101,"c",offer.id)
                self.assertFalse(created)
                self.assertEqual(linked.id,lead.id)
                self.assertEqual(len(await db.list_leads(101)),1)
                self.assertEqual({x["status"] for x in await client_bot.list_requests(101)},{"converted"})
        finally:
            await engine.dispose()
