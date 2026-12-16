"""Offline merge checks; never use the live CRM database."""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from app.merge_db import merge

SCHEMA = """
CREATE TABLE offer_templates (id INTEGER PRIMARY KEY, owner_id INTEGER, name TEXT, platform TEXT);
CREATE TABLE leads (id INTEGER PRIMARY KEY, owner_id INTEGER, full_name TEXT, offer TEXT, created_at TEXT, offer_id INTEGER, status TEXT, platform TEXT);
CREATE TABLE reminders (id INTEGER PRIMARY KEY, owner_id INTEGER, lead_id INTEGER, message TEXT, remind_at TEXT);
CREATE TABLE client_requests (request_id TEXT PRIMARY KEY, owner_id INTEGER, telegram_id INTEGER, username TEXT, display_name TEXT, source TEXT, interest TEXT, offer_id INTEGER, product_name TEXT, created_at TEXT, status TEXT, lead_id INTEGER, handled_at TEXT);
CREATE TABLE storefront_daily (owner_id INTEGER, day TEXT, source TEXT, offer_id INTEGER, event TEXT, count INTEGER, PRIMARY KEY(owner_id,day,source,offer_id,event));
CREATE TABLE storefront_offers (owner_id INTEGER, offer_id INTEGER, description TEXT, mode TEXT, published BOOLEAN, source_url TEXT, source_checked TEXT, client_url TEXT, rko_uuid TEXT, PRIMARY KEY(owner_id,offer_id));
"""

class MergeInboxTests(unittest.TestCase):
    def test_remap_and_repeat_without_overwriting(self):
        with tempfile.TemporaryDirectory() as temp:
            source, target = str(Path(temp)/"old.db"), str(Path(temp)/"current.db")
            with closing(sqlite3.connect(source)) as conn:
                conn.executescript(SCHEMA + """
                INSERT INTO offer_templates VALUES (1,101,'Product','RKO Group');
                INSERT INTO leads VALUES (1,101,'Test','Product','2026-01-01',1,'В работе','RKO Group');
                INSERT INTO client_requests VALUES ('a',101,501,'test_user','Test','threads','rko',1,'Product','2026-01-01','converted',1,NULL);
                INSERT INTO storefront_daily VALUES (101,'2026-01-01','threads',1,'click',5);
                INSERT INTO storefront_offers VALUES (101,1,'Public description','direct',1,'https://example.test/terms','2026-12-16','https://example.test/customer','42257f58-a38d-4219-9bd6-efc8bee5e80a');
                INSERT INTO storefront_daily VALUES (101,'2026-01-01','threads',0,'view',12);
                """)
                conn.commit()
            with closing(sqlite3.connect(target)) as conn:
                conn.executescript(SCHEMA + """
                INSERT INTO offer_templates VALUES (1,102,'Other','RKO Group');
                INSERT INTO leads VALUES (1,102,'Other','Other','2026-01-01',1,'В работе','RKO Group');
                INSERT INTO storefront_daily VALUES (101,'2026-01-01','threads',0,'view',15);
                """)
                conn.commit()
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA wal_autocheckpoint=0")
                conn.execute("INSERT INTO offer_templates VALUES (2,102,'WAL only','RKO Group')")
                conn.commit()
                result = merge(source,target)
                self.assertEqual(result["client_requests_added"],1)
                with closing(sqlite3.connect(result["backup"])) as snapshot:
                    self.assertEqual(snapshot.execute("SELECT name FROM offer_templates WHERE id=2").fetchone()[0],"WAL only")
                oid,lid,status = conn.execute("SELECT offer_id,lead_id,status FROM client_requests WHERE request_id='a'").fetchone()
                self.assertNotEqual(oid,1)
                self.assertNotEqual(lid,1)
                self.assertEqual(status,"converted")
                self.assertEqual(conn.execute("SELECT published,source_url,client_url,rko_uuid FROM storefront_offers WHERE owner_id=101 AND offer_id=?",(oid,)).fetchone(),(0,"https://example.test/terms","https://example.test/customer","42257f58-a38d-4219-9bd6-efc8bee5e80a"))
                self.assertEqual(conn.execute("SELECT owner_id FROM leads WHERE id=?",(lid,)).fetchone()[0],101)
                self.assertEqual(conn.execute("SELECT count FROM storefront_daily WHERE event='click' AND offer_id=?",(oid,)).fetchone()[0],5)
                conn.execute("UPDATE client_requests SET display_name='Edited' WHERE request_id='a'")
                conn.commit()
                again=merge(source,target)
                self.assertEqual(again["client_requests_added"],0)
                self.assertEqual(again["analytics_buckets_restored"],0)
                self.assertEqual(conn.execute("SELECT display_name FROM client_requests WHERE request_id='a'").fetchone()[0],"Edited")
                self.assertEqual(conn.execute("SELECT count FROM storefront_daily WHERE event='view'").fetchone()[0],15)
                with self.assertRaises(ValueError):
                    merge(target,target)
