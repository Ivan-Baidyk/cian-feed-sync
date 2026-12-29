"""Слой БД: идемпотентный upsert помещений, цен, журнал прогонов."""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict

from .validate import UnitRecord

_UNIT_FIELDS = [
    "apartment_number", "section", "floor", "rooms", "area_total", "area_living",
    "area_kitchen", "area_rooms_raw", "area_balcony", "area_without_balcony",
    "decoration", "wc_separate", "wc_combined", "balconies", "loggias",
    "windows_view", "is_penthouse", "is_free_layout", "is_corner", "has_guest_wc",
    "is_opposite_lift", "redevelopment", "layout_type", "status", "description",
    "gift", "sale_type",
    # полное покрытие листа «Прайс с индикаторами»
    "entrance", "position_on_floor", "view_from_window", "balcony_type", "loggias_raw",
    "base_price", "base_price_per_sqm", "promo_text", "promo_percent", "benefit_amount",
    "mortgage_promo_text", "mortgage_promo_percent", "mortgage_allowed",
    "finish_surcharge_pre", "finish_surcharge_full",
    "finish_price_per_sqm_pre", "finish_price_per_sqm_full", "sale_type_raw",
]


def row_hash(record: UnitRecord) -> str:
    payload = {field: getattr(record, field) for field in _UNIT_FIELDS}
    payload["prices"] = sorted(
        [{"code": p.code, "price": p.price, "psm": p.price_per_sqm} for p in record.prices],
        key=lambda item: item["code"],
    )
    payload["features"] = sorted(record.features)
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


class Repo:
    def __init__(self, dsn: str):
        self.dsn = dsn
        self.conn = None

    def __enter__(self) -> "Repo":
        import psycopg  # импорт внутри, чтобы CLI без БД работал без зависимости

        self.conn = psycopg.connect(self.dsn, autocommit=False)
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self.conn is None:
            return
        if exc_type is None:
            self.conn.commit()
        else:
            self.conn.rollback()
        self.conn.close()

    # --- служебное ---
    def try_lock(self) -> bool:
        row = self.conn.execute("SELECT pg_try_advisory_lock(hashtext('cian_sync'))").fetchone()
        return bool(row[0])

    def unlock(self) -> None:
        self.conn.execute("SELECT pg_advisory_unlock(hashtext('cian_sync'))")

    def start_run(self, source: str, triggered_by: str) -> int:
        row = self.conn.execute(
            "INSERT INTO cian.sync_runs (source, triggered_by) VALUES (%s, %s) RETURNING id",
            (source, triggered_by),
        ).fetchone()
        return row[0]

    def finish_run(self, run_id: int, status: str, read: int, upserted: int, skipped: int, failed: int, error: str | None = None) -> None:
        self.conn.execute(
            """UPDATE cian.sync_runs
               SET finished_at = now(), status = %s, rows_read = %s, rows_upserted = %s,
                   rows_skipped = %s, rows_failed = %s, error = %s
               WHERE id = %s""",
            (status, read, upserted, skipped, failed, error, run_id),
        )

    def log_error(self, run_id: int, sheet_row: int, external_id: str | None, message: str) -> None:
        self.conn.execute(
            "INSERT INTO cian.sync_row_errors (run_id, sheet_row, external_id, message) VALUES (%s, %s, %s, %s)",
            (run_id, sheet_row, external_id, message),
        )

    def touch_state(self, source: str, spreadsheet_id: str, sheet_name: str, content_hash: str) -> None:
        self.conn.execute(
            """INSERT INTO cian.sync_state (source, spreadsheet_id, sheet_name, last_content_hash, last_run_at, last_ok_at)
               VALUES (%s, %s, %s, %s, now(), now())
               ON CONFLICT (source) DO UPDATE
               SET spreadsheet_id = EXCLUDED.spreadsheet_id, sheet_name = EXCLUDED.sheet_name,
                   last_content_hash = EXCLUDED.last_content_hash, last_run_at = now(), last_ok_at = now()""",
            (source, spreadsheet_id, sheet_name, content_hash),
        )

    # --- данные ---
    def ensure_building(self, mapping: dict) -> int:
        b = mapping["building"]
        self.conn.execute(
            """INSERT INTO cian.jk (cian_jk_id, name, city, address, developer)
               VALUES (%s, %s, %s, %s, %s)
               ON CONFLICT (cian_jk_id) DO UPDATE
               SET name = EXCLUDED.name, address = EXCLUDED.address, updated_at = now()""",
            (b["jk_cian_id"], b["jk_name"], b.get("city"), b.get("jk_address"), b.get("developer")),
        )
        row = self.conn.execute(
            """INSERT INTO cian.buildings (jk_id, cian_house_id, name, address, floors_count, material_type,
                                           ceiling_height, passenger_lifts, cargo_lifts, parking_type,
                                           completion_quarter, completion_year, is_complete, sales_phone)
               SELECT j.id, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
               FROM cian.jk j WHERE j.cian_jk_id = %s
               ON CONFLICT (cian_house_id) DO UPDATE
               SET name = EXCLUDED.name, address = EXCLUDED.address, sales_phone = EXCLUDED.sales_phone, updated_at = now()
               RETURNING id""",
            (
                b["house_cian_id"], b["house_name"], b.get("address"), b.get("floors_count"),
                b.get("material_type"), b.get("ceiling_height"), b.get("passenger_lifts"),
                b.get("cargo_lifts"), b.get("parking_type"), b.get("completion_quarter"),
                b.get("completion_year"), bool(b.get("is_complete")), b.get("sales_phone"),
                b["jk_cian_id"],
            ),
        ).fetchone()
        return row[0]

    def update_building(self, building_id: int, data: dict) -> None:
        """Обновить параметры ЖК/дома из колонок листа (название, этажность, лифты, срок сдачи и т.п.)."""
        if not data:
            return
        jk_fields, building_fields = [], []
        jk_values, building_values = [], []
        if data.get("jk_name"):
            jk_fields.append("name = %s")
            jk_values.append(data["jk_name"])
        if data.get("address"):
            jk_fields.append("address = %s")
            jk_values.append(data["address"])
        if jk_fields:
            jk_values.append(building_id)
            self.conn.execute(
                f"UPDATE cian.jk SET {', '.join(jk_fields)}, updated_at = now() "
                "WHERE id = (SELECT jk_id FROM cian.buildings WHERE id = %s)",
                jk_values,
            )

        mapping = {
            "house_name": "name",
            "address": "address",
            "floors_count": "floors_count",
            "passenger_lifts": "passenger_lifts",
            "cargo_lifts": "cargo_lifts",
            "completion_quarter": "completion_quarter",
            "completion_year": "completion_year",
            "building_state": "building_state",
            "is_complete": "is_complete",
            "parking_type": "parking_type",
            "material_type": "material_type",
        }
        for source_key, column in mapping.items():
            if source_key in data:
                building_fields.append(f"{column} = %s")
                building_values.append(data[source_key])
        if building_fields:
            building_values.append(building_id)
            self.conn.execute(
                f"UPDATE cian.buildings SET {', '.join(building_fields)}, updated_at = now() WHERE id = %s",
                building_values,
            )

    def replace_features(self, unit_id: int, features: list[tuple[str, str]]) -> None:
        """Синхронизировать особенности квартиры (код, название)."""
        self.conn.execute("DELETE FROM cian.unit_features WHERE unit_id = %s", (unit_id,))
        for code, title in features:
            self.conn.execute(
                "INSERT INTO cian.features (code, title) VALUES (%s, %s) "
                "ON CONFLICT (code) DO UPDATE SET title = EXCLUDED.title",
                (code, title),
            )
            self.conn.execute(
                "INSERT INTO cian.unit_features (unit_id, feature_code) VALUES (%s, %s) "
                "ON CONFLICT DO NOTHING",
                (unit_id, code),
            )

    def existing_external_ids(self) -> dict[str, str]:
        """Текущие external_id квартир из БД: страховка от устаревшего legacy_map."""
        rows = self.conn.execute(
            "SELECT apartment_number, external_id FROM cian.units WHERE object_kind = 'flat'"
        ).fetchall()
        return {str(row[0]): str(row[1]) for row in rows if row[0] is not None and row[1]}

    def get_state(self, external_id: str) -> tuple[int, str | None] | None:
        row = self.conn.execute(
            """SELECT u.id, m.row_hash FROM cian.units u
               LEFT JOIN cian.sheet_row_map m ON m.unit_id = u.id
               WHERE u.external_id = %s""",
            (external_id,),
        ).fetchone()
        return (row[0], row[1]) if row else None

    def upsert_unit(self, record: UnitRecord, building_id: int, legacy_id: str | None) -> int:
        columns = ["external_id", "building_id"] + _UNIT_FIELDS
        values = [record.external_id, building_id] + [getattr(record, field) for field in _UNIT_FIELDS]
        updates = ", ".join(f"{field} = EXCLUDED.{field}" for field in _UNIT_FIELDS)
        placeholders = ", ".join(["%s"] * len(columns))
        row = self.conn.execute(
            f"""INSERT INTO cian.units ({', '.join(columns)}) VALUES ({placeholders})
                ON CONFLICT (external_id) DO UPDATE SET {updates}, updated_at = now()
                RETURNING id""",
            values,
        ).fetchone()
        return row[0]

    def replace_prices(self, unit_id: int, record: UnitRecord) -> None:
        codes = [p.code for p in record.prices]
        self.conn.execute(
            "DELETE FROM cian.unit_prices WHERE unit_id = %s AND purchase_type_code <> ALL(%s)",
            (unit_id, codes),
        )
        for price in record.prices:
            self.conn.execute(
                """INSERT INTO cian.unit_prices (unit_id, purchase_type_code, price, price_per_sqm, is_base, discount_percent)
                   VALUES (%s, %s, %s, %s, %s, %s)
                   ON CONFLICT (unit_id, purchase_type_code) DO UPDATE
                   SET price = EXCLUDED.price, price_per_sqm = EXCLUDED.price_per_sqm,
                       is_base = EXCLUDED.is_base, discount_percent = EXCLUDED.discount_percent, updated_at = now()""",
                (unit_id, price.code, price.price, price.price_per_sqm, price.is_base, price.discount_percent),
            )

    def save_row_map(self, unit_id: int, sheet_row: int, digest: str, run_id: int) -> None:
        self.conn.execute(
            """INSERT INTO cian.sheet_row_map (unit_id, sheet_row, row_hash, last_seen_run_id)
               VALUES (%s, %s, %s, %s)
               ON CONFLICT (unit_id) DO UPDATE
               SET sheet_row = EXCLUDED.sheet_row, row_hash = EXCLUDED.row_hash,
                   last_seen_run_id = EXCLUDED.last_seen_run_id, last_seen_at = now()""",
            (unit_id, sheet_row, digest, run_id),
        )
