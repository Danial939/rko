"""Test short copy without discarding financial conditions."""
import unittest
from app.storefront_sources import concise_card_copy, find_reference, official_product_page


class ConciseCopyTests(unittest.TestCase):
    def test_loan_does_not_invent_speed(self):
        result=concise_card_copy({"description":"Потребительский заём.","conditions":"ПСК и срок определяются договором.","benefits":["Подача заявки онлайн","Перевод на банковскую карту","Мгновенная выдача без отказа"]},"МФО")
        self.assertEqual(result["benefits"],["Заявка онлайн","На карту после одобрения"])
        self.assertIn("ПСК",result["conditions"])
        self.assertNotIn("Мгновенная",str(result))

    def test_card_keeps_qualification(self):
        result=concise_card_copy({"description":"Дебетовая карта","conditions":"Проверьте тариф.","rko_evidence":{"short_description":"Бесплатное обслуживание при покупках от 5000 рублей."},"benefits":["Выбор категорий кешбэка каждый месяц","Доставка карты"]},"Дебетовая карта")
        self.assertIn("Бесплатное обслуживание при выполнении условий",result["benefits"])
        self.assertIn("5000 рублей",result["conditions"])
        self.assertIn("Проверьте тариф",result["conditions"])
        self.assertIsNone(concise_card_copy({"benefits":["Гарантированное одобрение","Мгновенная выдача"]},"МФО"))

    def test_boostra_profile_and_short_copy(self):
        ref=find_reference("Boostra","МФО","Boostra")
        self.assertIsNotNone(ref)
        self.assertEqual(ref["source_url"],"https://boostra.ru/")
        self.assertEqual(official_product_page("Boostra","МФО","Boostra",ref)[0],"https://boostra.ru/")
        result=concise_card_copy(ref,"МФО")
        self.assertEqual(result["benefits"],["Заявка онлайн","На карту после одобрения"])
        self.assertIn("не является кредитором",result["conditions"])
        self.assertIn("ПСК",result["conditions"])
        self.assertIn("МФО-партнёр",result["description"])
        self.assertIsNone(find_reference("Boostra под залог авто","МФО","Boostra"))

    def test_moneyman_has_four_concrete_verified_benefits(self):
        ref=find_reference("MoneyMan","МФО","MoneyMan")
        self.assertEqual(ref["source_url"],"https://moneyman.ru/")
        result=concise_card_copy(ref,"МФО")
        self.assertEqual(result["benefits"],["Заявка онлайн","Заявки 24/7","На карту после одобрения","Через СБП после одобрения"])
        self.assertIn("ПСК",result["conditions"])
        self.assertIsNone(find_reference("MoneyMan под залог авто","МФО","MoneyMan"))

    def test_limited_copy_when_rko_has_only_description(self):
        result=concise_card_copy({"rko_evidence":{"short_description":"Онлайн-сервис микрозаймов Example"},"conditions":"Проверьте договор."},"МФО")
        self.assertTrue(result["limited"])
        self.assertEqual(result["benefits"],[])
        self.assertEqual(result["conditions"],"Проверьте договор.")
        self.assertIsNone(concise_card_copy({"rko_evidence":{"short_description":"Вознаграждение партнёру за заявку"}}, "МФО"))
