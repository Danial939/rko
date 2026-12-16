"""Synthetic tests for direct RKO link research; never request real partner data."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from app import storefront, rko_group, storefront_sources as sources

UUID="42257f58-a38d-4219-9bd6-efc8bee5e80a"
URL="https://rko-group.ru/lk/offer/"+UUID


class LinkResearchTests(unittest.IsolatedAsyncioTestCase):
    def test_strict_url_parser(self):
        self.assertEqual(sources.rko_offer_uuid(URL+"?x=1"),UUID)
        self.assertEqual(sources.rko_offer_uuid(UUID),UUID)
        for value in ("https://rko-group.ru.evil.test/lk/offer/"+UUID,"http://rko-group.ru/lk/offer/"+UUID,"https://rko-group.ru@evil.test/lk/offer/"+UUID,"https://rko-group.ru:999/lk/offer/"+UUID,"https://rko-group.ru/lk/offer/other"):
            self.assertEqual(sources.rko_offer_uuid(value),"")
        for value in (URL,"https://rko-group.ru/l%6b/offer/"+UUID,"https://127.0.0.1/","https://a.local/path","http://example.test","https://user:pass@example.test","https://example.test:999/"):
            self.assertEqual(storefront.client_link(value),"")
        self.assertEqual(storefront.client_link("https://example.test/apply?a=1"),"https://example.test/apply?a=1")

    def test_private_evidence_and_explicit_benefits(self):
        evidence=sources.rko_evidence({"title":"Test","short_description":"<p>Карта для ежедневных покупок.</p><script>SECRET</script>","description":"<h3>Преимущества</h3><ul><li>Подача заявки онлайн</li><li>Вознаграждение партнёру</li><li>Кешбэк 50%</li></ul><h3>Условия</h3><p>Другая строка</p>","user_rate":{"reward":98765}})
        self.assertEqual(sources.rko_candidate(evidence),"Карта для ежедневных покупок.")
        self.assertEqual(sources.rko_benefit_candidates(evidence),["Подача заявки онлайн"])
        self.assertNotIn("SECRET",str(evidence))
        self.assertNotIn("98765",str(evidence))

    async def test_source_link_fetches_exact_uuid_and_never_saves(self):
        class Req(dict):
            method="POST"
            match_info={"id":"1"}
            json=AsyncMock(return_value={"rko_url":URL})
        req=Req(uid=101)
        offer=SimpleNamespace(id=1,active=True,name="Example",lead_type="Карта",platform="RKO Group",logo_slug="",partner_url="")
        detail={"uuid":UUID,"title":"Test Card","state":"open","advertiser":{"title":"Test Bank"},"short_description":"Карта для ежедневных покупок.","description":"Преимущества\nПодача заявки онлайн","user_rate":{"reward":98765}}
        with patch.object(storefront.db,"get_offer",AsyncMock(return_value=offer)),patch.object(storefront,"rows",AsyncMock(return_value={})),patch.object(storefront,"mapped_rko_uuids",AsyncMock(return_value={})),patch.object(rko_group,"offer_detail",AsyncMock(return_value=detail)) as fetch,patch.object(sources,"find_web_sources",AsyncMock(return_value=([],"not_configured"))):
            result=json.loads((await storefront.suggest_card(req)).text)
        fetch.assert_awaited_once_with(UUID)
        self.assertEqual(result["rko_url"],URL)
        self.assertEqual(result["description"],"Карта для ежедневных покупок.")
        self.assertEqual(result["benefits"],["Подача заявки онлайн"])
        self.assertEqual(result["web_status"],"not_configured")
        self.assertNotIn("98765",str(result))

    async def test_boostra_recognized_even_when_live_scrape_unavailable(self):
        class Req(dict):
            method="POST"
            match_info={"id":"17"}
            json=AsyncMock(return_value={"rko_url":URL})
        req=Req(uid=101)
        offer=SimpleNamespace(id=17,active=True,name="Boostra",lead_type="МФО",platform="RKO Group",logo_slug="",partner_url="")
        detail={"uuid":UUID,"title":"Boostra","state":"open","advertiser":{"title":"Boostra"},"short_description":"онлайн-сервис микрозаймов Boostra","description":""}
        with patch.object(storefront.db,"get_offer",AsyncMock(return_value=offer)),patch.object(storefront,"rows",AsyncMock(return_value={})),patch.object(storefront,"mapped_rko_uuids",AsyncMock(return_value={})),patch.object(rko_group,"offer_detail",AsyncMock(return_value=detail)),patch.object(sources,"fetch_official_text",AsyncMock(return_value=("","unavailable"))) as fetch:
            result=json.loads((await storefront.suggest_card(req)).text)
        fetch.assert_awaited_once_with("https://boostra.ru/")
        self.assertEqual(result["source_url"],"https://boostra.ru/")
        self.assertEqual(result["public_title"],"Онлайн-заём Boostra")
        self.assertEqual(result["customer_copy"]["benefits"],["Заявка онлайн","На карту после одобрения"])
        self.assertIn("ПСК",result["customer_copy"]["conditions"])
