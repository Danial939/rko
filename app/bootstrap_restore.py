"""One-time, authenticated recovery of an SQLite backup on a persistent volume.

The migration payload is supplied only through Railway variables, never Git.
A populated database is never overwritten, even if the variables remain set.
"""
import base64
import gzip
import hashlib
import io
import logging
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

AAD = b"rko-sqlite-migration-v1"
MAX_BYTES = 64 * 1024 * 1024
REQUIRED_TABLES = {"leads", "offer_templates", "reminders", "conversation_messages", "notes"}


def restore_initial_database(database_url: str, owner_id: int | None) -> bool:
    payload = os.environ.get("RKO_RESTORE_PAYLOAD", "")
    if not payload:
        if os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") and database_url.startswith("sqlite+aiosqlite:///") and not Path(database_url.split(":///", 1)[1]).exists():
            raise RuntimeError("Empty persistent volume: recovery payload required")
        return False
    if not database_url.startswith("sqlite+aiosqlite:///"):
        raise RuntimeError("Initial restore requires SQLite")
    target = Path(database_url.split(":///", 1)[1]).resolve()
    mount = os.environ.get("RAILWAY_VOLUME_MOUNT_PATH", "")
    if not mount or not target.is_relative_to(Path(mount).resolve()):
        raise RuntimeError("Initial restore requires the persistent Railway volume")
    if target.exists():
        logging.info("Initial database restore skipped: database already exists")
        return False
    if not owner_id:
        raise RuntimeError("Initial restore requires an owner")
    key = bytes.fromhex(os.environ["RKO_RESTORE_KEY"])
    encrypted = base64.b64decode(payload, validate=True)
    compressed = AESGCM(key).decrypt(encrypted[:12], encrypted[12:], AAD)
    with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES or hashlib.sha256(raw).hexdigest() != os.environ["RKO_RESTORE_SHA256"]:
        raise RuntimeError("Initial restore checksum mismatch")
    if not raw.startswith(b"SQLite format 3\x00"):
        raise RuntimeError("Initial restore is not a SQLite database")
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".restore-", suffix=".db", dir=target.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(raw)
            file.flush()
            os.fsync(file.fileno())
        with closing(sqlite3.connect(temporary.as_uri() + "?mode=ro", uri=True)) as conn:
            if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise RuntimeError("Initial restore failed integrity check")
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not REQUIRED_TABLES.issubset(tables):
                raise RuntimeError("Initial restore lacks required CRM tables")
            for table in REQUIRED_TABLES | ({"rko_imports", "storefront_offers"} & tables):
                if conn.execute(f'SELECT 1 FROM "{table}" WHERE owner_id IS NULL OR owner_id != ? LIMIT 1', (owner_id,)).fetchone():
                    raise RuntimeError("Initial restore owner mismatch")
            counts = {table: conn.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0] for table in ("leads", "offer_templates")}
        # Create the final name only if it does not exist. Never replace live data.
        os.link(temporary, target)
        logging.info("Verified initial database restored: %s leads, %s offers", counts["leads"], counts["offer_templates"])
        return True
    finally:
        temporary.unlink(missing_ok=True)
