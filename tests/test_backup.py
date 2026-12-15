import sqlite3
import tempfile
import unittest
from pathlib import Path
from contextlib import closing
from app.backup import snapshot_sqlite


class BackupTests(unittest.TestCase):
    def test_backup_copies_committed_wal_data(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.db"
            destination = Path(folder) / "backup.db"
            with closing(sqlite3.connect(source)) as conn:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("CREATE TABLE example (value TEXT)")
                conn.execute("INSERT INTO example VALUES ('synthetic record')")
                conn.commit()
                snapshot_sqlite(str(source), str(destination))
                with closing(sqlite3.connect(destination)) as copy:
                    self.assertEqual(copy.execute("SELECT value FROM example").fetchone(), ("synthetic record",))
                    self.assertEqual(copy.execute("PRAGMA integrity_check").fetchone(), ("ok",))
                with self.assertRaises(ValueError):
                    snapshot_sqlite(str(source), str(source))
