"""Exercise the public guide entry point and consent without contacting Telegram."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app import client_bot as bot, storefront_analytics as analytics
from app.lead_magnets import GUIDE_INTERESTS, SCREENS


def make_callback(data, *, chat_type="private", ident="synthetic"):
    return SimpleNamespace(
        data=data, id=ident, bot=SimpleNamespace(),
        from_user=SimpleNamespace(id=777, full_name="Synthetic", username="test_user"),
        message=SimpleNamespace(chat=SimpleNamespace(type=chat_type), answer=AsyncMock()),
        answer=AsyncMock(),
    )


class LeadMagnetTests(unittest.IsolatedAsyncioTestCase):
    async def test_start_reads_without_intake(self):
        message = SimpleNamespace(text="/start guide_threads", answer=AsyncMock())
        with patch.object(bot, "record_request", AsyncMock()) as record, \
             patch.object(bot, "pending_selection", AsyncMock()) as pending:
            await bot.start(message)
            record.assert_not_awaited()
            pending.assert_not_awaited()
        markup = message.answer.await_args.kwargs["reply_markup"]
        self.assertEqual([r[0].callback_data for r in markup.inline_keyboard],
                         ["guide:p1:threads", "guide:b1:threads"])
        message.text = "/start guide_unknown"
        await bot.start(message)
        self.assertEqual(message.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data,
                         "guide:p1:direct")

    async def test_navigation_each_screen_no_request_until_consent(self):
        with patch.object(bot, "record_request", AsyncMock()) as record:
            for page, (body, navigation, key) in SCREENS.items():
                cb = make_callback(f"guide:{page}:vk")
                await bot.guide_navigation(cb)
                cb.answer.assert_awaited_once()
                self.assertEqual(cb.message.answer.await_args.args[0], body)
                buttons = [r[0].callback_data for r in cb.message.answer.await_args.kwargs["reply_markup"].inline_keyboard]
                self.assertEqual(buttons, ([f"intake:{key}:vk"] if key else []) +
                                 [f"guide:{target}:vk" for _, target in navigation])
                self.assertTrue(all(len(b.encode("utf-8")) <= 64 for b in buttons))
            record.assert_not_awaited()
        for data, kind in (("guide:missing:vk","private"),("guide:p1:not_a_source","private"),("guide:p1:vk","group")):
            cb = make_callback(data, chat_type=kind)
            await bot.guide_navigation(cb)
            cb.message.answer.assert_not_awaited()

    async def test_two_distinct_consented_requests_preserve_source(self):
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        owner = SimpleNamespace(send_message=AsyncMock())
        try:
            with patch.object(bot.db, "engine", engine), \
                 patch.object(bot.db, "Session", async_sessionmaker(engine)), \
                 patch.object(bot.settings, "subscription_gate_enabled", False):
                await bot.init_intake()
                await analytics.init_analytics()
                for key, source in (("guide_partner", "threads"), ("guide_rko", "vk")):
                    cb = make_callback(f"intake:{key}:{source}", ident=key)
                    await bot.intake(cb, owner, 101, "manager_test")
                    self.assertEqual(cb.answer.await_args.args[0], "Обращение принято")
                    await bot.intake(make_callback(f"intake:{key}:{source}", ident=key+"-again"),
                                     owner, 101, "manager_test")
                requests = {r["interest"]: r for r in await bot.list_requests(101)}
                self.assertEqual(set(requests), set(GUIDE_INTERESTS))
                self.assertEqual(requests["guide_partner"]["source"], "threads")
                self.assertEqual(requests["guide_rko"]["source"], "vk")
                for key, request in requests.items():
                    self.assertEqual(request["product_name"], GUIDE_INTERESTS[key])
                    self.assertIsNone(request["offer_id"])
                    self.assertIsNone(request["lead_id"])
                    self.assertIn("не заявка", request["confirmation"])
                self.assertEqual(owner.send_message.await_count, 2)
                self.assertEqual(await bot.list_requests(102), [])
                report = json.loads((await analytics.report({"uid":101})).text)
                by_source = {row["source"]:row for row in report["sources"]}
                guide_counts = {row["source"]:row for row in report["guide_requests"]}
                self.assertEqual(by_source["threads"]["requests"], 0)
                self.assertEqual(by_source["vk"]["requests"], 1)
                self.assertEqual(guide_counts["threads"]["partner"], 1)
                self.assertEqual(guide_counts["vk"]["rko"], 1)
                foreign = json.loads((await analytics.report({"uid":102})).text)
                self.assertFalse(any(row["partner"] or row["rko"] for row in foreign["guide_requests"]))
                with self.assertRaisesRegex(ValueError, "не является заявкой"):
                    await bot.convert_request(101, "guide_partner", 123)
        finally:
            await engine.dispose()

    async def test_existing_subscription_gate_still_applies_to_contact_only(self):
        cb = make_callback("intake:guide_rko:web_threads")
        with patch.object(bot.settings, "subscription_gate_enabled", True), \
             patch.object(bot, "subscription_step", AsyncMock(return_value="bridge")) as gate, \
             patch.object(bot, "show_subscription_step", AsyncMock()) as show, \
             patch.object(bot, "record_request", AsyncMock()) as record:
            await bot.intake(cb, None, 101, "manager_test")
            self.assertEqual(gate.await_args.args[2], True)
            show.assert_awaited_once()
            record.assert_not_awaited()
        nav = make_callback("guide:b4:web_threads")
        await bot.guide_navigation(nav)
        self.assertEqual(nav.message.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data,
                         "intake:guide_rko:web_threads")
