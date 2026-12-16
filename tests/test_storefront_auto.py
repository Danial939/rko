"""Regression tests for the one-link draft workflow using synthetic data."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4
from app import storefront_auto as auto, storefront_loan as loan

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

    def test_generic_catalog_does_not_override_account_specific_action(self):
        item={"target_actions":[{"title":"Повторный клиент"}],"user_rate":{"actions":[{"target_action":{"title":"Новый клиент"},"description":"Займ от 3000 рублей. Срок займа от 7 дней."}]}}
        result=loan.suggest(item)
        self.assertEqual(result["new_customer"],"required")
        self.assertEqual(result["min_amount"],3000)
        self.assertEqual(result["min_days"],7)
