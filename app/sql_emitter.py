"""Генерация идемпотентного SQL из записей листа.

Нужен для локальной проверки схемы без psycopg и как аварийный способ залить
данные через psql. В проде используется repo.py (psycopg).
"""
from __future__ import annotations

from .validate import UnitRecord

_UNIT_COLUMNS = [
    "external_id", "building_id", "apartment_number", "section", "floor", "rooms",
    "area_total", "area_living", "area_kitchen", "area_rooms_raw", "area_balcony",
    "area_without_balcony", "decoration", "wc_separate", "wc_combined", "balconies",
    "loggias", "windows_view", "is_penthouse", "is_free_layout", "is_corner",
    "has_guest_wc", "is_opposite_lift", "redevelopment", "layout_type", "status",
    "description", "gift", "sale_type", "legacy_external_id",
    "entrance", "position_on_floor", "view_from_window", "balcony_type", "loggias_raw",
    "base_price", "base_price_per_sqm", "promo_text", "promo_percent", "benefit_amount",
    "mortgage_promo_text", "mortgage_promo_percent", "mortgage_allowed",
    "finish_surcharge_pre", "finish_surcharge_full",
    "finish_price_per_sqm_pre", "finish_price_per_sqm_full", "sale_type_raw",
]

_COMPARE_COLUMNS = [c for c in _UNIT_COLUMNS if c != "external_id"]


def lit(value: object) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    text = str(value).replace("'", "''")
    return f"'{text}'"


def unit_values(record: UnitRecord, building_id_sql: str, legacy_id: str | None) -> str:
    parts = []
    for column in _UNIT_COLUMNS:
        if column == "building_id":
            parts.append(building_id_sql)
        elif column == "legacy_external_id":
            parts.append(lit(legacy_id))
        else:
            parts.append(lit(getattr(record, column, None)))
    return ", ".join(parts)


def emit_prologue(mapping: dict) -> str:
    b = mapping["building"]
    jk = (
        "INSERT INTO cian.jk (cian_jk_id, name, city, address, developer) "
        f"VALUES ({lit(b['jk_cian_id'])}, {lit(b['jk_name'])}, {lit(b.get('city'))}, "
        f"{lit(b.get('jk_address'))}, {lit(b.get('developer'))}) "
        "ON CONFLICT (cian_jk_id) DO UPDATE SET name = EXCLUDED.name, "
        "address = EXCLUDED.address, updated_at = now();"
    )
    house = (
        "INSERT INTO cian.buildings (jk_id, cian_house_id, name, address, floors_count, "
        "material_type, ceiling_height, passenger_lifts, cargo_lifts, parking_type, "
        "completion_quarter, completion_year, is_complete, sales_phone) "
        "SELECT j.id, {house_id}, {name}, {addr}, {floors}, {material}, {ceil}, {pl}, {cl}, "
        "{parking}, {q}, {year}, {complete}, {phone} FROM cian.jk j WHERE j.cian_jk_id = {jk_id} "
        "ON CONFLICT (cian_house_id) DO UPDATE SET name = EXCLUDED.name, "
        "address = EXCLUDED.address, sales_phone = EXCLUDED.sales_phone, updated_at = now();"
    ).format(
        house_id=lit(b["house_cian_id"]),
        name=lit(b["house_name"]),
        addr=lit(b.get("address")),
        floors=lit(b.get("floors_count")),
        material=lit(b.get("material_type")),
        ceil=lit(b.get("ceiling_height")),
        pl=lit(b.get("passenger_lifts")),
        cl=lit(b.get("cargo_lifts")),
        parking=lit(b.get("parking_type")),
        q=lit(b.get("completion_quarter")),
        year=lit(b.get("completion_year")),
        complete=lit(bool(b.get("is_complete"))),
        phone=lit(b.get("sales_phone")),
        jk_id=lit(b["jk_cian_id"]),
    )
    return f"{jk}\n{house}\n"


def emit_unit(record: UnitRecord, mapping: dict, legacy_id: str | None) -> str:
    house_id = lit(mapping["building"]["house_cian_id"])
    values = unit_values(
        record,
        f"(SELECT id FROM cian.buildings WHERE cian_house_id = {house_id})",
        legacy_id,
    )
    columns = ", ".join(_UNIT_COLUMNS)
    updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in _COMPARE_COLUMNS)
    compare = "ROW({existing}) IS DISTINCT FROM ROW({excluded})".format(
        existing=", ".join(f"units.{c}" for c in _COMPARE_COLUMNS),
        excluded=", ".join(f"EXCLUDED.{c}" for c in _COMPARE_COLUMNS),
    )
    upsert = (
        f"INSERT INTO cian.units ({columns}) VALUES ({values}) "
        f"ON CONFLICT (external_id) DO UPDATE SET {updates} WHERE {compare};"
    )
    if not record.prices:
        return upsert

    price_rows = ", ".join(
        "({code}, {price}, {psm}, {is_base}, {discount})".format(
            code=lit(p.code),
            price=lit(p.price),
            psm=lit(p.price_per_sqm),
            is_base=lit(p.is_base),
            discount=lit(p.discount_percent),
        )
        for p in record.prices
    )
    codes = ", ".join(lit(p.code) for p in record.prices)
    return (
        upsert
        + f"""
WITH u AS (SELECT id FROM cian.units WHERE external_id = {lit(record.external_id)}),
d AS (
  DELETE FROM cian.unit_prices p USING u
  WHERE p.unit_id = u.id AND p.purchase_type_code NOT IN ({codes})
)
INSERT INTO cian.unit_prices (unit_id, purchase_type_code, price, price_per_sqm, is_base, discount_percent)
SELECT u.id, v.code, v.price, v.psm, v.is_base, v.discount
FROM u CROSS JOIN (VALUES {price_rows}) AS v(code, price, psm, is_base, discount)
ON CONFLICT (unit_id, purchase_type_code) DO UPDATE SET
  price = EXCLUDED.price,
  price_per_sqm = EXCLUDED.price_per_sqm,
  is_base = EXCLUDED.is_base,
  discount_percent = EXCLUDED.discount_percent,
  updated_at = now()
WHERE ROW(unit_prices.price, unit_prices.price_per_sqm, unit_prices.is_base, unit_prices.discount_percent)
      IS DISTINCT FROM ROW(EXCLUDED.price, EXCLUDED.price_per_sqm, EXCLUDED.is_base, EXCLUDED.discount_percent);"""
    )


def emit_script(records: list[tuple[UnitRecord, str | None]], mapping: dict, run_stats: dict) -> str:
    out = [
        "BEGIN;",
        emit_prologue(mapping),
        "INSERT INTO cian.sync_runs (source, finished_at, status, rows_read, rows_upserted, rows_skipped, rows_failed, triggered_by)",
        "VALUES ('price_sheet', now(), 'ok', {read}, 0, 0, {failed}, 'cli-sql');".format(**run_stats),
    ]
    for record, legacy_id in records:
        out.append(emit_unit(record, mapping, legacy_id))
    out.append(
        "UPDATE cian.sync_runs SET rows_upserted = {upserted} WHERE id = (SELECT max(id) FROM cian.sync_runs);".format(
            **run_stats
        )
    )
    out.append("COMMIT;")
    return "\n\n".join(out)
