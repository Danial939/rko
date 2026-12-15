import base64
import gzip
import hashlib
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from app.bootstrap_restore import restore_initial_database, AAD, REQUIRED_TABLES


class InitialRestoreTests(unittest.TestCase):
    def test_restores_only_once_and_preserves_later_writes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            original = root / "source.db"
            target = root / "volume" / "rko_manager.db"
            target.parent.mkdir()
            with closing(sqlite3.connect(original)) as conn:
                for table in REQUIRED_TABLES:
                    conn.execute(f'CREATE TABLE "{table}" (owner_id INTEGER)')
                    conn.execute(f'INSERT INTO "{table}" VALUES (123)')
                conn.commit()
            raw = original.read_bytes()
            key = AESGCM.generate_key(bit_length=256)
            nonce = os.urandom(12)
            payload = base64.b64encode(nonce + AESGCM(key).encrypt(nonce, gzip.compress(raw), AAD)).decode()
            values = {"RKO_RESTORE_PAYLOAD": payload, "RKO_RESTORE_KEY": key.hex(),
                "RKO_RESTORE_SHA256": hashlib.sha256(raw).hexdigest(),
                "RAILWAY_VOLUME_MOUNT_PATH": str(target.parent)}
            url = "sqlite+aiosqlite:///" + str(target)
            with patch.dict(os.environ, values):
                with self.assertRaises(RuntimeError):
                    restore_initial_database(url, 999)
                self.assertFalse(target.exists())
                self.assertTrue(restore_initial_database(url, 123))
                self.assertEqual(target.read_bytes(), raw)
                with closing(sqlite3.connect(target)) as conn:
                    conn.execute("INSERT INTO leads VALUES (123)")
                    conn.commit()
                self.assertFalse(restore_initial_database(url, 123))
                with closing(sqlite3.connect(target)) as conn:
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0], 2)
