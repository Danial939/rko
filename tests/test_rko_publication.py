"""RKO catalog review uses synthetic catalog snapshots and owner mappings."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app import rko_group, storefront


class RkoPublicationTests(unittest.IsolatedAsyncioTestCase):
    async def test_scan_reuses_pagination(self):
        pages = [
            {"items":[{"uuid":"a","title":"Alpha","state":"open"}], "pagination":{"page":1,"pages":2}},
            {"items":[{"uuid":"a","title":"Alpha","state":"open"},{"uuid":"b","title":"Beta","state":"closed"}],
             "pagination":{"page":2,"pages":2}},
        ]
        with patch.object(rko_group, "offer_list", AsyncMock(side_effect=pages)):
            items, meta = await rko_group.search_catalog("beta")
        self.assertEqual([x["uuid"] for x in items],["b"])
        self.assertEqual(meta,{"scanned":2,"complete":True})

    async def test_review_distinguishes_inactive_and_incomplete(self):
        offers = [SimpleNamespace(id=i,platform="RKO Group") for i in range(1,6)]
        mappings = {1:["a"],2:["b"],3:["missing"],4:["a","b"]}
        catalog = [{"uuid":"a","state":"open"},{"uuid":"b","state":"closed"}]
        with patch.object(storefront.db, "list_offers", AsyncMock(return_value=offers)) as owner_offers, patch.object(storefront, "mapped_rko_uuids", AsyncMock(return_value=mappings)), patch.object(rko_group, "scan_catalog", AsyncMock(return_value=(catalog,{"scanned":2,"complete":False}))):
            data = json.loads((await storefront.review_rko({"uid":101})).text)
        owner_offers.assert_awaited_once_with(101)
        self.assertEqual({x["id"]:x["status"] for x in data["items"]},{1:"open",2:"inactive",3:"unknown",4:"ambiguous",5:"unmapped"})

    async def test_publish_refuses_closed_or_unverified_mapped_offer(self):
        class Request(dict):
            match_info={"id":"1"}
            json=AsyncMock(return_value={"mode":"direct","public_title":"Public title","description":"Public text","source_url":"https://example.test/tariff","published":True})
        req=Request(uid=101)
        offer=SimpleNamespace(active=True,platform="RKO Group",referral_url="https://example.test/offer")
        with patch.object(storefront.db,"get_offer",AsyncMock(return_value=offer)), patch.object(storefront,"rows",AsyncMock(return_value={})), patch.object(storefront,"mapped_rko_uuids",AsyncMock(return_value={1:["a"]})), patch.object(rko_group,"offer_detail",AsyncMock(return_value={"uuid":"a","state":"closed"})) as detail:
            response=await storefront.admin_save(req)
            self.assertEqual(response.status,409)
            detail.assert_awaited_once_with("a")
            detail.side_effect=rko_group.CatalogError("offline")
            self.assertEqual((await storefront.admin_save(req)).status,503)
