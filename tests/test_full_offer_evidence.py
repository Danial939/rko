"""Regression coverage for late product blocks and exact-source-first generation.

All inputs are synthetic reproductions of public product copy. No account data.
"""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from app import storefront, storefront_sources as sources, storefront_ai as ai, storefront_loan as loan, rko_group

RKO_TEXT = (
    "<h3>Условия оплаты</h3>"
    + "<p>Внутренние требования партнёрской программы. Сверка заявок и выплаты.</p>" * 140
    + "<h3>Информация о продукте</h3>"
    + "<ul>"
    + "<li>Бесплатная онлайн-бухгалтерия для ИП на УСН «Доходы»</li>"
    + "<li>Бесплатные переводы юрлицам в любой банк и снятие наличных</li>"
    + "<li>Бесплатное открытие счёта и обслуживание от 0 рублей в месяц</li>"
    + "<li>Бесплатный пробный период до конца месяца на платных тарифах</li>"
    + "<li>Интернет-эквайринг: бесплатное подключение без абонентской платы</li>"
    + "<li>Не взимается плата за обслуживание, если не было движений по счёту</li>"
    + "<li>Скидки до 30% с отдельной розничной картой (оформите Ozon Карту)</li>"
    + "<li>До 12,9% годовых с накопительным счётом для бизнеса</li>"
    + "</ul><h3>Исключения из оплаты</h3>"
    + "<p>Вознаграждение партнёру 98765 рублей.</p>"
    + "<p>Мотивированный трафик запрещён.</p>"
    + "<p>Бесплатное обслуживание: секретный внутренний тариф 12345.</p>"
)

class FullOfferTests(unittest.IsolatedAsyncioTestCase):
    def test_extracts_late_product_block_without_private_sections(self):
        evidence=sources.rko_evidence({"description":RKO_TEXT,"title":"Ozon РКО"})
        self.assertGreater(len(evidence["description"]),4000)
        facts=ai.rko_product_facts(evidence)
        self.assertTrue(any("бухгалтер" in x for x in facts))
        self.assertTrue(any("0 рублей" in x for x in facts))
        self.assertTrue(any("переводы" in x for x in facts))
        self.assertTrue(any("эквайринг" in x for x in facts))
        self.assertNotIn("98765",str(facts))
        self.assertNotIn("12345",str(facts))
        self.assertNotIn("трафик",str(facts))

    def test_keeps_every_consecutive_benefit_qualifier(self):
        evidence={"description":"Преимущества:\nКешбэк до 10% за покупки.\nПри оплате картой.\nТолько в выбранных категориях."}
        facts=ai.rko_product_facts(evidence)
        candidates=ai.make_candidates([], facts)
        self.assertEqual(len(candidates), 1)
        self.assertIn("При оплате картой", candidates[0]["fact"])
        self.assertIn("Только в выбранных категориях", candidates[0]["label"])

    async def test_offline_fallback_preserves_product_context_without_returning_it(self):
        base={"description":"Узнайте условия обслуживания.","benefits":[],"conditions":"","_product_context":"РКО Ozon Банк"}
        with patch.object(ai.ai_gateway,"configured",return_value=False):
            copy,status=await ai.enhance(base,[],["Бесплатная бухгалтерия для ИП"])
        self.assertEqual(status,"not_configured")
        self.assertIn("Расчётный счёт",copy["description"])
        self.assertNotIn("_product_context",copy)

    async def test_empty_model_response_cannot_erase_exact_rko_benefits(self):
        evidence=sources.rko_evidence({"description":RKO_TEXT})
        facts=ai.rko_product_facts(evidence)
        base={"description":"РКО для ИП и ООО (короткая форма заявки)","benefits":[],"conditions":"","_product_context":"РКО Ozon Банк"}
        async def fake(system,data):
            sent=json.dumps(data,ensure_ascii=False)
            self.assertNotIn("98765",sent)
            self.assertNotIn("12,9",sent)
            self.assertNotIn("УСН",sent)
            self.assertNotIn("30%",sent)
            return {"description_id":None,"benefit_ids":[]},"ok"
        ai._cache.clear()
        with patch.object(ai.ai_gateway,"configured",return_value=True),patch.object(ai.ai_gateway,"request_json",AsyncMock(side_effect=fake)) as request:
            copy,status=await ai.enhance(base,["Кешбэк 99% за покупки"],facts)
        request.assert_awaited_once()
        self.assertEqual(status,"used")
        self.assertEqual(len(copy["benefits"]),4)
        self.assertTrue(all(f["source"]=="rko" for f in copy["evidence"]))
        self.assertTrue(any("бухгалтер" in x for x in copy["benefits"]))
        self.assertTrue(any("0 рублей" in x for x in copy["benefits"]))
        self.assertNotIn("99%",str(copy))
        self.assertNotIn("короткая форма",copy["description"])
        self.assertIn("Расчётный счёт",copy["description"])
        ai._cache.clear()

    async def test_missing_gateway_still_extracts_concrete_terms_across_categories(self):
        cases=[
            ("Дебетовая карта", "Преимущества:\nКешбэк до 10% за покупки в выбранных категориях\nБесплатная доставка карты\nОбслуживание от 0 рублей в месяц", "10%"),
            ("Кредитная карта", "Преимущества:\nЛьготный период до 100 дней при покупках\nБесплатный выпуск карты", "100 дней"),
            ("Регистрация бизнеса", "Информация о продукте:\nРегистрация ИП без госпошлины\nБесплатная электронная подпись для регистрации", "госпошлины"),
            ("МФО", "Преимущества:\nДосрочное погашение без комиссии\nЗаявка онлайн\nРабота 24/7\nСтавка 0% в день", "Досрочное"),
        ]
        for category,description,expected in cases:
            with self.subTest(category=category):
                with patch.object(ai.ai_gateway,"configured",return_value=False):
                    copy,status=await ai.enhance({"description":category,"benefits":[],"conditions":"","_product_context":category},[],ai.rko_product_facts({"description":description}))
                self.assertEqual(status,"not_configured")
                self.assertIn(expected," ".join(copy["benefits"]))
                self.assertNotIn("24/7",str(copy))
                self.assertNotIn("Ставка 0%",str(copy))

    async def test_real_suggest_route_uses_exact_offer_without_search(self):
        uuid=str(uuid4())
        offer=SimpleNamespace(id=12,active=True,name="Ozon РКО",lead_type="РКО",platform="RKO Group",logo_slug="",partner_url="",referral_url="https://partner.example.test/apply",target_action="Новый клиент")
        item={"uuid":uuid,"state":"open","title":"Ozon банк - РКО (короткая форма заявки)","category":{"title":"РКО"},"advertiser":{"title":"Ozon банк"},"short_description":"РКО для ИП и ООО (короткая форма заявки)","description":RKO_TEXT,"landings":[]}
        class Req(dict):
            method="POST"
            match_info={"id":"12"}
            json=AsyncMock(return_value={"rko_url":"","automatic":True})
        ai._cache.clear()
        with patch.object(storefront.db,"get_offer",AsyncMock(return_value=offer)),patch.object(storefront,"rows",AsyncMock(return_value={12:{"rko_uuid":uuid}})),patch.object(storefront,"mapped_rko_uuids",AsyncMock(return_value={12:[uuid]})),patch.object(rko_group,"offer_detail",AsyncMock(return_value=item)),patch.object(sources,"research_official_product",AsyncMock()) as search,patch.object(ai.ai_gateway,"configured",return_value=True),patch.object(ai.ai_gateway,"request_json",AsyncMock(return_value=({"description_id":None,"benefit_ids":[]},"ok"))):
            response=await storefront.suggest_card(Req(uid=101))
        self.assertEqual(response.status,200)
        result=json.loads(response.text)
        self.assertEqual(result["web_status"],"rko_sufficient")
        self.assertEqual(result["ai_status"],"used")
        self.assertGreaterEqual(result["product_evidence_count"],4)
        self.assertEqual(len(result["customer_copy"]["benefits"]),4)
        self.assertTrue(any("бухгалтер" in b for b in result["customer_copy"]["benefits"]))
        self.assertNotIn("короткая форма",result["customer_copy"]["description"])
        search.assert_not_awaited()
        ai._cache.clear()
