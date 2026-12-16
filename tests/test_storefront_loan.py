import unittest
from app import storefront_loan as loan

class LoanEligibilityTests(unittest.TestCase):
    def test_extract_explicit_minima(self):
        item={"user_rate":{"actions":[{"rate":98765,"target_action":{"title":"Новый клиент. Займ от 3 000 рублей. Срок займа от 7 дней."}}]}}
        result=loan.suggest(item,"")
        self.assertEqual((result["new_customer"],result["min_amount"],result["min_days"]),("required",3000,7))
        self.assertFalse(result["reviewed"])
        self.assertNotIn("98765",str(result))

    def test_no_guesses_or_hold_period(self):
        result=loan.suggest(crm_action="Выданный займ. Вознаграждение от 3000 рублей. Холд 7 дней.")
        self.assertEqual(result,loan.EMPTY)
        self.assertEqual(loan.suggest(crm_action="Новый клиент; займ от 3000 руб; займ от 5000 руб")["min_amount"],0)

    def test_common_and_exact_issuance(self):
        result=loan.suggest(crm_action="Выдача займа новому клиенту на сумму от 3000 рублей сроком от 7 дней")
        self.assertEqual((result["new_customer"],result["min_amount"],result["min_days"]),("required",3000,7))
        exact=loan.suggest(crm_action="Займ на 7 дней")
        self.assertEqual(exact["min_days"],0)
        self.assertEqual(exact["offer_notes"],"Срок по предложению: 7 дн.")
        self.assertEqual(loan.suggest(crm_action="Новый клиент; повторный клиент")["new_customer"],"unknown")

    def test_bank_eligibility_is_not_guessed(self):
        self.assertEqual(loan.suggest(crm_action="Новый клиент. Нет действующего счета в банке.",loan=False)["account_rule"],"no_active_account")
        self.assertEqual(loan.suggest(crm_action="Новый клиент. Отсутствие действующей карты.",loan=False)["account_rule"],"no_active_card")
        self.assertEqual(loan.suggest(crm_action="Новый клиент.",loan=False)["account_rule"],"")
        self.assertEqual(loan.suggest(crm_action="Не имел карты последние 90 дней",loan=False)["account_rule"],"")
        self.assertIn("90 дней",loan.suggest(crm_action="Не имел карты последние 90 дней",loan=False)["offer_notes"])
        self.assertIn("первая покупка",loan.suggest(crm_action="Первая покупка по карте",loan=False)["offer_notes"])
        self.assertEqual(loan.suggest(crm_action="Вознаграждение от 3000 рублей",loan=False)["min_amount"],0)

    def test_public_review_boundary(self):
        value=loan.suggest(crm_action="Новый клиент. Займ от 3000 рублей.")
        import json
        self.assertEqual(loan.public({"loan_check_json":json.dumps(value)})["min_amount"],0)
        value["reviewed"]=True
        public=loan.public({"loan_check_json":json.dumps(value)})
        self.assertEqual(public["min_amount"],3000)
        self.assertNotIn("reviewed",public)
        with self.assertRaises(ValueError):
            loan.validate({"min_amount":True})
        with self.assertRaises(ValueError):
            loan.validate({"reward":100})
