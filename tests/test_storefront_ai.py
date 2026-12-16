"""Synthetic tests for the XEROSHARC public-card pipeline. No real API calls."""
import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from app import ai_gateway as gateway, storefront_ai as ai, storefront_auto as auto, storefront_loan as loan
from app import storefront, rko_group

class GroundingTests(unittest.TestCase):
    def test_selects_material_benefits_and_preserves_numbers(self):
        facts=ai.official_facts("""
# Дебетовая карта для ежедневных покупок и расчётов
До 10%
Кешбэк за покупки в выбранных категориях
При покупках от 5 000 рублей в месяц
Бесплатное обслуживание при покупках от 3 000 рублей
Доставка карты курьером
Управление картой в мобильном приложении
Гарантированное одобрение без отказа
Вознаграждение партнёру 99999
""")
        candidates=ai.make_candidates(facts)
        lookup={c["kind"]:c for c in candidates}
        self.assertIn("10%",lookup["cashback"]["fact"])
        self.assertIn("5 000",lookup["cashback"]["fact"])
        self.assertNotIn("99999",str(candidates))
        self.assertNotIn("Гарантированное",str(candidates))
        selected=[lookup[k]["id"] for k in ("cashback","free_service","delivery")]
        choice=ai.selection({"description_id":lookup["description"]["id"],"benefit_ids":selected},candidates)
        self.assertIsNotNone(choice)
        base={"description":"Банковская карта для покупок и повседневных расходов.","conditions":"Проверьте актуальные условия.","benefits":[]}
        copy=ai.build_copy(choice,candidates,base)
        self.assertEqual(len(copy["benefits"]),3)
        self.assertIn("5 000",copy["conditions"])
        self.assertIn("3 000",copy["conditions"])
        self.assertIn("Проверьте актуальные условия",copy["conditions"])
        self.assertTrue(all(len(x)<=140 for x in copy["benefits"]))
        self.assertEqual(len(copy["evidence"]),3)
        self.assertIsNone(ai.selection({"description_id":None,"benefit_ids":[999999]},candidates))
        self.assertIsNone(ai.selection({"description_id":None,"benefit_ids":[selected[0],selected[0]]},candidates))
        self.assertIsNone(ai.selection({"description_id":None,"benefit_ids":[selected[0]],"benefits":["50% кешбэк"]},candidates))

    def test_local_rko_values_never_enter_external_prompt(self):
        evidence={"short_description":"Дебетовая карта для покупок.",
                  "description":"Кешбэк 7% за покупки в выбранных категориях\nБесплатное обслуживание при покупках от 4321 рублей\nВознаграждение партнёру 98765 рублей\nЛид оплачивается после активации карты\nДоставка карты курьером\nКлюч API sk-secretsecret"}
        facts=ai.rko_product_facts(evidence)
        self.assertTrue(any("4321" in x for x in facts))
        self.assertFalse(any("98765" in x or "secret" in x for x in facts))
        candidates=ai.make_candidates([],facts)
        outbound=json.dumps(ai.model_candidates(candidates),ensure_ascii=False)
        self.assertNotIn("4321",outbound)
        self.assertNotIn("7%",outbound)
        self.assertNotIn("98765",outbound)
        self.assertIn("cashback",outbound)
        self.assertIn("free_service",outbound)
        ids=[c["id"] for c in candidates if c["kind"] in ("cashback","free_service")]
        copy=ai.build_copy(ai.selection({"description_id":None,"benefit_ids":ids},candidates),candidates,{"description":"Банковская карта для покупок.","conditions":"","benefits":[]})
        self.assertIn("4321",copy["conditions"])
        self.assertIn("7%",copy["conditions"])

    def test_unqualified_loan_rate_and_false_claims_not_advertised(self):
        c=ai.make_candidates(["Ставка 0% в день","Гарантированное одобрение","Перевод на банковскую карту","Выдача без отказа","Обслуживание стоит 500 рублей"])
        self.assertEqual([x["kind"] for x in c],["loan_card"])
        self.assertIn("после одобрения",c[0]["label"])

class GatewayTests(unittest.IsolatedAsyncioTestCase):
    async def test_fixed_endpoint_bearer_and_bounded_reasoning(self):
        requests=[]
        def handler(req):
            requests.append(req)
            self.assertEqual(str(req.url),"https://xerosharc.site/v1/chat/completions")
            self.assertEqual(req.headers["Authorization"],"Bearer synthetic-test-key")
            body=json.loads(req.content)
            self.assertEqual(body["model"],"gpt-6.1-sol")
            self.assertEqual(body["reasoning_effort"],"low")
            self.assertFalse(body["stream"])
            self.assertLessEqual(body["max_completion_tokens"],1800)
            return httpx.Response(200,json={"choices":[{"finish_reason":"stop","message":{"content":"{\"description_id\":null,\"benefit_ids\":[1]}"}}]})
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
        cfg=SimpleNamespace(xerosharc_api_key="synthetic-test-key",xerosharc_model="gpt-6.1-sol",xerosharc_protocol="chat_completions")
        with patch.object(gateway,"settings",cfg),patch.object(gateway.httpx,"AsyncClient",return_value=client):
            value,status=await gateway.request_json("system",{"public_facts":[]})
        self.assertEqual(status,"ok")
        self.assertEqual(value["benefit_ids"],[1])
        self.assertEqual(len(requests),1)

    async def test_responses_protocol_and_refusal(self):
        def handler(req):
            self.assertEqual(str(req.url),"https://xerosharc.site/v1/responses")
            body=json.loads(req.content)
            self.assertFalse(body["store"])
            self.assertEqual(body["reasoning"]["effort"],"low")
            return httpx.Response(200,json={"status":"completed","output":[{"type":"message","content":[{"type":"output_text","text":"{\"description_id\":null,\"benefit_ids\":[1]}"}]}]})
        cfg=SimpleNamespace(xerosharc_api_key="synthetic-test-key",xerosharc_model="gpt-6.1-sol",xerosharc_protocol="responses")
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
        with patch.object(gateway,"settings",cfg),patch.object(gateway.httpx,"AsyncClient",return_value=client):
            value,status=await gateway.request_json("system",{})
        self.assertEqual(status,"ok")
        self.assertEqual(value["benefit_ids"],[1])
        client=httpx.AsyncClient(transport=httpx.MockTransport(lambda req:httpx.Response(401,text="secret response")))
        with patch.object(gateway,"settings",cfg),patch.object(gateway.httpx,"AsyncClient",return_value=client):
            self.assertEqual(await gateway.request_json("system",{}),(None,"unauthorized"))

    async def test_missing_key_and_invalid_ai_keep_base(self):
        base={"description":"Исходное описание","benefits":["Заявка онлайн"],"conditions":"Условия"}
        with patch.object(ai.ai_gateway,"configured",return_value=False),patch.object(ai.ai_gateway,"request_json",AsyncMock()) as req:
            copy,status=await ai.enhance(base,["Доставка карты курьером"])
            self.assertEqual(status,"not_configured")
            self.assertEqual(copy["benefits"],[])
            req.assert_not_awaited()
        with patch.object(ai.ai_gateway,"configured",return_value=True),patch.object(ai,"choose",AsyncMock(return_value=(None,"invalid_response"))):
            copy,status=await ai.enhance(base,["Бесплатная доставка карты курьером"])
            self.assertEqual(status,"invalid_response")
            self.assertEqual(copy["benefits"],["Бесплатная доставка карты курьером"])

    async def test_cache_coalesces_paid_calls(self):
        candidates=ai.make_candidates(["Кешбэк за покупки в выбранных категориях","Доставка карты курьером"])
        choice={"description_id":None,"benefit_ids":[candidates[0]["id"]]}
        ai._cache.clear()
        ai._inflight.clear()
        with patch.object(ai.ai_gateway,"request_json",AsyncMock(return_value=(choice,"ok"))) as req:
            results=await asyncio.gather(ai.choose(candidates),ai.choose(candidates))
            self.assertTrue(all(x[0]==choice for x in results))
            self.assertEqual((await ai.choose(candidates))[1],"cached")
            req.assert_awaited_once()
        ai._cache.clear()

    async def test_full_automatic_draft_uses_model_but_keeps_cd_and_referral(self):
        offer=SimpleNamespace(name="Тестовая карта",lead_type="Дебетовая карта",referral_url="")
        landing=str(uuid4())
        item={"uuid":str(uuid4()),"landings":[{"uuid":landing}],"user_rate":{"actions":[{"target_action":{"title":"Новый клиент"},"reward":98765}]}}
        draft={"description":"Банковская карта для покупок и повседневных расходов.","benefits":[],"conditions":"Проверьте тариф.","rko_evidence":{"description":"Кешбэк 7% за покупки в выбранных категориях\nБесплатное обслуживание при покупках от 4321 рублей\nВознаграждение партнёру 98765 рублей"},"loan_suggestion":loan.suggest(item,loan=False)}
        async def fake_model(system,data):
            rendered=json.dumps(data,ensure_ascii=False)
            self.assertNotIn("4321",rendered)
            self.assertNotIn("98765",rendered)
            self.assertNotIn(landing,rendered)
            ids=[c["id"] for c in data["public_facts"] if c["kind"] in ("cashback","free_service")]
            return {"description_id":None,"benefit_ids":ids},"ok"
        ai._cache.clear()
        with patch.object(ai.ai_gateway,"configured",return_value=True),patch.object(ai.ai_gateway,"request_json",AsyncMock(side_effect=fake_model)),patch.object(rko_group,"request",AsyncMock(return_value={"short":"https://partner.example.test/apply","markers":[{"key":"click_id"}]})):
            result=await auto.prepare(draft,item,offer,{})
        self.assertEqual(result["ai_status"],"used")
        self.assertEqual(result["loan_suggestion"]["new_customer"],"required")
        self.assertEqual(result["auto_client_url"],"https://partner.example.test/apply")
        self.assertTrue(result["auto_tracking_available"])
        self.assertIn("4321",result["customer_copy"]["conditions"])
        self.assertIn("7%",result["customer_copy"]["conditions"])
        self.assertNotIn("98765",str(result["customer_copy"]))
        ai._cache.clear()
