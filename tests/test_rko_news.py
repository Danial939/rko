from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
import tempfile
import json
import unittest
from unittest.mock import AsyncMock, Mock

from app import rko_news as news

NOW = datetime(2026, 12, 29, 13, tzinfo=timezone.utc)
OWNER = 99
GOOD = news.Item("RKO GROUP", "https://t.me/rkogroup/1", NOW, "РКО: изменены тарифы")
TG = """
<div class="tgme_widget_message" data-post="rkogroup/47">
<div class="tgme_widget_message_text js-message_text">РКО: <b>изменены</b> тарифы<br>
Проверяйте условия. <a href="https://not-allowed.test">https://not-allowed.test</a></div>
<time datetime="2026-12-29T10:00:00+00:00">10:00</time></div>
<div class="tgme_widget_message" data-post="evil/9">
<div class="tgme_widget_message_text">Чужой отправитель</div>
<time datetime="2026-12-29T10:00:00+00:00">10:00</time></div>
"""
RSS = b"""<rss><channel><item><title>New</title>
<link>http://www.cbr.ru/press/event/?id=123</link>
<pubDate>Tue, 29 Dec 2026 10:00:00 GMT</pubDate></item>
<item><title>Rejected</title><link>https://evil.test/press/ABC</link>
<pubDate>Tue, 29 Dec 2026 10:00:00 GMT</pubDate></item></channel></rss>"""


class SelectionTests(unittest.TestCase):
    def test_public_parsing(self):
        rows = news.parse_feed("https://t.me/s/rkogroup", TG.encode())
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].url, "https://t.me/rkogroup/47")
        self.assertEqual(rows[0].text, "РКО: изменены тарифы Проверяйте условия.")
        rss = news.parse_feed(news.FEEDS[0], RSS)
        self.assertEqual(len(rss), 1)
        self.assertEqual(rss[0].url, "https://www.cbr.ru/press/event/?id=123")
        self.assertEqual(news.parse_feed(news.FEEDS[0], b'<!DOCTYPE x>'), [])

    def test_selection_verified_sources_and_last30days_prioritization(self):
        old = news.Item("RKO GROUP", "https://t.me/rkogroup/2", NOW - timedelta(days=31), GOOD.text)
        unrelated = news.Item("FinCPA", "https://t.me/fincpanetworkru/1", NOW, "Ипотека: изменены ставки")
        match = news.Item("RKO GROUP", "https://t.me/rkogroup/3", NOW - timedelta(days=1), GOOD.text)
        raw = {"results": [{"url":"https://t.me/s/rkogroup/3"},
                           {"url":"https://t.me/rkogroup_fake/1"}, {"url":"https://evil.test/rkogroup/3"}]}
        ranked = news.verified_links(raw)
        self.assertEqual(ranked, {match.url})
        self.assertEqual(news.choose([GOOD, old, unrelated, match], {}, NOW, ranked), [match, GOOD])
        self.assertEqual(news.choose([GOOD], {GOOD.url: NOW.isoformat()}, NOW, ranked), [])
        self.assertEqual(news.choose([GOOD], {}, NOW, set(), since=NOW + timedelta(days=3)), [])

    def test_schedule_opt_in_and_timezone(self):
        s = Mock()
        config = SimpleNamespace(rko_news_enabled=False, owner_telegram_id=OWNER, client_bot_token="hidden")
        news.register_news(s, config)
        s.add_job.assert_not_called()
        config.rko_news_enabled = True
        news.register_news(s, config)
        self.assertEqual(s.add_job.call_args_list[0].kwargs["hour"], "0-22")
        self.assertEqual(s.add_job.call_args_list[1].kwargs["hour"], 23)
        self.assertEqual(s.add_job.call_args_list[1].kwargs["minute"], 0)
        self.assertEqual(str(s.add_job.call_args_list[0].kwargs["timezone"]), "Europe/Moscow")
        self.assertEqual(s.add_job.call_count, 3)


class DeliveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.path = Path(self.home.name) / "dedup.json"
        self.chat = SimpleNamespace(type="private", id=OWNER)
        self.bot = SimpleNamespace(
            get_me=AsyncMock(return_value=SimpleNamespace(username="clientrkobot")),
            get_chat=AsyncMock(return_value=self.chat),
            send_message=AsyncMock(return_value=SimpleNamespace(chat=self.chat, message_id=1)),
        )

    async def test_private_only_and_dedup(self):
        self.assertTrue(await news.deliver(self.bot, OWNER, [GOOD], self.path, NOW))
        self.assertFalse(await news.deliver(self.bot, OWNER, [GOOD], self.path, NOW))
        self.bot.send_message.assert_awaited_once()
        self.assertEqual(self.bot.send_message.call_args.args[0], OWNER)
        self.assertIn(GOOD.url, self.bot.send_message.call_args.args[1])
        self.assertIn(GOOD.url, news.load_state(self.path)[0])
        self.assertEqual(json.loads(self.path.read_text())["last_receipt"]["message_id"], 1)

    async def test_wrong_recipient_unconfirmed_or_bot_prevents_send(self):
        self.chat.type = "supergroup"
        self.assertFalse(await news.deliver(self.bot, OWNER, [GOOD], self.path, NOW))
        self.chat.type, self.chat.id = "private", OWNER + 1
        self.assertFalse(await news.deliver(self.bot, OWNER, [GOOD], self.path, NOW))
        self.bot.get_me.return_value.username = "other"
        self.assertFalse(await news.deliver(self.bot, OWNER, [GOOD], self.path, NOW))
        self.assertFalse(await news.deliver(self.bot, -100, [GOOD], self.path, NOW))
        self.bot.send_message.assert_not_awaited()
        self.assertFalse(self.path.exists())

    async def test_ambiguous_network_failure_not_resent(self):
        self.bot.send_message.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            await news.deliver(self.bot, OWNER, [GOOD], self.path, NOW)
        self.assertFalse(await news.deliver(self.bot, OWNER, [GOOD], self.path, NOW))
        self.bot.send_message.assert_awaited_once()

    async def test_evening_report_sent_once_separately_and_no_hourly_cutoff_update(self):
        await news.deliver(self.bot, OWNER, [GOOD], self.path, NOW)
        sent, _ = news.load_state(self.path)
        text = news.evening_text([GOOD], sent, [], NOW, set())
        self.assertIn("вечерний отчёт", text)
        self.assertIn(GOOD.url, text)
        t = NOW + timedelta(hours=5)
        self.assertTrue(await news.deliver(self.bot, OWNER, [], self.path, t, report=text, report_key="evening:2026-12-29"))
        self.assertFalse(await news.deliver(self.bot, OWNER, [], self.path, t, report=text, report_key="evening:2026-12-29"))
        self.assertEqual(self.bot.send_message.await_count, 2)
        self.assertEqual(news.load_state(self.path)[1], NOW)
