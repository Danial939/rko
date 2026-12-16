"""Test short copy without discarding financial conditions."""
import unittest
from app.storefront_sources import concise_card_copy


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
