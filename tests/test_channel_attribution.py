"""Synthetic tests for source-specific Telegram invitations; never contact Telegram in CI."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from app import channel_attribution as channel, database as db


class ChannelTests(unittest.IsolatedAsyncioTestCase):
    async def test_setup_attribution_and_redirect(self):
        engine=create_async_engine("sqlite+aiosqlite:///:memory:")
        try:
            with patch.object(db,"engine",engine),patch.object(db,"Session",async_sessionmaker(engine,expire_on_commit=False)),patch.object(channel.settings,"owner_telegram_id",101):
                await channel.init_channel()
                bot=AsyncMock()
                bot.get_chat.return_value=SimpleNamespace(id=-1001,type="channel",username="bank1r")
                bot.get_me.return_value=SimpleNamespace(id=42)
                bot.get_chat_member.side_effect=lambda chat,uid: SimpleNamespace(status="creator" if uid==101 else "administrator",can_invite_users=True)
                def invite(**kw):
                    return SimpleNamespace(creates_join_request=True,is_revoked=False,invite_link="https://t.me/+"+kw["name"].split()[-1])
                bot.create_chat_invite_link.side_effect=invite
                with self.assertRaises(ValueError):
                    await channel.ensure_links(bot,102)
                saved=await channel.ensure_links(bot,101)
                self.assertEqual(len(saved),len(channel.SOURCES))
                self.assertTrue(all(c.kwargs["creates_join_request"] for c in bot.create_chat_invite_link.call_args_list))
                await channel.ensure_links(bot,101)
                self.assertEqual(bot.create_chat_invite_link.await_count,len(channel.SOURCES))
                threads=saved["threads"]["invite_link"]
                tiktok=saved["tiktok"]["invite_link"]
                self.assertTrue(await channel.record_join_request(101,-1001,501,threads))
                self.assertFalse(await channel.record_join_request(101,-1001,501,tiktok))
                self.assertFalse(await channel.record_join_request(101,-1002,502,threads))
                self.assertFalse(await channel.record_join_request(102,-1001,502,threads))
                self.assertFalse(await channel.record_joined(101,-1001,501,tiktok))
                self.assertTrue(await channel.record_joined(101,-1001,501))
                self.assertFalse(await channel.record_joined(101,-1001,501))
                self.assertTrue(await channel.record_join_request(101,-1001,502,tiktok))
                app=web.Application()
                app.router.add_get("/go/channel/{source}",channel.redirect,allow_head=False)
                app.router.add_get("/public/channel",channel.public_status)
                async with TestClient(TestServer(app)) as client:
                    response=await client.get("/go/channel/threads",allow_redirects=False)
                    self.assertEqual(response.status,302)
                    self.assertEqual(response.headers["Location"],threads)
                    self.assertEqual((await client.get("/go/channel/unknown",allow_redirects=False)).status,404)
                    self.assertEqual(await (await client.get("/public/channel?source=threads")).json(),{"available":True})
                    self.assertEqual(await (await client.get("/public/channel?source=unknown")).json(),{"available":False})
                report={r["source"]:r for r in await channel.report(101)}
                self.assertEqual((report["threads"]["clicks"],report["threads"]["requests"],report["threads"]["joined"]),(1,1,1))
                self.assertEqual((report["tiktok"]["requests"],report["tiktok"]["joined"]),(1,0))
                self.assertTrue(all(r["requests"]==0 for r in await channel.report(102)))
                bot.approve_chat_join_request.assert_not_awaited()
        finally:
            await engine.dispose()

    async def test_invalid_invites(self):
        for url in ("https://t.me/bank1r","https://t.me.evil.test/+foo","https://t.me/+","https://t.me/+foo/bar","http://t.me/+foo"):
            self.assertFalse(channel.valid_invite(url))
        self.assertTrue(channel.valid_invite("https://t.me/+abc-123"))
