"""Synthetic tests: no live RKO links, credentials, applications or payments."""
import json
import unittest
from uuid import uuid4
from unittest.mock import AsyncMock, patch
from aiohttp import web
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from app import database as db, storefront, storefront_tracking as tracking
from app.models import Base

class Req(dict):
    content_length=300
    headers={}
    def __init__(self,body,oid=1):
        super().__init__(uid=101)
        self.match_info={"id":str(oid)}
        self.json=AsyncMock(return_value=body)

class TrackingTests(unittest.IsolatedAsyncioTestCase):
    async def test_editor_receives_actionable_error(self):
        result=await tracking.configure_route(Req({"landing_uuid":"not-a-uuid"}))
        self.assertEqual(result.status,400)
        self.assertIn("UUID лендинга",json.loads(result.text)["error"])

    async def test_click_and_postback(self):
        engine=create_async_engine("sqlite+aiosqlite:///:memory:")
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            with patch.object(db,"engine",engine),patch.object(db,"Session",async_sessionmaker(engine,expire_on_commit=False)),patch.object(tracking.settings,"owner_telegram_id",101),patch.object(tracking.settings,"webapp_url","https://storefront.example.test"):
                await storefront.init_storefront()
                await tracking.init_tracking()
                await tracking.init_tracking()
                offer=await db.add_offer(101,platform="RKO Group",lead_type="МФО",name="Synthetic",partner_reward=98765,client_payout=123)
                foreign=await db.add_offer(102,platform="RKO Group",lead_type="МФО",name="Foreign")
                offer_uuid,landing,postback_uuid=map(str,(uuid4(),uuid4(),uuid4()))
                url="https://partner.example.test/apply?a=1"
                async with engine.begin() as conn:
                    await conn.execute(text("""INSERT INTO storefront_offers
                        (owner_id,offer_id,description,mode,published,client_url,rko_uuid)
                        VALUES (101,:oid,'Synthetic','direct',TRUE,:url,:uuid)"""),dict(oid=offer.id,url=url,uuid=offer_uuid))
                cid=str(uuid4())
                self.assertEqual(await tracking.register_click(101,foreign.id,cid,"threads"),"")
                self.assertEqual(await tracking.register_click(101,offer.id,cid,"threads"),url)
                self.assertEqual(await tracking.register_click(101,offer.id,cid,"threads"),url)
                leads=await db.list_leads(101)
                self.assertEqual(len(leads),1)
                lead=leads[0]
                self.assertEqual((lead.status,lead.partner_reward,lead.payout,lead.source),("Переход",0,0,"threads"))
                with self.assertRaises(web.HTTPBadRequest):
                    await tracking.click(Req({"offer_id":offer.id,"click_id":cid,"acknowledged":False}))
                with patch("app.rko_group.request",AsyncMock(return_value={"short":url,"markers":[]})) as upstream:
                    with self.assertRaises(web.HTTPBadRequest):
                        await tracking.configure(Req({"landing_uuid":landing},offer.id))
                    self.assertEqual(upstream.await_count,1)
                with patch("app.rko_group.request",AsyncMock(side_effect=[{"short":url,"markers":[{"key":"click_id"}]},{"uuid":postback_uuid}])) as upstream:
                    result=await tracking.configure(Req({"landing_uuid":landing},offer.id))
                    self.assertTrue(json.loads(result.text)["enabled"])
                    saved={"mode":"direct","rko_uuid":offer_uuid}
                    state=await tracking.configuration_state(101,offer.id,saved,url)
                    self.assertEqual(state,{"status":"connected","landing_uuid":landing})
                    self.assertEqual((await tracking.configuration_state(101,offer.id,saved,url+"x"))["status"],"changed")
                    self.assertEqual((await tracking.configuration_state(102,offer.id,saved,url))["status"],"not_connected")
                    mapping=upstream.await_args_list[1].kwargs["json"]["field_mapping"]
                    secret=mapping["secret"]
                    self.assertEqual(mapping["click_id"],"{click_id}")
                    self.assertNotIn(secret,result.text)
                    self.assertTrue(json.loads((await tracking.configure(Req({"landing_uuid":landing},offer.id))).text)["already"])
                    self.assertEqual(upstream.await_count,2)
                cid2=str(uuid4())
                self.assertEqual(await tracking.register_click(101,offer.id,cid2,"tiktok"),url+"&click_id="+cid2)
                self.assertEqual(len(await db.list_leads(101)),2)
                body={"secret":secret,"click_id":cid2,"order_id":"order-1","status":"accepted"}
                with self.assertRaises(web.HTTPForbidden):
                    await tracking.postback(Req(dict(body,secret="x"*43)))
                self.assertEqual((await tracking.postback(Req(body))).status,204)
                self.assertEqual((await tracking.postback(Req(body))).status,204)
                self.assertEqual((await tracking.postback(Req(dict(body,status="approved")))).status,204)
                updated=next(x for x in await db.list_leads(101) if x.source=="tiktok")
                self.assertEqual(updated.status,"В работе")
                self.assertIn("approved",updated.notes)
                self.assertNotIn("accepted",updated.notes)
                self.assertEqual(updated.partner_reward,0)
                self.assertNotIn(secret,updated.notes)
                with self.assertRaises(web.HTTPConflict):
                    await tracking.postback(Req(dict(body,click_id=cid)))
                self.assertEqual(await db.list_leads(102),[])
        finally:
            await engine.dispose()
