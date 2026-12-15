"""Преобразование строки листа в запись для БД + валидация."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from . import normalize as nz


@dataclass
class Price:
    code: str
    price: float
    is_base: bool = False
    price_per_sqm: float | None = None
    discount_percent: float | None = None


@dataclass
class UnitRecord:
    external_id: str
    apartment_number: str
    section: str | None
    floor: int
    rooms: int
    area_total: float
    area_living: float | None = None
    area_kitchen: float | None = None
    area_rooms_raw: str | None = None
    area_balcony: float | None = None
    area_without_balcony: float | None = None
    decoration: str | None = None
    wc_separate: int = 0
    wc_combined: int = 0
    balconies: int = 0
    loggias: int = 0
    windows_view: str | None = None
    is_penthouse: bool = False
    is_free_layout: bool = False
    is_corner: bool = False
    has_guest_wc: bool = False
    is_opposite_lift: bool = False
    redevelopment: str | None = None
    layout_type: str | None = None
    status: str = "free"
    description: str | None = None
    gift: str | None = None
    sale_type: str | None = None
    # --- доп. поля листа «Прайс с индикаторами» ---
    entrance: str | None = None
    position_on_floor: str | None = None
    view_from_window: str | None = None
    balcony_type: str | None = None
    loggias_raw: str | None = None
    base_price: float | None = None
    base_price_per_sqm: float | None = None
    promo_text: str | None = None
    promo_percent: float | None = None
    benefit_amount: float | None = None
    mortgage_promo_text: str | None = None
    mortgage_promo_percent: float | None = None
    mortgage_allowed: bool = False
    finish_surcharge_pre: float | None = None
    finish_surcharge_full: float | None = None
    finish_price_per_sqm_pre: float | None = None
    finish_price_per_sqm_full: float | None = None
    sale_type_raw: str | None = None
    features: list[tuple[str, str]] = field(default_factory=list)
    prices: list[Price] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


_CONVERTERS = {
    "str": nz.clean_text,
    "int": nz.parse_int,
    "decimal": nz.parse_decimal,
    "money": nz.parse_money,
    "flag": nz.parse_flag,
    "presence": lambda value: bool(nz.clean_text(value)),
}

_STATUSES = {"free", "booked", "sold", "second_phase", "archive"}
_DECORATIONS = {"none", "prefinish", "finish", "designer"}
_SALE_TYPES = {"dupt", "dzhsk", "free", "fz214", "investment", "pdkp"}


def build_external_id(apartment_number: str, mapping: dict, legacy: dict[str, str]) -> str:
    legacy_id = legacy.get(apartment_number)
    if legacy_id:
        return legacy_id
    cfg = mapping.get("external_id", {})
    prefix = cfg.get("prefix", "UNIT-")
    pad = int(cfg.get("pad", 4))
    digits = "".join(ch for ch in apartment_number if ch.isdigit())
    tail = digits.zfill(pad) if digits else apartment_number
    return f"{prefix}{tail}"


def parse_features(raw: Any) -> list[tuple[str, str]]:
    """«code,Название;code,Название» -> [(code, title), …]."""
    text = nz.clean_text(raw)
    if not text:
        return []
    result: list[tuple[str, str]] = []
    for chunk in text.split(";"):
        parts = chunk.split(",", 1)
        code = parts[0].strip()
        title = parts[1].strip() if len(parts) > 1 else code
        if code:
            result.append((code, title))
    return result


def build_record(row: dict[str, Any], mapping: dict, legacy: dict[str, str]) -> tuple[UnitRecord | None, list[str]]:
    errors: list[str] = []
    values: dict[str, Any] = {}

    for col in mapping["columns"]:
        header = col["header"]
        raw = row.get(header)
        converter = _CONVERTERS[col.get("type", "str")]
        value = converter(raw)
        if col.get("type") == "str":
            value = nz.mapped(value, col.get("map"))
        if value in (None, "") and col.get("required"):
            errors.append(f"{header}: пустое обязательное поле")
        values[col["field"]] = value

    apartment = values.get("apartment_number")
    if not apartment:
        return None, errors or ["Квартира №: пустое значение"]

    features_header = mapping.get("features", {}).get("header")
    features = parse_features(row.get(features_header)) if features_header else []

    record = UnitRecord(
        external_id=build_external_id(str(apartment), mapping, legacy),
        apartment_number=str(apartment),
        section=values.get("section"),
        floor=values.get("floor") or 0,
        rooms=values.get("rooms") if values.get("rooms") is not None else 0,
        area_total=values.get("area_total") or 0.0,
        area_living=values.get("area_living"),
        area_kitchen=values.get("area_kitchen"),
        area_rooms_raw=values.get("area_rooms_raw"),
        area_balcony=values.get("area_balcony"),
        area_without_balcony=values.get("area_without_balcony"),
        decoration=values.get("decoration"),
        wc_separate=values.get("wc_separate") or 0,
        wc_combined=values.get("wc_combined") or 0,
        balconies=values.get("balconies") or 0,
        loggias=values.get("loggias") or 0,
        windows_view=values.get("windows_view"),
        is_penthouse=bool(values.get("is_penthouse")),
        is_free_layout=bool(values.get("is_free_layout")),
        is_corner=bool(values.get("is_corner")),
        has_guest_wc=bool(values.get("has_guest_wc")),
        is_opposite_lift=bool(values.get("is_opposite_lift")),
        redevelopment=values.get("redevelopment"),
        layout_type=values.get("layout_type"),
        status=values.get("status") or "free",
        description=values.get("description"),
        gift=values.get("gift"),
        entrance=values.get("entrance"),
        position_on_floor=values.get("position_on_floor"),
        view_from_window=values.get("view_from_window"),
        balcony_type=values.get("balcony_type"),
        loggias_raw=values.get("loggias_raw"),
        base_price=values.get("base_price"),
        base_price_per_sqm=values.get("base_price_per_sqm"),
        promo_text=values.get("promo_text"),
        promo_percent=values.get("promo_percent"),
        benefit_amount=values.get("benefit_amount"),
        mortgage_promo_text=values.get("mortgage_promo_text"),
        mortgage_promo_percent=values.get("mortgage_promo_percent"),
        mortgage_allowed=bool(values.get("mortgage_allowed")),
        finish_surcharge_pre=values.get("finish_surcharge_pre"),
        finish_surcharge_full=values.get("finish_surcharge_full"),
        finish_price_per_sqm_pre=values.get("finish_price_per_sqm_pre"),
        finish_price_per_sqm_full=values.get("finish_price_per_sqm_full"),
        sale_type_raw=values.get("sale_type_raw"),
        features=features,
    )

    # --- тип продажи: сырое значение храним всегда, маппим только известные ---
    raw_sale = (record.sale_type_raw or "").strip()
    if raw_sale.lower() in _SALE_TYPES:
        record.sale_type = raw_sale.lower()
    else:
        record.sale_type = None
        if raw_sale:
            record.warnings.append(
                f"Тип продажи «{raw_sale}» не маппится в SaleType Циан — sale_type NULL, sale_type_raw сохранён"
            )

    # --- бизнес-проверки ---
    if not (0 <= record.rooms <= 7):
        errors.append(f"Комнат: {record.rooms} вне диапазона 0..7")
    if not (-2 <= record.floor <= 200):
        errors.append(f"Этаж: {record.floor} вне диапазона -2..200")
    if not (1 <= record.area_total <= 1000):
        errors.append(f"Площадь: {record.area_total} вне диапазона 1..1000")
    if record.status not in _STATUSES:
        errors.append(f"Статус: неизвестное значение после маппинга «{record.status}»")
    if record.decoration and record.decoration not in _DECORATIONS:
        errors.append(f"Отделка: неизвестное значение «{record.decoration}»")
    if record.area_living and record.area_kitchen and record.area_total + 0.05 < record.area_living + record.area_kitchen:
        record.warnings.append(
            f"Площади: жилая {record.area_living} + кухня {record.area_kitchen} > общая {record.area_total}; "
            "Циан скорректирует при публикации"
        )
    if record.description:
        if len(record.description) < 15:
            errors.append("Описание: короче 15 символов")
        elif len(record.description) > 3000:
            record.warnings.append(
                f"Описание: {len(record.description)} символов, при сборке фида будет обрезано до 3000"
            )

    # --- цены ---
    base_price: float | None = None
    for spec in mapping.get("prices", []):
        header = spec["header"]
        price = nz.parse_money(row.get(header))
        if price is None and spec.get("fallback_header"):
            price = nz.parse_money(row.get(spec["fallback_header"]))
        if price is None or price <= 0:
            if spec.get("is_base"):
                errors.append(f"Цена: не найдена базовая цена «{header}»")
            continue
        per_sqm = None
        if spec.get("per_sqm_header"):
            per_sqm = nz.parse_money(row.get(spec["per_sqm_header"]))
        if per_sqm is None and record.area_total:
            per_sqm = round(price / record.area_total, 2)
        if spec.get("is_base"):
            base_price = price
        record.prices.append(
            Price(code=spec["code"], price=price, is_base=bool(spec.get("is_base")), price_per_sqm=per_sqm)
        )

    raw_base = nz.parse_money(row.get("Стоимость"))
    for price in record.prices:
        if price.is_base and raw_base and raw_base > 0:
            price.discount_percent = round(max(0.0, (1 - price.price / raw_base) * 100), 2)

    return record, errors


_COMPLETION_RE = re.compile(r"(\d)\s*кв\.?\s*(\d{4})", re.IGNORECASE)


def extract_building(row: dict[str, Any], mapping: dict) -> dict[str, Any]:
    """Параметры дома из колонок листа (они одинаковы для всех квартир листа)."""
    cfg = mapping.get("building_columns")
    if not cfg:
        return {}
    result: dict[str, Any] = {}

    def text(key: str) -> str | None:
        header = cfg.get(key)
        return nz.clean_text(row.get(header)) if header else None

    result["jk_name"] = text("jk_name")
    result["address"] = text("address")
    result["house_name"] = text("house_name")

    floors = nz.parse_int(text("floors_count"))
    if floors is not None:
        result["floors_count"] = floors
    pl = nz.parse_int(text("passenger_lifts"))
    if pl is not None:
        result["passenger_lifts"] = pl
    cl = nz.parse_int(text("cargo_lifts"))
    if cl is not None:
        result["cargo_lifts"] = cl

    completion = text("completion")
    if completion:
        match = _COMPLETION_RE.search(completion)
        if match:
            result["completion_quarter"] = int(match.group(1))
            result["completion_year"] = int(match.group(2))

    state = text("building_state")
    if state:
        result["building_state"] = state
        result["is_complete"] = "сдан" in state.lower()

    parking_raw = nz.mapped(text("parking"), cfg.get("parking_map"))
    if parking_raw:
        result["parking_type"] = parking_raw
    material_raw = nz.mapped(text("material"), cfg.get("material_map"))
    if material_raw:
        result["material_type"] = material_raw

    return {k: v for k, v in result.items() if v is not None}
