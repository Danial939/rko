"""Regression tests for the one-link draft workflow using synthetic data."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4
from app import storefront_auto as auto, storefront_loan as loan, storefront_sources as sources, storefront, rko_group
import json

class AutomaticDraftTests(unittest.IsolatedAsyncioTestCase):
    async def test_mfo_from_one_source(self):
        offer=SimpleNamespace(name="MoneyMan",lead_type="МФО",referral_url="")
        landing=str(uuid4())
        item={"uuid":str(uuid4()),"landings":[{"uuid":landing}],"user_rate":{"actions":[{"target_action":{"title":"Выдача займа новому клиенту на сумму от 3000 рублей сроком от 7 дней"},"reward":98765}]}}
        draft={"description":"Онлайн-заём","benefits":["Подача заявки онлайн","Заявки принимаются круглосуточно","Получение на карту при одобрении"],"conditions":"Проверьте ПСК.","loan_suggestion":loan.suggest(item)}
        with patch("app.rko_group.request",AsyncMock(return_value={"short":"https://partner.example.test/apply","markers":[{"key":"click_id"}]})):
            result=await auto.prepare(draft,item,offer,{})
        self.assertEqual(result["auto_mode"],"direct")
        self.assertEqual(result["auto_landing_uuid"],landing)
        self.assertTrue(result["auto_tracking_available"])
        self.assertEqual(result["loan_suggestion"]["min_amount"],3000)
        self.assertEqual(result["loan_suggestion"]["min_days"],7)
        self.assertEqual(result["loan_suggestion"]["new_customer"],"required")
        self.assertGreaterEqual(len(result["customer_copy"]["benefits"]),3)
        self.assertNotIn("98765",str(result))

    async def test_unknown_links_and_terms_are_not_invented(self):
        offer=SimpleNamespace(name="Card",lead_type="Дебетовая карта",referral_url="")
        item={"uuid":str(uuid4()),"landings":[{"uuid":str(uuid4())},{"uuid":str(uuid4())}],"user_rate":{"actions":[{"target_action":{"title":"Первая покупка по карте","description":"Не имел карты последние 90 дней; Совершить покупки на сумму от 500 рублей в течение 30 дней"},"reward":99999}]}}
        draft={"description":"Дебетовая карта","benefits":[],"conditions":"","rko_evidence":{"description":"Доставка карты курьером\nУправление картой в мобильном приложении"},"loan_suggestion":loan.suggest(item,loan=False)}
        with patch("app.rko_group.request",AsyncMock()) as fetch:
            result=await auto.prepare(draft,item,offer,{})
        fetch.assert_not_awaited()
        self.assertEqual(result["auto_mode"],"assisted")
        self.assertEqual(result["auto_client_url"],"")
        self.assertIn("90 дней",result["loan_suggestion"]["offer_notes"])
        self.assertIn("500 рублей",result["loan_suggestion"]["offer_notes"])
        self.assertNotIn("99999",str(result))
        self.assertTrue(result["auto_missing"])
        self.assertTrue(result["customer_copy"]["benefits"])

    def test_psb_generic_and_exact_product_differ(self):
        generic=sources.category_reference("Псб","Карта","")
        self.assertEqual(generic["provider"],"ПСБ")
        self.assertTrue(generic["source_url"].startswith("https://www.psbank.ru/"))
        self.assertGreaterEqual(len(generic["benefits"]),3)
        self.assertNotIn("кешбэк",str(generic["benefits"]).casefold())
        exact=sources.find_reference("ПСБ Твой кешбэк","Дебетовая карта","ПСБ")
        self.assertGreaterEqual(len(sources.concise_card_copy(exact,"Дебетовая карта")["benefits"]),3)
        self.assertIsNone(sources.category_reference("ПСБ премиальная карта","Карта","ПСБ"))
        self.assertIsNone(sources.category_reference("ПСБ кредитная карта","Карта","ПСБ"))

    def test_verified_bank_source_discovery(self):
        links=[{"title":"Карта Мультикарта ВТБ","url":"https://evil.test/personal/karty/multicard"},
               {"title":"Карта Мультикарта ВТБ","url":"https://www.vtb.ru/personal/karty/debetovye/multicard/"}]
        url,name,words=sources.named_bank_source("ВТБ Мультикарта","Дебетовая карта","ВТБ",links)
        self.assertEqual(name,"ВТБ")
        self.assertEqual(words,["мультикарта"])
        self.assertTrue(url.startswith("https://www.vtb.ru/"))
        self.assertEqual(sources.named_bank_source("ВТБ Мультикарта","Дебетовая карта","ВТБ",links[:1]),("","",[]))

    async def test_old_psb_card_is_filled_even_without_rko_uuid(self):
        offer=SimpleNamespace(id=12,active=True,name="Псб",lead_type="Карта",platform="RKO Group",logo_slug="",partner_url="",referral_url="https://rko-group.ru/s/synthetic",target_action="Новый клиент")
        class Req(dict):
            method="POST"
            match_info={"id":"12"}
            json=AsyncMock(return_value={"rko_url":"","automatic":True})
        with patch.object(storefront.db,"get_offer",AsyncMock(return_value=offer)),patch.object(storefront,"rows",AsyncMock(return_value={})),patch.object(storefront,"mapped_rko_uuids",AsyncMock(return_value={})),patch.object(rko_group,"scan_catalog",AsyncMock(side_effect=rko_group.CatalogError("test"))):
            result=json.loads((await storefront.suggest_card(Req(uid=101))).text)
        self.assertEqual(result["provider"],"ПСБ")
        self.assertTrue(result["customer_copy"]["description"])
        self.assertGreaterEqual(len(result["customer_copy"]["benefits"]),3)
        self.assertEqual(result["auto_client_url"],offer.referral_url)
        self.assertTrue(result["source_url"])
        self.assertEqual(result["loan_suggestion"]["new_customer"],"required")
        self.assertTrue(any("не сопоставлен" in x for x in result["auto_missing"]))

    async def test_referral_matching_requires_exact_link(self):
        oid,landing=str(uuid4()),str(uuid4())
        offer=SimpleNamespace(name="Псб",lead_type="Карта",referral_url="https://rko-group.ru/s/synthetic")
        item={"uuid":oid,"title":"ПСБ Дебетовая карта Твой кешбэк","state":"open","landings":[{"uuid":landing}],"category":{"title":"Карта"}}
        with patch.object(rko_group,"offer_detail",AsyncMock(return_value=item)),patch.object(rko_group,"request",AsyncMock(return_value={"short":offer.referral_url,"markers":[]})):
            self.assertEqual(await auto.match_by_referral(offer,{},[item],True),item)
        with patch.object(rko_group,"offer_detail",AsyncMock(return_value=item)),patch.object(rko_group,"request",AsyncMock(return_value={"short":"https://rko-group.ru/s/other","markers":[]})):
            self.assertIsNone(await auto.match_by_referral(offer,{},[item],True))

    def test_generic_catalog_does_not_override_account_specific_action(self):
        item={"target_actions":[{"title":"Повторный клиент"}],"user_rate":{"actions":[{"target_action":{"title":"Новый клиент"},"description":"Займ от 3000 рублей. Срок займа от 7 дней."}]}}
        result=loan.suggest(item)
        self.assertEqual(result["new_customer"],"required")
        self.assertEqual(result["min_amount"],3000)
        self.assertEqual(result["min_days"],7)
