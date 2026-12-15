"""Owner-chat gate and consistent authenticated HTTP backup on a synthetic database."""
import hashlib
import hmac
import json
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlencode

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from app import main, webapp

TOKEN = "synthetic-token-not-valid-in-telegram"


def signed(uid):
    fields = {"auth_date": str(int(time.time())), "user": json.dumps({"id":uid})}
    check = "\n".join(f"{k}={v}" for k,v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData",TOKEN.encode(),hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret,check.encode(),hashlib.sha256).hexdigest()
    return {"X-Init-Data":urlencode(fields)}


class PrivateBoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def test_owner_private_gate(self):
        def event(uid, chat_id, kind):
            return SimpleNamespace(from_user=SimpleNamespace(id=uid),chat=SimpleNamespace(id=chat_id,type=kind))
        gate = main.OwnerPrivate()
        with patch.object(main.settings,"owner_telegram_id",101):
            self.assertTrue(await gate(event(101,101,"private")))
            self.assertFalse(await gate(event(102,102,"private")))
            self.assertFalse(await gate(event(101,-1,"group")))
            self.assertTrue(await gate(SimpleNamespace(from_user=SimpleNamespace(id=101),message=event(101,101,"private"))))
            self.assertFalse(await gate(SimpleNamespace(from_user=SimpleNamespace(id=101),message=None)))
        with patch.object(main.settings,"owner_telegram_id",None):
            self.assertFalse(await gate(event(101,101,"private")))

    async def test_backup_snapshot_contains_committed_wal(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory)/"source.db"
            with closing(sqlite3.connect(source)) as conn:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA wal_autocheckpoint=0")
                conn.execute("CREATE TABLE sample (value TEXT)")
                conn.commit()
                conn.execute("INSERT INTO sample VALUES ('committed')")
                conn.commit()
                with patch.object(webapp.settings,"database_url","sqlite+aiosqlite:///"+str(source)), patch.object(webapp.settings,"owner_telegram_id",101), patch.object(webapp.settings,"bot_token",TOKEN):
                    app=web.Application(middlewares=[webapp.owner_only])
                    app.router.add_get("/api/backup",webapp.backup_file,allow_head=False)
                    async with TestClient(TestServer(app)) as client:
                        self.assertEqual((await client.get("/api/backup")).status,403)
                        self.assertEqual((await client.get("/api/backup",headers=signed(102))).status,403)
                        response=await client.get("/api/backup",headers=signed(101))
                        self.assertEqual(response.status,200)
                        self.assertEqual(response.headers["Cache-Control"],"no-store")
                        restored=Path(directory)/"download.db"
                        restored.write_bytes(await response.read())
                        with closing(sqlite3.connect(restored)) as copy:
                            self.assertEqual(copy.execute("PRAGMA quick_check").fetchall(),[("ok",)])
                            self.assertEqual(copy.execute("SELECT value FROM sample").fetchall(),[("committed",)])
