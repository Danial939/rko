"""Synthetic tests for the participation, AI and Telegram contact changes."""
import json
import unittest
from types import SimpleNamespace
from urllib.parse import urlparse, parse_qs
from unittest.mock import AsyncMock, patch

from app import storefront_loan as loan, client_bot, storefront_ai as ai, ai_gateway as gateway

class ParticipationTests(unittest.TestCase):
    def test_baseline_and_stricter_minima(self):
        value=loan.participation(loan.EMPTY)
        self.assertEqual((value["new_customer"],value["min_amount"],value["min_days"]),("required",5000,5))
        self.assertEqual(loan.participation(loan.EMPTY,False),loan.EMPTY)
        actual=loan.suggest(crm_action="Новый клиент. Займ от 10 тыс. рублей. Срок займа от 14 дней.")
        check=loan.participation(actual)
        self.assertEqual((check["min_amount"],check["min_days"]),(10000,14))
        explicit={**loan.EMPTY,"min_amount":7500,"min_days":10,"reviewed":True}
        self.assertEqual(loan.participation(explicit),{**explicit,"new_customer":"required"})
        row={"loan_check_json":json.dumps(explicit)}
        self.assertEqual(loan.participation_public(row,True)["min_amount"],7500)
        self.assertEqual(loan.participation_public({},True)["min_days"],5)
        self.assertEqual(loan.participation_public({},True,"Срок займа от 14 дней.")["min_days"],14)
        self.assertEqual(loan.participation_public({},False)["min_amount"],0)
        self.assertTrue(loan.participation_conflict({**loan.EMPTY,"offer_notes":"Срок по предложению: 3 дн."}))
        self.assertEqual(loan.participation({**loan.EMPTY,"offer_notes":"Срок по предложению: 12 дн."})["min_days"],12)

class QualityTests(unittest.IsolatedAsyncioTestCase):
    async def test_no_boilerplate_even_if_provider_available(self):
        base={"description":"Онлайн-заём","benefits":["Выдача онлайн","Поддержка 24/7","Заявка онлайн","Управление в приложении"],"conditions":"Проверьте ПСК."}
        with patch.object(ai.ai_gateway,"configured",return_value=True),patch.object(ai.ai_gateway,"request_json",AsyncMock()) as api:
            copy,status=await ai.enhance(base,["Заявка онлайн","Доставка карты курьером","Поддержка круглосуточно"])
            self.assertEqual(status,"no_public_facts")
            self.assertEqual(copy["benefits"],[])
            api.assert_not_awaited()
        self.assertEqual(ai.visible_benefits(["Заявка онлайн","Выдача 24/7","Кешбэк за покупки","Бесплатная доставка карты"]),["Кешбэк за покупки","Бесплатная доставка карты"])

    async def test_ai_sees_only_value_and_can_choose_no_benefits(self):
        base={"description":"Банковская карта для покупок и повседневных расходов.","benefits":[],"conditions":"Проверьте тариф."}
        facts=["Заявка онлайн","Кешбэк 5% за покупки в выбранных категориях","Бесплатная доставка карты","Работа 24/7"]
        async def fake(system,data):
            rendered=str(data)
            self.assertNotIn("24/7",rendered)
            self.assertNotIn("Заявка онлайн",rendered)
            ids=[c["id"] for c in data["public_facts"] if c["kind"]=="cashback"]
            return {"description_id":None,"benefit_ids":ids},"ok"
        ai._cache.clear()
        with patch.object(ai.ai_gateway,"configured",return_value=True),patch.object(ai.ai_gateway,"request_json",AsyncMock(side_effect=fake)):
            copy,status=await ai.enhance(base,facts)
        self.assertEqual(status,"used")
        self.assertEqual(len(copy["benefits"]),2)
        self.assertIn("5%",copy["benefits"][0])
        self.assertIn("кешб",copy["description"].casefold())
        self.assertIn("Проверьте тариф",copy["conditions"])
        self.assertIsNotNone(ai.selection({"description_id":None,"benefit_ids":[]},ai.make_candidates(facts)))
        ai._cache.clear()

    async def test_health_is_real_synthetic_request_and_cached(self):
        with patch.object(gateway,"_health_cache",None),patch.object(gateway,"configured",return_value=True),patch.object(gateway,"request_json",AsyncMock(return_value=({"ok":True},"ok"))) as req:
            self.assertEqual(await gateway.health(),"ok")
            self.assertEqual(await gateway.health(),"ok")
            req.assert_awaited_once()
            self.assertEqual(req.await_args.args[1],{"probe":True})

class TelegramTests(unittest.IsolatedAsyncioTestCase):
    def offer(self):
        return SimpleNamespace(id=12,name="Тестовый заём",provider="Test",description="Потребительский заём",
            benefits=["Досрочное погашение без комиссии"],conditions="Индивидуальные условия договора.",
            loan=True,check=loan.participation_public({},True),digest="0123456789ab")

    async def test_intro_and_prefill_are_specific(self):
        offer=self.offer()
        m=SimpleNamespace(answer=AsyncMock())
        await client_bot.show_offer(m,offer,"offer_12","threads")
        m.answer.assert_awaited_once()
        body=m.answer.await_args.args[0]
        self.assertNotIn("Как работаем",body)
        self.assertIn("Тестовый заём",body)
        self.assertIn("5 000",body)
        self.assertIn("Срок займа от 5",body)
        self.assertNotIn("40 000",body)
        button=m.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0]
        self.assertEqual(button.callback_data,"intake:offer_12:threads:0123456789ab")
        self.assertLessEqual(len(button.callback_data.encode()),64)
        url=client_bot.manager_keyboard("manager_test",offer.name,offer).inline_keyboard[0][0].url
        draft=parse_qs(urlparse(url).query)["text"][0]
        self.assertIn("Тестовый заём",draft)
        self.assertNotIn("5 000",draft)
        self.assertNotIn("Условия участия",draft)
        self.assertNotIn("Срок займа",draft)
        self.assertIn("подтверждаю",draft)
        self.assertNotIn("подписал",draft)
        self.assertNotIn("подтверждаю",client_bot.manager_message("Карта"))

    async def test_stale_confirmation_does_not_create_lead(self):
        offer=self.offer()
        callback=SimpleNamespace(id="test",data="intake:offer_12:threads:old",
             message=SimpleNamespace(chat=SimpleNamespace(type="private"),answer=AsyncMock()),answer=AsyncMock())
        with patch.object(client_bot,"published_offer",AsyncMock(return_value=offer)),patch.object(client_bot,"record_request",AsyncMock()) as record:
            await client_bot.intake(callback,SimpleNamespace(send_message=AsyncMock()),101,"manager_test")
            record.assert_not_awaited()
        callback.answer.assert_awaited_once()

    async def test_confirmed_request_notifies_with_source_and_product(self):
        offer=self.offer()
        callback=SimpleNamespace(id="test",data="intake:offer_12:threads:"+offer.digest,
             message=SimpleNamespace(chat=SimpleNamespace(type="private"),answer=AsyncMock()),answer=AsyncMock(),
             from_user=SimpleNamespace(id=1,full_name="Synthetic",username="test_user"))
        owner=SimpleNamespace(send_message=AsyncMock())
        with patch.object(client_bot,"published_offer",AsyncMock(return_value=offer)),patch.object(client_bot,"record_request",AsyncMock(return_value=True)) as record,patch.object(client_bot,"convert_request",AsyncMock()):
            await client_bot.intake(callback,owner,101,"manager_test")
            self.assertEqual(record.await_args.args[-1],offer.digest)
        notice=owner.send_message.await_args.args[1]
        self.assertIn("Источник: Threads",notice)
        self.assertIn("Продукт: Тестовый заём",notice)
        self.assertIn("Подтверждение клиента",notice)
        self.assertIn("5 000",notice)
