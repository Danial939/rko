"""Create consistent SQLite snapshots without stopping the running application."""
import sqlite3
from contextlib import closing
from pathlib import Path


def snapshot_sqlite(source: str, destination: str) -> None:
    source_path = Path(source).resolve()
    destination_path = Path(destination).resolve()
    if source_path == destination_path:
        raise ValueError("Backup destination must differ from source")
    with closing(sqlite3.connect(source_path.as_uri() + "?mode=ro", uri=True, timeout=15)) as src:
        with closing(sqlite3.connect(destination_path, timeout=15)) as dst:
            src.backup(dst, pages=128, sleep=0.05)
            if dst.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise RuntimeError("SQLite backup integrity check failed")
