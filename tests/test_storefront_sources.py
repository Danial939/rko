"""Reference matching and automatic enrichment are deliberately conservative."""
import unittest
from unittest.mock import AsyncMock, patch
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from app import database as db, storefront, rko_group
from app.models import Base
from app.storefront_sources import find_reference, match_catalog


class SourceTests(unittest.IsolatedAsyncioTestCase):
    def test_strict_product_identity(self):
        ref = find_reference("Т-Банк Black", "Дебетовая карта", "Т-Банк")
        self.assertIn("кешбэка", ref["description"])
        self.assertTrue(ref["source_url"].startswith("https://www.tbank.ru/"))
        self.assertIsNone(find_reference("Т-Банк Black Premium", "Дебетовая карта", "Т-Банк"))
        self.assertIsNone(find_reference("Дебетовая карта", "Дебетовая карта", "Т-Банк"))
        self.assertIsNone(find_reference("Black", "Дебетовая карта", "Другой банк"))

    async def test_only_untouched_owner_drafts_are_enriched(self):
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            with patch.object(db,"engine",engine),patch.object(db,"Session",async_sessionmaker(engine,expire_on_commit=False)):
                title="Т-Банк Black дебетовая карта"
                offer=await db.add_offer(101,platform="RKO Group",name=title,lead_type="Дебетовая карта",target_action="PRIVATE TARGET",partner_reward=98765)
                edited=await db.add_offer(101,platform="RKO Group",name="Альфа-Карта дебетовая",lead_type="Дебетовая карта")
                foreign=await db.add_offer(102,platform="RKO Group",name=title,lead_type="Дебетовая карта")
                await storefront.init_storefront()
                await storefront.prepare_missing_cards(101)
                await storefront.prepare_missing_cards(102)
                async with engine.begin() as conn:
                    await conn.execute(text("UPDATE storefront_offers SET description='MANUAL EDIT' WHERE owner_id=101 AND offer_id=:oid"),{"oid":edited.id})
                catalog=[{"uuid":"a","state":"open","title":title,"advertiser":{"title":"Т-Банк"},"user_rate":{"private":98765}},
                         {"uuid":"b","state":"open","title":"Альфа-Карта дебетовая","advertiser":{"title":"Альфа-Банк"}}]
                with patch.object(rko_group,"scan_catalog",AsyncMock(return_value=(catalog,{"scanned":2,"complete":True}))):
                    result=await storefront.enrich_owner_drafts(101)
                    self.assertEqual(result["updated"],1)
                    self.assertEqual((await storefront.enrich_owner_drafts(101))["updated"],0)
                rows=await storefront.rows(101)
                self.assertFalse(rows[offer.id]["published"])
                self.assertTrue(rows[offer.id]["source_url"])
                self.assertNotIn("PRIVATE TARGET",str(rows[offer.id]))
                self.assertNotIn("98765",str(rows[offer.id]))
                self.assertEqual(rows[edited.id]["description"],"MANUAL EDIT")
                self.assertEqual((await storefront.rows(102))[foreign.id]["source_url"],"")
        finally:
            await engine.dispose()
