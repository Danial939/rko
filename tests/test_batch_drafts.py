import json
import unittest
from unittest.mock import patch

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from app import database as db, storefront
from app.models import Base


class BatchDraftTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_missing_active_owner_cards_are_created(self):
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        try:
            with patch.object(db, "engine", engine), patch.object(db, "Session", async_sessionmaker(engine)):
                async with engine.begin() as conn:
                    await conn.run_sync(Base.metadata.create_all)
                await storefront.init_storefront()
                from app.models import OfferTemplate
                async with db.Session() as session:
                    session.add_all([
                        OfferTemplate(id=1,owner_id=101,name="Test card",lead_type="Дебетовая карта",platform="Test",active=True,logo_slug="alfabank"),
                        OfferTemplate(id=2,owner_id=101,name="Test rko",lead_type="РКО",platform="Test",active=True),
                        OfferTemplate(id=3,owner_id=101,name="Inactive",lead_type="РКО",platform="Test",active=False),
                        OfferTemplate(id=4,owner_id=102,name="Foreign",lead_type="РКО",platform="Test",active=True),
                    ])
                    await session.commit()
                from sqlalchemy import text
                async with engine.begin() as conn:
                    await conn.execute(text("INSERT INTO storefront_offers (owner_id,offer_id,description,mode,published,public_title) VALUES (101,2,'Existing approved text','assisted',TRUE,'Existing')"))
                result = await storefront.prepare_missing_cards(101)
                self.assertEqual(result["created"],1)
                cards = await storefront.rows(101)
                self.assertEqual(set(cards),{1,2})
                self.assertFalse(cards[1]["published"])
                self.assertEqual(cards[1]["mode"],"direct")
                self.assertEqual(cards[1]["benefits_json"],"[]")
                self.assertEqual(cards[1]["conditions"],"")
                self.assertFalse(cards[1]["show_logo"])
                self.assertEqual(cards[2]["description"],"Existing approved text")
                self.assertTrue(cards[2]["published"])
                self.assertEqual((await storefront.prepare_missing_cards(101))["created"],0)
                self.assertEqual(await storefront.rows(102),{})
                listing = json.loads((await storefront.admin_list({"uid":101})).text)
                self.assertEqual(len(listing),2)
                self.assertTrue(all(x["has_card"] for x in listing))
        finally:
            await engine.dispose()
