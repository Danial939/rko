"""
Слияние офферов, лидов, напоминаний, обращений и агрегированной аналитики из одной SQLite-базы в другую.

Использование:
    python -m app.merge_db ИСТОЧНИК.db ЦЕЛЬ.db

- Не удаляет и не перезаписывает существующие записи CRM; счётчики аналитики объединяются по максимуму.
- Оффер считается дублем, если совпали владелец, название и площадка.
- Лид считается дублем, если совпали владелец, клиент, оффер и дата создания.
- Новые записи получают новые id, связи (оффер лида, лид напоминания) переписываются.
- Перед записью создаётся резервная копия ЦЕЛИ рядом с ней (*.backup.db).
"""
import sqlite3
from contextlib import closing
import sys
from pathlib import Path

# Должно совпадать с app/database.py
PLATFORM_RENAME = {"RKP Group": "RKO Group"}
STATUS_MAP = {"Выполнил": "Завершен", "Выполнил ЦД": "Завершен", "Архив": "Завершен", "Получил (без ЦД)": "Ожидание выплаты", "Идёт в банк": "Ожидание выплаты", "Ждёт курьера": "В работе"}


def columns(conn, table):
    return [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]


def copy_row(src, dst, table, row, overrides):
    # Копируем только колонки, которые есть в обеих базах (старая и новая схема совместимы)
    target_cols = set(columns(dst, table))
    cols = [c for c in columns(src, table) if c != "id" and c in target_cols]
    values = [overrides.get(c, row[c]) for c in cols]
    placeholders = ",".join("?" * len(cols))
    cur = dst.execute(
        f"INSERT INTO {table} ({','.join(cols)}) VALUES ({placeholders})", values
    )
    return cur.lastrowid


def merge(source_path: str, target_path: str) -> dict:
    target = Path(target_path)
    source = Path(source_path)
    if not source.is_file() or not target.is_file() or source.samefile(target):
        raise ValueError("Нужны две разные существующие базы SQLite")
    backup = target.with_suffix(".backup.db")
    if backup.exists() and (backup.samefile(source) or backup.samefile(target)):
        raise ValueError("Путь резервной копии совпадает с исходной или целевой базой")
    # SQLite backup includes committed WAL data, unlike a raw file copy.
    with closing(sqlite3.connect(target_path)) as original, closing(sqlite3.connect(backup)) as snapshot:
        original.backup(snapshot)
    src = sqlite3.connect(source_path)
    src.row_factory = sqlite3.Row
    dst = sqlite3.connect(target_path)
    dst.row_factory = sqlite3.Row
    stats = {"offers_added": 0, "offers_matched": 0, "leads_added": 0, "leads_matched": 0, "reminders_added": 0}

    try:
        offer_map = {}
        for o in src.execute("SELECT * FROM offer_templates"):
            plat = PLATFORM_RENAME.get(o["platform"], o["platform"])
            found = dst.execute(
                "SELECT id FROM offer_templates WHERE owner_id=? AND name=? AND platform=?",
                (o["owner_id"], o["name"], plat),
            ).fetchone()
            if found:
                offer_map[o["id"]] = found["id"]
                stats["offers_matched"] += 1
            else:
                offer_map[o["id"]] = copy_row(src, dst, "offer_templates", o, {"platform": plat})
                stats["offers_added"] += 1

        # Restore imported RKO UUIDs using the remapped local offer IDs.
        # Older backups have no mapping table and remain compatible.
        if columns(src, "rko_imports"):
            dst.execute("CREATE TABLE IF NOT EXISTS rko_imports (owner_id INTEGER NOT NULL, external_uuid VARCHAR(36) NOT NULL, offer_id INTEGER NOT NULL, PRIMARY KEY (owner_id, external_uuid))")
            stats["rko_imports_added"] = 0
            for mapping in src.execute("SELECT owner_id, external_uuid, offer_id FROM rko_imports"):
                new_offer = offer_map.get(mapping["offer_id"])
                if new_offer is None:
                    continue
                owner = dst.execute("SELECT owner_id FROM offer_templates WHERE id=?", (new_offer,)).fetchone()
                if not owner or owner["owner_id"] != mapping["owner_id"]:
                    continue
                cur = dst.execute("INSERT OR IGNORE INTO rko_imports (owner_id, external_uuid, offer_id) VALUES (?,?,?)", (mapping["owner_id"], mapping["external_uuid"], new_offer))
                stats["rko_imports_added"] += cur.rowcount

        # Restore storefront settings for remapped offers, never republish automatically.
        if columns(src, "storefront_offers"):
            dst.execute("""CREATE TABLE IF NOT EXISTS storefront_offers (
                owner_id BIGINT NOT NULL, offer_id INTEGER NOT NULL,
                description TEXT NOT NULL, mode VARCHAR(12) NOT NULL,
                published BOOLEAN NOT NULL DEFAULT FALSE,
                PRIMARY KEY (owner_id, offer_id))""")
            public_columns = {
                "public_title": "TEXT NOT NULL DEFAULT ''",
                "provider": "TEXT NOT NULL DEFAULT ''",
                "benefits_json": "TEXT NOT NULL DEFAULT '[]'",
                "conditions": "TEXT NOT NULL DEFAULT ''",
                "show_logo": "BOOLEAN NOT NULL DEFAULT FALSE",
                "source_url": "TEXT NOT NULL DEFAULT ''",
                "source_checked": "TEXT NOT NULL DEFAULT ''",
                "client_url": "TEXT NOT NULL DEFAULT ''",
                "rko_uuid": "TEXT NOT NULL DEFAULT ''",
                "public_logo_data": "TEXT NOT NULL DEFAULT ''",
                "loan_check_json": "TEXT NOT NULL DEFAULT '{}'",
            }
            existing = set(columns(dst, "storefront_offers"))
            for name, definition in public_columns.items():
                if name not in existing:
                    dst.execute(f"ALTER TABLE storefront_offers ADD COLUMN {name} {definition}")
            stats["storefront_cards_added"] = 0
            for card in src.execute("SELECT * FROM storefront_offers"):
                new_offer = offer_map.get(card["offer_id"])
                if new_offer is None or card["mode"] not in ("direct", "assisted"):
                    continue
                owner = dst.execute("SELECT owner_id FROM offer_templates WHERE id=?", (new_offer,)).fetchone()
                if not owner or owner["owner_id"] != card["owner_id"]:
                    continue
                values = [card["owner_id"], new_offer, card["description"], card["mode"]]
                defaults = {"public_title": "", "provider": "", "benefits_json": "[]", "conditions": "", "show_logo": 0,
                            "source_url":"", "source_checked":"", "client_url":"", "rko_uuid":"", "public_logo_data":"", "loan_check_json":"{}"}
                values += [card[name] if name in card.keys() and card[name] is not None else default
                           for name, default in defaults.items()]
                cur = dst.execute("""INSERT OR IGNORE INTO storefront_offers
                    (owner_id, offer_id, description, mode, published, public_title, provider, benefits_json, conditions, show_logo, source_url, source_checked, client_url, rko_uuid, public_logo_data, loan_check_json)
                    VALUES (?,?,?,?,0,?,?,?,?,?,?,?,?,?,?,?)""", values)
                stats["storefront_cards_added"] += cur.rowcount

        lead_map = {}
        for l in src.execute("SELECT * FROM leads"):
            found = dst.execute(
                "SELECT id FROM leads WHERE owner_id=? AND full_name=? AND offer=? AND created_at=?",
                (l["owner_id"], l["full_name"], l["offer"], l["created_at"]),
            ).fetchone()
            if found:
                lead_map[l["id"]] = found["id"]
                stats["leads_matched"] += 1
            else:
                new_offer = offer_map.get(l["offer_id"]) if l["offer_id"] else None
                new_status = STATUS_MAP.get(l["status"], l["status"])
                new_platform = PLATFORM_RENAME.get(l["platform"], l["platform"])
                lead_map[l["id"]] = copy_row(src, dst, "leads", l, {"offer_id": new_offer, "status": new_status, "platform": new_platform})
                stats["leads_added"] += 1

        for r in src.execute("SELECT * FROM reminders"):
            new_lead = lead_map.get(r["lead_id"])
            if not new_lead:
                continue
            exists = dst.execute(
                "SELECT 1 FROM reminders WHERE lead_id=? AND message=? AND remind_at=?",
                (new_lead, r["message"], r["remind_at"]),
            ).fetchone()
            if not exists:
                copy_row(src, dst, "reminders", r, {"lead_id": new_lead})
                stats["reminders_added"] += 1

        # Restore requests only after both offer and lead IDs have been remapped.
        if columns(src, "client_requests"):
            dst.execute("""CREATE TABLE IF NOT EXISTS client_requests (
                request_id VARCHAR(128) PRIMARY KEY, owner_id BIGINT NOT NULL,
                telegram_id BIGINT NOT NULL, username VARCHAR(80), display_name VARCHAR(200),
                source VARCHAR(64), interest VARCHAR(40), offer_id INTEGER,
                product_name VARCHAR(250) NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                status VARCHAR(20) NOT NULL DEFAULT 'new', lead_id INTEGER, handled_at TIMESTAMP)""")
            have = set(columns(dst, "client_requests"))
            for name, definition in {"status": "VARCHAR(20) NOT NULL DEFAULT 'new'",
                                     "lead_id": "INTEGER", "handled_at": "TIMESTAMP"}.items():
                if name not in have:
                    dst.execute(f"ALTER TABLE client_requests ADD COLUMN {name} {definition}")
            dst.execute("CREATE INDEX IF NOT EXISTS ix_client_requests_owner_date ON client_requests (owner_id, created_at)")
            stats["client_requests_added"] = 0
            for request in src.execute("SELECT * FROM client_requests"):
                owner = request["owner_id"]
                oid = offer_map.get(request["offer_id"])
                if oid is not None and not dst.execute("SELECT 1 FROM offer_templates WHERE id=? AND owner_id=?", (oid, owner)).fetchone():
                    oid = None
                lid = lead_map.get(request["lead_id"]) if "lead_id" in request.keys() else None
                if lid is not None and not dst.execute("SELECT 1 FROM leads WHERE id=? AND owner_id=?", (lid, owner)).fetchone():
                    lid = None
                status = request["status"] if "status" in request.keys() else "new"
                if status not in ("new", "contacted", "closed", "converted"):
                    status = "new"
                status = "converted" if lid is not None else ("contacted" if status == "converted" else status)
                cur = dst.execute("""INSERT OR IGNORE INTO client_requests
                    (request_id, owner_id, telegram_id, username, display_name, source, interest,
                     offer_id, product_name, created_at, status, lead_id, handled_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (request["request_id"], owner, request["telegram_id"], request["username"],
                     request["display_name"], request["source"], request["interest"], oid,
                     request["product_name"], request["created_at"], status, lid,
                     request["handled_at"] if "handled_at" in request.keys() else None))
                stats["client_requests_added"] += cur.rowcount

        # Restore anonymous click correlations only for owner-matched remapped leads.
        if columns(src, "storefront_clicks"):
            dst.execute("""CREATE TABLE IF NOT EXISTS storefront_clicks (
                owner_id BIGINT NOT NULL, offer_id INTEGER NOT NULL, click_id TEXT NOT NULL,
                lead_id INTEGER, source TEXT NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY(owner_id,offer_id,click_id))""")
            for row in src.execute("SELECT * FROM storefront_clicks"):
                owner, oid, lid = row["owner_id"], offer_map.get(row["offer_id"]), lead_map.get(row["lead_id"])
                if oid is None or lid is None or not dst.execute("SELECT 1 FROM leads WHERE id=? AND owner_id=? AND offer_id=?", (lid,owner,oid)).fetchone():
                    continue
                dst.execute("""INSERT OR IGNORE INTO storefront_clicks
                    (owner_id,offer_id,click_id,lead_id,source,created_at) VALUES (?,?,?,?,?,?)""",
                    (owner,oid,row["click_id"],lid,row["source"],row["created_at"]))
        # Postback credentials are deployment-specific and are not imported from a separate database.
        # Backup snapshots can overlap: use the maximum daily bucket, not a sum.
        # This preserves historical counts without inflating them on repeated merges.
        if columns(src, "storefront_daily"):
            dst.execute("""CREATE TABLE IF NOT EXISTS storefront_daily (
                owner_id BIGINT NOT NULL, day TEXT NOT NULL, source TEXT NOT NULL,
                offer_id INTEGER NOT NULL, event TEXT NOT NULL, count INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (owner_id, day, source, offer_id, event))""")
            stats["analytics_buckets_restored"] = 0
            for row in src.execute("SELECT * FROM storefront_daily"):
                owner, event = row["owner_id"], row["event"]
                if event == "view":
                    oid = 0
                elif event == "click":
                    oid = offer_map.get(row["offer_id"])
                    if oid is None or not dst.execute("SELECT 1 FROM offer_templates WHERE id=? AND owner_id=?", (oid, owner)).fetchone():
                        continue
                else:
                    continue
                if row["count"] < 0:
                    continue
                cur = dst.execute("""INSERT INTO storefront_daily
                    (owner_id,day,source,offer_id,event,count) VALUES (?,?,?,?,?,?)
                    ON CONFLICT(owner_id,day,source,offer_id,event) DO UPDATE SET count=excluded.count
                    WHERE excluded.count > storefront_daily.count""",
                    (owner,row["day"],row["source"],oid,event,row["count"]))
                stats["analytics_buckets_restored"] += cur.rowcount

        dst.commit()
    except Exception:
        dst.rollback()
        raise
    finally:
        src.close()
        dst.close()
    stats["backup"] = str(backup)
    return stats


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(__doc__)
        sys.exit(1)
    for key, value in merge(sys.argv[1], sys.argv[2]).items():
        print(f"{key}: {value}")
