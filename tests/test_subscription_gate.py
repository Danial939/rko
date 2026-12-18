"""Subscription funnel checks with synthetic Telegram responses; no live leads."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from app import client_bot as bot, storefront, storefront_tracking


class SubscriptionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        config = patch.multiple(bot.settings, subscription_gate_enabled=True,
            storefront_bridge_chat="@bridge_test",main_subscription_chat="@main_test",main_subscription_username="@main_test",
            storefront_bridge_invite="https://t.me/+SyntheticInvite",main_subscription_invite="",bridge_to_main_invite="")
        config.start()
        self.addCleanup(config.stop)
        link=patch.object(bot,"_main_subscription_url",None)
        link.start()
        self.addCleanup(link.stop)

    def fake_bot(self, bridge="left", main="left", admin=True):
        async def member(chat,uid):
            status = ("administrator" if admin else "member") if uid==100 else (
                bridge if chat=="@bridge_test" else main)
            return SimpleNamespace(status=status)
        return SimpleNamespace(id=100,get_chat_member=AsyncMock(side_effect=member))

    async def test_check_order_and_admin(self):
        client=self.fake_bot()
        self.assertEqual(await bot.subscription_step(client,200,True),"bridge")
        self.assertEqual(client.get_chat_member.await_count,2)
        self.assertEqual(await bot.subscription_step(self.fake_bot(bridge="member"),200,True),"main")
        self.assertEqual(await bot.subscription_step(self.fake_bot("member","member"),200,True),"verified")
        self.assertEqual(await bot.subscription_step(self.fake_bot(main="member"),200,False),"verified")
        self.assertEqual(await bot.subscription_step(self.fake_bot("member","member",False),200,True),"error")
        broken=self.fake_bot()
        broken.get_chat_member.side_effect=RuntimeError()
        self.assertEqual(await bot.subscription_step(broken,200,True),"error")

    async def test_offer_callback_fails_closed_and_keeps_source(self):
        offer=SimpleNamespace(name="Synthetic offer",id=12,check={},loan=False,digest="0123456789ab")
        callback=SimpleNamespace(id="test",data="intake:offer_12:threads:"+offer.digest,
            bot=self.fake_bot(),from_user=SimpleNamespace(id=200,full_name="Synthetic",username="test_user"),
            message=SimpleNamespace(chat=SimpleNamespace(type="private"),answer=AsyncMock()),answer=AsyncMock())
        owner=SimpleNamespace(send_message=AsyncMock())
        with patch.object(bot,"published_offer",AsyncMock(return_value=offer)), \
             patch.object(bot,"record_request",AsyncMock(return_value=True)) as record, \
             patch.object(bot,"convert_request",AsyncMock()),patch.object(bot,"clear_selection",AsyncMock()):
            await bot.intake(callback,owner,101,"manager_test")
            record.assert_not_awaited()
            keyboard=callback.message.answer.await_args.kwargs["reply_markup"].inline_keyboard
            self.assertEqual(keyboard[0][0].url,"https://t.me/+SyntheticInvite")
            self.assertEqual(keyboard[1][0].callback_data,callback.data)
            callback.bot=self.fake_bot("member","left")
            await bot.intake(callback,owner,101,"manager_test")
            record.assert_not_awaited()
            self.assertEqual(callback.message.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].url,"https://t.me/main_test")
            callback.bot=self.fake_bot("member","member")
            await bot.intake(callback,owner,101,"manager_test")
            record.assert_awaited_once()
            self.assertEqual(record.await_args.args[3],"threads")
            self.assertIn("https://t.me/manager_test?",callback.message.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].url)

    async def test_external_generic_traffic_has_no_bridge_invite(self):
        callback=SimpleNamespace(id="test",data="intake:rko:threads",bot=self.fake_bot(),
            from_user=SimpleNamespace(id=200),message=SimpleNamespace(chat=SimpleNamespace(type="private"),answer=AsyncMock()),answer=AsyncMock())
        with patch.object(bot,"record_request",AsyncMock()) as record:
            await bot.intake(callback,None,101,"manager_test")
            record.assert_not_awaited()
            self.assertEqual(callback.message.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].url,"https://t.me/main_test")
            callback.data="intake:rko:web_threads"
            await bot.intake(callback,None,101,"manager_test")
            self.assertEqual(callback.message.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].url,"https://t.me/+SyntheticInvite")

    async def test_pending_selection_survives_return(self):
        engine=create_async_engine("sqlite+aiosqlite:///:memory:")
        try:
            with patch.object(bot.db,"engine",engine),patch.object(bot.db,"Session",async_sessionmaker(engine)):
                await bot.init_intake()
                await bot.remember_selection(200,"offer_12","threads")
                self.assertEqual(tuple(await bot.pending_selection(200)),("offer_12","threads"))
                message=SimpleNamespace(text="/start resume",from_user=SimpleNamespace(id=200),answer=AsyncMock())
                with patch.object(bot,"published_offer",AsyncMock(return_value=object())),patch.object(bot,"show_offer",AsyncMock()) as show:
                    await bot.start(message)
                    self.assertEqual(show.await_args.args[2:],("offer_12","threads"))
                await bot.clear_selection(200,"offer_12")
                self.assertIsNone(await bot.pending_selection(200))
        finally:
            await engine.dispose()

    async def test_public_direct_offer_is_projected_as_bot_link(self):
        offer=SimpleNamespace(id=12,name="Synthetic card",lead_type="Дебетовая карта",referral_url="https://example.test/offer",active=True)
        publication={12:{"published":True,"mode":"direct","description":"Public text"}}
        with patch.object(storefront.settings,"owner_telegram_id",101),patch.object(bot,"is_ready",return_value=True), \
             patch.object(storefront,"rows",AsyncMock(return_value=publication)), \
             patch.object(storefront.db,"list_offers",AsyncMock(return_value=[offer])), \
             patch.object(storefront,"effective_client_link",return_value=offer.referral_url):
            result=json.loads((await storefront.public_offers(None)).text)
            self.assertEqual(result[0]["mode"],"assisted")
            self.assertEqual(result[0]["url"],"https://t.me/clientrkobot?start=offer_12")
            self.assertNotIn("example.test",str(result))
        from aiohttp.web import HTTPNotFound
        with self.assertRaises(HTTPNotFound):
            await storefront_tracking.click(None)

    async def test_numeric_bridge_chat(self):
        client=self.fake_bot()
        client.get_chat_member.side_effect=None
        client.get_chat_member.return_value=SimpleNamespace(status="administrator")
        with patch.object(bot.settings,"storefront_bridge_chat","-1001234567890"):
            self.assertEqual(await bot.subscription_step(client,200,True),"verified")
            self.assertEqual(client.get_chat_member.await_args_list[0].args,(-1001234567890,100))

    async def test_error_keeps_subscription_buttons_and_offer(self):
        offer=SimpleNamespace(name="Synthetic offer",id=12,check={},loan=False,digest="0123456789ab")
        callback=SimpleNamespace(id="test",data="intake:offer_12:threads:"+offer.digest,
            bot=self.fake_bot(),from_user=SimpleNamespace(id=200,full_name="Synthetic",username="test_user"),
            message=SimpleNamespace(chat=SimpleNamespace(type="private"),answer=AsyncMock()),answer=AsyncMock())
        callback.bot.get_chat_member.side_effect=RuntimeError("Telegram unavailable")
        with patch.object(bot,"published_offer",AsyncMock(return_value=offer)), \
             patch.object(bot,"record_request",AsyncMock()) as record, \
             patch.object(bot,"clear_selection",AsyncMock()) as clear:
            await bot.intake(callback,None,101,"manager_test")
            record.assert_not_awaited()
            clear.assert_not_awaited()
            kb=callback.message.answer.await_args.kwargs["reply_markup"].inline_keyboard
            self.assertEqual(kb[0][0].url,"https://t.me/+SyntheticInvite")
            self.assertEqual(kb[1][0].url,"https://t.me/main_test")
            self.assertEqual(kb[2][0].callback_data,callback.data)
            self.assertIn("продукт сохранён",callback.message.answer.await_args.args[0])

    async def test_external_error_never_exposes_storefront_invite(self):
        callback=SimpleNamespace(data="intake:rko:threads",answer=AsyncMock(),
            message=SimpleNamespace(answer=AsyncMock()))
        await bot.show_subscription_step(callback,"error",False)
        kb=callback.message.answer.await_args.kwargs["reply_markup"].inline_keyboard
        self.assertEqual(len(kb),2)
        self.assertEqual(kb[0][0].url,"https://t.me/main_test")
        self.assertEqual(kb[1][0].callback_data,callback.data)

    async def test_main_link_resolved_from_numeric_chat(self):
        client=SimpleNamespace(get_chat=AsyncMock(return_value=SimpleNamespace(
            id=-1001234567890,username="new_main_test",invite_link=None)))
        with patch.object(bot.settings,"main_subscription_chat","-1001234567890"),patch.object(bot,"_main_subscription_url",None):
            await bot.resolve_main_subscription_url(client)
            client.get_chat.assert_awaited_once_with(-1001234567890)
            self.assertEqual(bot.main_subscription_button().url,"https://t.me/new_main_test")
            client.get_chat.return_value=SimpleNamespace(id=-1001234567890,username=None,invite_link="https://t.me/+MainSynthetic")
            await bot.resolve_main_subscription_url(client)
            self.assertEqual(bot.main_subscription_button().url,"https://t.me/+MainSynthetic")
            client.get_chat.return_value.invite_link=None
            await bot.resolve_main_subscription_url(client)
            self.assertEqual(bot.main_subscription_button().url,"https://t.me/bridge_test")

    async def test_storefront_routes_via_bridge_post_only(self):
        callback=SimpleNamespace(data="intake:offer_12:threads:0123456789ab",answer=AsyncMock(),
            message=SimpleNamespace(answer=AsyncMock()))
        with patch.object(bot.settings,"bridge_to_main_invite","https://t.me/+ReservedMain"),patch.object(bot,"_main_subscription_url","https://t.me/+ReservedMain"):
            for step in ("bridge","error","main"):
                await bot.show_subscription_step(callback,step,True)
                kb=callback.message.answer.await_args.kwargs["reply_markup"].inline_keyboard
                self.assertEqual(len(kb),2)
                self.assertEqual(kb[0][0].url,"https://t.me/bridge_test" if step=="main" else "https://t.me/+SyntheticInvite")
                self.assertEqual(kb[1][0].callback_data,callback.data)
                self.assertIn("основной канал",callback.message.answer.await_args.args[0])
            await bot.show_subscription_step(callback,"error",False)
            kb=callback.message.answer.await_args.kwargs["reply_markup"].inline_keyboard
            self.assertNotIn(kb[0][0].url,("https://t.me/+SyntheticInvite","https://t.me/+ReservedMain"))
