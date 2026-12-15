"""
Слияние офферов, лидов и напоминаний из одной SQLite-базы в другую.

Использование:
    python -m app.merge_db ИСТОЧНИК.db ЦЕЛЬ.db

- Ничего не удаляет и не меняет существующие записи в ЦЕЛИ.
- Оффер считается дублем, если совпали владелец, название и площадка.
- Лид считается дублем, если совпали владелец, клиент, оффер и дата создания.
- Новые записи получают новые id, связи (оффер лида, лид напоминания) переписываются.
- Перед записью создаётся резервная копия ЦЕЛИ рядом с ней (*.backup.db).
"""
import shutil
import sqlite3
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
    backup = target.with_suffix(".backup.db")
    shutil.copy2(target, backup)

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
                defaults = {"public_title": "", "provider": "", "benefits_json": "[]", "conditions": "", "show_logo": 0}
                values += [card[name] if name in card.keys() and card[name] is not None else default
                           for name, default in defaults.items()]
                cur = dst.execute("""INSERT OR IGNORE INTO storefront_offers
                    (owner_id, offer_id, description, mode, published, public_title, provider, benefits_json, conditions, show_logo)
                    VALUES (?,?,?,?,0,?,?,?,?,?)""", values)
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
