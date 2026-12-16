"""Official-page extraction tests; CI never calls an external service."""
import unittest
from unittest.mock import AsyncMock, patch
import httpx
from app import storefront_sources as sources


class OfficialProductResearchTests(unittest.IsolatedAsyncioTestCase):
    def test_exact_brand_and_safe_page(self):
        self.assertEqual(sources.official_product_page("Умные Наличные", "МФО", "")[0], "https://smartcash.ru/")
        self.assertEqual(sources.official_product_page("Умные Наличные под залог авто", "МФО", ""), ("",""))
        self.assertEqual(sources.official_product_page("ЛайкЗайм", "МФО", ""), ("",""))
        self.assertFalse(sources.official_url_equal("https://smartcash.ru.evil.test/", "https://smartcash.ru/"))
        self.assertFalse(sources.official_url_equal("https://smartcash.ru/lk", "https://smartcash.ru/"))

    def test_extract_from_page_not_invented_rates(self):
        page = "# Умные Наличные\nПодать заявку на заём онлайн.\nПеречисление денег на банковскую карту.\nПервый заём бесплатно 0%.\nОдобрение гарантировано."
        benefits,evidence=sources.extract_official_features(page,"Умные Наличные","МФО")
        self.assertEqual(benefits,["Подача заявки онлайн","Получение на карту при одобрении и соблюдении условий"])
        self.assertEqual(len(evidence),2)
        self.assertNotIn("0%",str(benefits))
        self.assertEqual(sources.extract_official_features(page,"Другой банк","МФО"),([],[]))

    async def test_reads_reviewed_url_not_referral(self):
        client=AsyncMock()
        client.__aenter__.return_value=client
        url="https://smartcash.ru/"
        client.post.return_value=httpx.Response(200,json={"success":True,"data":{"metadata":{"url":url,"statusCode":200},"markdown":"Умные Наличные\nПодать заявку на заём онлайн."}},request=httpx.Request("POST","https://api.firecrawl.dev/v2/scrape"))
        with patch.dict("os.environ",{"FIRECRAWL_API_KEY":"synthetic"}),patch.object(sources.httpx,"AsyncClient",return_value=client):
            result=await sources.research_official_product("Умные Наличные","МФО","")
            self.assertEqual(result["web_status"],"official_extracted")
            self.assertEqual(result["source_url"],url)
            self.assertEqual(result["official_benefits"],["Подача заявки онлайн"])
            self.assertEqual(client.post.call_args.kwargs["json"]["url"],url)
            client.post.return_value=httpx.Response(200,json={"success":True,"data":{"metadata":{"url":"https://unrelated.test/"},"markdown":"Умные Наличные\nПодать заявку на заём онлайн."}},request=httpx.Request("POST","https://api.firecrawl.dev/v2/scrape"))
            self.assertEqual((await sources.research_official_product("Умные Наличные","МФО",""))["web_status"],"official_no_facts")
