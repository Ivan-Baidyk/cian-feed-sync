"""Сборка XML-фида Циан (newBuildingFlatSale) из Postgres.

Фид — полный снимок объектов со статусами free/booked. Сборка запускается после
синхронизации таблицы и может вызываться вручную. Файл пишется атомарно; при
ошибке предыдущий валидный файл не перезаписывается.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import tempfile
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from xml.etree import ElementTree as ET

from .media_store import local_image_path, public_image_url

log = logging.getLogger("cian-feed")

CATEGORY = "newBuildingFlatSale"
FEED_VERSION = "2"
SALE_TYPES = {"dupt", "dzhsk", "free", "fz214", "investment", "pdkp"}
BOOKING_STATUSES = {"free", "booked"}
RASTER_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif"}
DEFAULT_VIDEO_HOSTS = ("vk.com", "vkvideo.ru", "rutube.ru")

DECORATION_MAP = {
    "none": "without",
    "without": "without",
    "без отделки": "without",
    "rough": "rough",
    "черновая": "rough",
    "prefinish": "preFine",
    "pre_fine": "preFine",
    "предчистовая": "preFine",
    "finish": "fine",
    "чистовая": "fine",
    "finewithfurniture": "fineWithFurniture",
    "чистовая с мебелью": "fineWithFurniture",
    "turnkey": "turnkey",
    "под ключ": "turnkey",
    "unknown": "unknown",
    "неизвестна": "unknown",
}

WINDOWS_VIEW_MAP = {
    "street": "street",
    "yard": "yard",
    "yardandstreet": "yardAndStreet",
    "на улицу": "street",
    "во двор": "yard",
    "на улицу и двор": "yardAndStreet",
}

MATERIAL_MAP = {
    "brick": "brick",
    "кирпичный": "brick",
    "monolith": "monolith",
    "монолитный": "monolith",
    "монолитно-кирпичный": "monolith",
    "panel": "panel",
    "панельный": "panel",
}

PARKING_MAP = {
    "ground": "ground",
    "наземная": "ground",
    "multilevel": "multilevel",
    "многоуровневая": "multilevel",
    "open": "open",
    "открытая": "open",
    "roof": "roof",
    "на крыше": "roof",
    "underground": "underground",
    "подземная": "underground",
}

QUARTER_MAP = {1: "first", 2: "second", 3: "third", 4: "fourth"}
PURCHASE_FALLBACK = {
    "mortgage_developer": "mortgage",
    "mortgage_bank": "bankMortgage",
    "installment": "installment",
}


class FeedSkip(Exception):
    """Объект не попадает в фид по понятной причине."""


class FeedBuildError(RuntimeError):
    """Фид не может быть опубликован."""


@dataclass
class FeedBuildResult:
    status: str
    target_code: str
    objects_count: int = 0
    skipped_count: int = 0
    skipped: list[dict[str, Any]] = field(default_factory=list)
    bytes: int = 0
    sha256: str = ""
    file_path: str | None = None
    changed: bool = False
    xsd_valid: bool | None = None
    error: str | None = None
    xml: bytes | None = field(default=None, repr=False)

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "target_code": self.target_code,
            "objects_count": self.objects_count,
            "skipped_count": self.skipped_count,
            "skipped": self.skipped,
            "bytes": self.bytes,
            "sha256": self.sha256,
            "file_path": self.file_path,
            "changed": self.changed,
            "xsd_valid": self.xsd_valid,
            "error": self.error,
        }


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #

def _s(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _decimal(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _fmt(value: Any) -> str | None:
    """Число для XML: без экспоненты и без лишних нулей."""
    number = _decimal(value)
    if number is None:
        return None
    text = format(number, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    if text in ("-0", ""):
        text = "0"
    return text


def _int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _bool(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in {"1", "true", "t", "yes", "y", "да"}:
        return True
    if text in {"0", "false", "f", "no", "n", "нет"}:
        return False
    return None


def _map(value: Any, mapping: dict[str, str]) -> str | None:
    if value is None:
        return None
    return mapping.get(str(value).strip().lower())


def _bool_text(value: bool | None) -> str | None:
    return None if value is None else ("true" if value else "false")


def _add(parent: ET.Element, tag: str, text: Any = None) -> ET.Element:
    element = ET.SubElement(parent, tag)
    if text is not None and str(text) != "":
        element.text = str(text)
    return element


def _url_ext(url: str) -> str:
    try:
        return Path(urlparse(url).path).suffix.lower()
    except Exception:  # noqa: BLE001
        return ""


def _is_raster(url: str) -> bool:
    return _url_ext(url) in RASTER_EXTENSIONS


def _split_phone(raw: Any) -> tuple[str, str] | None:
    digits = re.sub(r"\D", "", _s(raw))
    if len(digits) == 11 and digits.startswith(("7", "8")):
        digits = "7" + digits[1:]
    if len(digits) == 11 and digits.startswith("7"):
        return "+7", digits[1:]
    if len(digits) == 10:
        return "+7", digits
    return None


def _map_windows(raw: Any) -> str | None:
    if raw is None:
        return None
    text = str(raw).strip()
    key = text.lower().replace(" ", "")
    if key in WINDOWS_VIEW_MAP:
        return WINDOWS_VIEW_MAP[key]
    lower = text.lower()
    if "ул" in lower and "двор" in lower:
        return "yardAndStreet"
    if "двор" in lower:
        return "yard"
    if "ул" in lower:
        return "street"
    return None


def sanitize_description(text: Any) -> str:
    """Привести описание к правилам Циан (длина 15..3000, без запрещённых символов)."""
    raw = _s(text).replace("\r\n", "\n").replace("\r", "\n")
    raw = re.sub(r"<[^>]+>", "", raw)  # HTML-теги не обрабатываются Циан
    raw = raw.replace("«", '"').replace("»", '"')
    raw = raw.replace("–", "-").replace("—", "-")
    for forbidden in ("&", "№", "/", "\\"):
        raw = raw.replace(forbidden, "")
    cleaned: list[str] = []
    for char in raw:
        if char in "\n\t":
            cleaned.append(char)
            continue
        if unicodedata.category(char).startswith("C"):
            continue
        cleaned.append(char)
    raw = "".join(cleaned)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in raw.split("\n")]
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    result = "\n".join(lines)
    result = re.sub(r"\n{3,}", "\n\n", result).strip()
    if len(result) > 3000:
        result = result[:3000].rstrip()
    return result


def flat_rooms_count(unit: dict[str, Any]) -> int | None:
    if _bool(unit.get("is_studio")):
        return 9
    if _bool(unit.get("is_free_layout")):
        return 7
    rooms = _int(unit.get("rooms"))
    if rooms is None or rooms < 1:
        return None
    return 6 if rooms > 5 else rooms


def _base_price(prices: list[dict[str, Any]]) -> dict[str, Any] | None:
    for price in prices:
        if price.get("is_base") and price.get("purchase_type_code") == "cash":
            return price
    for price in prices:
        if price.get("is_base"):
            return price
    for price in prices:
        if price.get("purchase_type_code") == "cash":
            return price
    return None


def _select_media(photos: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    raster = [p for p in photos if _s(p.get("url")) and _is_raster(_s(p.get("url")))]
    layouts = [p for p in raster if _s(p.get("photo_type")).lower() == "layout"]
    layouts.sort(
        key=lambda p: (
            0 if _bool(p.get("is_default")) else 1,
            {"profitbase": 0, "site": 1}.get(_s(p.get("source")).lower(), 2),
            _int(p.get("sort_order")) or 0,
            _int(p.get("id")) or 0,
        )
    )
    layout = layouts[0] if layouts else None
    # В Photos попадают все остальные растровые изображения, включая
    # дополнительные варианты планировок (как в текущем Profitbase-фиде).
    others = [p for p in raster if layout is None or p.get("id") != layout.get("id")]
    priority = {"realtyobject": 0, "building": 1, "layout": 2}
    others.sort(
        key=lambda p: (
            priority.get(_s(p.get("photo_type")).lower(), 3),
            _int(p.get("sort_order")) or 0,
            _int(p.get("id")) or 0,
        )
    )
    # не публикуем дубли URL
    seen: set[str] = set()
    deduped: list[dict[str, Any]] = []
    for photo in others:
        url = _s(photo.get("url"))
        if url in seen:
            continue
        seen.add(url)
        deduped.append(photo)
    if layout:
        deduped = [p for p in deduped if _s(p.get("url")) != _s(layout.get("url"))]
    # LayoutPhoto входит в лимит 50 изображений
    max_others = 49 if layout else 50
    return layout, deduped[:max_others]


def _video_host_allowed(url: str, allowed_hosts: list[str]) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:  # noqa: BLE001
        return False
    if not host:
        return False
    return any(host == h or host.endswith("." + h) for h in allowed_hosts)


def _build_prices_options(
    parent: ET.Element,
    prices: list[dict[str, Any]],
) -> None:
    options: list[dict[str, Any]] = []
    for price in prices:
        if _bool(price.get("is_base")):
            continue
        code = _s(price.get("purchase_type_code"))
        ctype = _s(price.get("cian_purchase_type")) or PURCHASE_FALLBACK.get(code)
        if ctype not in {"mortgage", "installment", "bankMortgage"}:
            continue
        value = _decimal(price.get("price"))
        if value is None or value <= 0:
            continue
        method_id = _s(price.get("purchase_method_id"))
        if ctype != "bankMortgage" and not method_id:
            # PurchaseMethodId обязателен для ипотеки/рассрочки.
            continue
        options.append(
            {
                "price": value,
                "purchase_type": ctype,
                "method_id": method_id,
                "action_ids": _s(price.get("action_ids")),
            }
        )
    if not options:
        return
    additional = _add(parent, "AdditionalPrices")
    for option in options:
        node = _add(additional, "Option")
        _add(node, "Price", _fmt(option["price"]))
        _add(node, "PurchaseType", option["purchase_type"])
        if option["method_id"]:
            _add(node, "PurchaseMethodId", option["method_id"])
        if option["action_ids"]:
            _add(node, "ActionIds", option["action_ids"])


# --------------------------------------------------------------------------- #
# object builder
# --------------------------------------------------------------------------- #

def build_object(
    unit: dict[str, Any],
    prices: list[dict[str, Any]],
    photos: list[dict[str, Any]],
    videos: list[dict[str, Any]],
    target_settings: dict[str, Any],
    image_base_url: str | None = None,
) -> ET.Element:
    apartment = _s(unit.get("apartment_number")) or _s(unit.get("external_id"))
    label = f"кв. {apartment}"

    def need(value: Any, name: str) -> Any:
        if value is None or _s(value) == "":
            raise FeedSkip(f"{label}: нет {name}")
        return value

    external_id = _s(need(unit.get("external_id"), "ExternalId"))
    description = sanitize_description(unit.get("description"))
    if len(description) < 15:
        raise FeedSkip(f"{label}: описание короче 15 символов")

    sale_type = _s(unit.get("sale_type_code")) or _s(unit.get("sale_type"))
    if not sale_type:
        sale_type_map = target_settings.get("sale_type_map") or {}
        sale_type = _s(sale_type_map.get(_s(unit.get("sale_type_raw"))))
    if sale_type not in SALE_TYPES:
        raise FeedSkip(
            f"{label}: SaleType не смаплен ({_s(unit.get('sale_type_raw'))!r})"
        )

    address = (
        _s(target_settings.get("address"))
        or _s(unit.get("building_address"))
        or _s(unit.get("jk_address"))
    )
    if not address:
        raise FeedSkip(f"{label}: нет адреса")

    phone = _split_phone(
        target_settings.get("sales_phone") or unit.get("building_sales_phone")
    )
    if phone is None:
        raise FeedSkip(f"{label}: нет телефона")

    jk_id = _int(unit.get("cian_jk_id"))
    house_id = _int(unit.get("cian_house_id"))
    floors_count = _int(unit.get("floors_count"))
    floor_number = _int(unit.get("floor"))
    total_area = _decimal(unit.get("area_total"))
    rooms_count = flat_rooms_count(unit)
    base_price = _base_price(prices)
    base_value = _decimal(base_price.get("price")) if base_price else None

    if jk_id is None:
        raise FeedSkip(f"{label}: нет ID ЖК Циан")
    if house_id is None:
        raise FeedSkip(f"{label}: нет ID корпуса Циан")
    if floor_number is None:
        raise FeedSkip(f"{label}: нет этажа")
    if total_area is None or total_area <= 0:
        raise FeedSkip(f"{label}: нет площади")
    if rooms_count is None:
        raise FeedSkip(f"{label}: нет комнатности")
    if floors_count is None or floors_count <= 0:
        raise FeedSkip(f"{label}: нет этажности здания")
    if base_value is None or base_value <= 0:
        raise FeedSkip(f"{label}: нет базовой цены")

    status = _s(unit.get("status"))
    booking = _s((target_settings.get("statuses") or {}).get(status, status))
    if booking not in BOOKING_STATUSES:
        raise FeedSkip(f"{label}: статус {status!r} не для фида")

    layout, selected_photos = _select_media(photos)
    require_media = bool(target_settings.get("require_media", True))
    if require_media and layout is None and not selected_photos:
        raise FeedSkip(f"{label}: нет пригодных изображений")

    lat = _decimal(unit.get("latitude") if unit.get("latitude") is not None else unit.get("building_latitude"))
    lng = _decimal(unit.get("longitude") if unit.get("longitude") is not None else unit.get("building_longitude"))
    if lat is not None and lng is not None and not (-90 <= lat <= 90 and -180 <= lng <= 180):
        lat = lng = None

    obj = ET.Element("object")
    _add(obj, "Category", CATEGORY)
    _add(obj, "Description", description)
    _add(obj, "Address", address)
    _add(obj, "ExternalId", external_id)

    phones = _add(obj, "Phones")
    phone_schema = _add(phones, "PhoneSchema")
    _add(phone_schema, "CountryCode", phone[0])
    _add(phone_schema, "Number", phone[1])

    _add(obj, "TotalArea", _fmt(total_area))
    booking_node = _add(obj, "Booking")
    _add(booking_node, "Status", booking)

    if lat is not None and lng is not None:
        coordinates = _add(obj, "Coordinates")
        _add(coordinates, "Lat", _fmt(lat))
        _add(coordinates, "Lng", _fmt(lng))

    if layout is not None:
        layout_node = _add(obj, "LayoutPhoto")
        _add(layout_node, "FullUrl", public_image_url(image_base_url, _s(layout.get("url"))))
        _add(layout_node, "IsDefault", "1")

    if selected_photos:
        photos_node = _add(obj, "Photos")
        first = True
        for photo in selected_photos:
            schema = _add(photos_node, "PhotoSchema")
            _add(schema, "FullUrl", public_image_url(image_base_url, _s(photo.get("url"))))
            _add(schema, "IsDefault", "1" if (layout is None and first) else "0")
            first = False

    _add(obj, "FlatRoomsCount", rooms_count)
    _add(obj, "IsEuroFlat", _bool_text(bool(_bool(unit.get("is_euro_layout")))))
    _add(obj, "IsApartments", _bool_text(bool(_bool(unit.get("is_apartments")))))
    _add(obj, "IsPenthouse", _bool_text(bool(_bool(unit.get("is_penthouse")))))
    _add(obj, "FloorNumber", floor_number)

    jk = _add(obj, "JKSchema")
    _add(jk, "Id", jk_id)
    jk_name = _s(target_settings.get("jk_name")) or _s(unit.get("jk_name"))
    if jk_name:
        _add(jk, "Name", jk_name)
    house = _add(jk, "House")
    _add(house, "Id", house_id)
    house_name = _s(target_settings.get("house_name")) or _s(unit.get("building_name"))
    if house_name:
        _add(house, "Name", house_name)
    flat = _add(house, "Flat")
    apartment_number = _int(unit.get("apartment_number"))
    if apartment_number is not None:
        _add(flat, "FlatNumber", apartment_number)
    section = _s(unit.get("section"))
    if section:
        _add(flat, "SectionNumber", section)
    developer = _s(target_settings.get("developer")) or _s(unit.get("jk_developer"))
    if developer:
        _add(jk, "Developer", developer)

    living_area = _decimal(unit.get("area_living"))
    kitchen_area = _decimal(unit.get("area_kitchen"))
    if living_area is not None and living_area > 0:
        _add(obj, "LivingArea", _fmt(living_area))
    if kitchen_area is not None and kitchen_area > 0:
        _add(obj, "KitchenArea", _fmt(kitchen_area))

    decoration = _map(unit.get("decoration"), DECORATION_MAP)
    if decoration:
        _add(obj, "Decoration", decoration)
    windows = _map_windows(unit.get("windows_view"))
    if windows:
        _add(obj, "WindowsViewType", windows)

    separate_wc = _int(unit.get("wc_separate"))
    combined_wc = _int(unit.get("wc_combined"))
    if separate_wc and 1 <= separate_wc <= 9:
        _add(obj, "SeparateWcsCount", separate_wc)
    if combined_wc and 1 <= combined_wc <= 9:
        _add(obj, "CombinedWcsCount", combined_wc)
    loggias = _int(unit.get("loggias"))
    balconies = _int(unit.get("balconies"))
    if loggias and 1 <= loggias <= 4:
        _add(obj, "LoggiasCount", loggias)
    if balconies and 1 <= balconies <= 4:
        _add(obj, "BalconiesCount", balconies)

    building = _add(obj, "Building")
    building_name = _s(target_settings.get("building_name")) or _s(unit.get("building_name"))
    if building_name:
        _add(building, "Name", building_name)
    _add(building, "FloorsCount", floors_count)
    material = _map(unit.get("material_type"), MATERIAL_MAP)
    if material:
        _add(building, "MaterialType", material)
    ceiling = _decimal(unit.get("ceiling_height"))
    if ceiling is not None and ceiling > 0:
        _add(building, "CeilingHeight", _fmt(ceiling))
    passenger = _int(unit.get("passenger_lifts"))
    cargo = _int(unit.get("cargo_lifts"))
    if passenger and 1 <= passenger <= 4:
        _add(building, "PassengerLiftsCount", passenger)
    if cargo and 1 <= cargo <= 4:
        _add(building, "CargoLiftsCount", cargo)
    parking = _map(unit.get("parking_type"), PARKING_MAP)
    if parking:
        parking_node = _add(building, "Parking")
        _add(parking_node, "Type", parking)
    quarter = _int(unit.get("completion_quarter"))
    year = _int(unit.get("completion_year"))
    is_complete = _bool(unit.get("is_complete"))
    if quarter or year or is_complete is not None:
        deadline = _add(building, "Deadline")
        if quarter in QUARTER_MAP:
            _add(deadline, "Quarter", QUARTER_MAP[quarter])
        if year:
            _add(deadline, "Year", year)
        if is_complete is not None:
            _add(deadline, "IsComplete", _bool_text(is_complete))

    bargain = _add(obj, "BargainTerms")
    _add(bargain, "Price", _fmt(base_value))
    currency = _s(target_settings.get("currency") or "RUB").upper()
    currency = {"RUB": "rur", "RUR": "rur", "USD": "usd", "EUR": "eur"}.get(currency, "rur")
    _add(bargain, "currency", currency)
    mortgage_allowed = _bool(unit.get("mortgage_allowed"))
    if mortgage_allowed is not None:
        _add(bargain, "MortgageAllowed", _bool_text(mortgage_allowed))
    _build_prices_options(bargain, prices)

    _add(obj, "SaleType", sale_type)

    allowed_videos = [str(h).lower() for h in target_settings.get("allowed_video_hosts", DEFAULT_VIDEO_HOSTS)]
    for video in videos:
        url = _s(video.get("url"))
        if url and _video_host_allowed(url, allowed_videos):
            videos_node = _add(obj, "Videos")
            video_schema = _add(videos_node, "VideoSchema")
            _add(video_schema, "Url", url)
            break

    return obj


# --------------------------------------------------------------------------- #
# validation
# --------------------------------------------------------------------------- #

def validate_feed_tree(root: ET.Element, min_objects: int = 1) -> None:
    errors: list[str] = []
    if root.tag.lower() != "feed":
        errors.append(f"корневой тег {root.tag!r}, ожидался feed")
    if root.findtext("feed_version") != FEED_VERSION:
        errors.append(f"feed_version={root.findtext('feed_version')!r}, ожидался {FEED_VERSION}")
    objects = [element for element in root if element.tag.lower() == "object"]
    if len(objects) < min_objects:
        errors.append(f"объектов {len(objects)}, минимум {min_objects}")
    if len(objects) == 0:
        raise FeedBuildError("; ".join(errors))

    required = [
        ("Category",),
        ("Description",),
        ("Address",),
        ("ExternalId",),
        ("FlatRoomsCount",),
        ("TotalArea",),
        ("FloorNumber",),
        ("Phones", "PhoneSchema", "CountryCode"),
        ("Phones", "PhoneSchema", "Number"),
        ("JKSchema", "Id"),
        ("JKSchema", "House", "Id"),
        ("Building", "FloorsCount"),
        ("BargainTerms", "Price"),
        ("SaleType",),
    ]
    ids: dict[str, int] = {}
    for index, obj in enumerate(objects, start=1):
        ext = (obj.findtext("ExternalId") or "").strip()
        label = f"object #{index} ({ext or '?'})"

        def value(path: tuple[str, ...]) -> str:
            node: ET.Element | None = obj
            for part in path:
                if node is None:
                    return ""
                node = node.find(part)
            return (node.text or "").strip() if node is not None else ""

        for path in required:
            if not value(path):
                errors.append(f"{label}: нет {'/'.join(path)}")

        if ext:
            if ext.lower() in ids:
                errors.append(f"{label}: дублирующийся ExternalId")
            ids[ext.lower()] = index

        desc = value(("Description",))
        if not (15 <= len(desc) <= 3000):
            errors.append(f"{label}: длина Description={len(desc)}, нужна 15..3000")
        for char in ("&", "№", "/", "\\"):
            if char in desc:
                errors.append(f"{label}: запрещённый символ {char!r} в Description")

        sale_type = value(("SaleType",))
        if sale_type not in SALE_TYPES:
            errors.append(f"{label}: недопустимый SaleType {sale_type!r}")
        booking = value(("Booking", "Status"))
        if booking and booking not in BOOKING_STATUSES:
            errors.append(f"{label}: недопустимый Booking/Status {booking!r}")
        if value(("Category",)) != CATEGORY:
            errors.append(f"{label}: недопустимая Category")
        floornum = value(("FloorNumber",))
        try:
            int(floornum)
        except (TypeError, ValueError):
            errors.append(f"{label}: FloorNumber не число")
        try:
            if Decimal(value(("TotalArea",))) <= 0:
                errors.append(f"{label}: TotalArea <= 0")
        except (InvalidOperation, ValueError):
            errors.append(f"{label}: TotalArea не число")
        try:
            if Decimal(value(("BargainTerms", "Price"))) <= 0:
                errors.append(f"{label}: цена <= 0")
        except (InvalidOperation, ValueError):
            errors.append(f"{label}: цена не число")
        rooms = value(("FlatRoomsCount",))
        if rooms not in {"1", "2", "3", "4", "5", "6", "7", "9"}:
            errors.append(f"{label}: недопустимый FlatRoomsCount {rooms!r}")

        layouts = obj.findall("LayoutPhoto")
        photo_nodes = obj.findall("Photos/PhotoSchema")
        if len(layouts) + len(photo_nodes) > 50:
            errors.append(f"{label}: фото {len(layouts) + len(photo_nodes)}, максимум 50")
        defaults = sum(
            1 for node in layouts + photo_nodes
            if (node.findtext("IsDefault") or "").strip().lower() in {"1", "true"}
        )
        if len(layouts) + len(photo_nodes) and defaults != 1:
            errors.append(f"{label}: IsDefault должен быть ровно у одного изображения")

        windows = value(("WindowsViewType",))
        if windows and windows not in {"street", "yard", "yardAndStreet"}:
            errors.append(f"{label}: недопустимый WindowsViewType {windows!r}")
        decoration = value(("Decoration",))
        if decoration and decoration not in {
            "fine", "rough", "without", "preFine", "fineWithFurniture", "turnkey", "unknown"
        }:
            errors.append(f"{label}: недопустимый Decoration {decoration!r}")

        loggias = value(("LoggiasCount",))
        if loggias:
            try:
                if not 1 <= int(loggias) <= 4:
                    errors.append(f"{label}: LoggiasCount вне 1..4")
            except ValueError:
                errors.append(f"{label}: LoggiasCount не число")
        balconies = value(("BalconiesCount",))
        if balconies:
            try:
                if not 1 <= int(balconies) <= 4:
                    errors.append(f"{label}: BalconiesCount вне 1..4")
            except ValueError:
                errors.append(f"{label}: BalconiesCount не число")

        coordinates = obj.find("Coordinates")
        if coordinates is not None:
            try:
                lat = Decimal((coordinates.findtext("Lat") or "").strip())
                lng = Decimal((coordinates.findtext("Lng") or "").strip())
                if not (-90 <= lat <= 90 and -180 <= lng <= 180):
                    errors.append(f"{label}: координаты вне диапазона")
            except (InvalidOperation, ValueError):
                errors.append(f"{label}: координаты не числа")

    if errors:
        preview = "; ".join(errors[:20])
        suffix = f" (+{len(errors) - 20})" if len(errors) > 20 else ""
        raise FeedBuildError(preview + suffix)


# --------------------------------------------------------------------------- #
# database / scheduling
# --------------------------------------------------------------------------- #

def _load_data(conn, target_code: str) -> tuple[dict[str, Any], list[dict[str, Any]], dict[int, list[dict[str, Any]]], dict[int, list[dict[str, Any]]], dict[int, list[dict[str, Any]]]]:
    row = conn.execute(
        "SELECT code, url_path, settings FROM cian.feed_targets WHERE code = %s AND enabled",
        (target_code,),
    ).fetchone()
    if not row:
        raise FeedBuildError(f"цель {target_code!r} не найдена или выключена")
    target_settings = dict(row["settings"] or {})
    target_settings["_url_path"] = _s(row["url_path"])
    target_settings["_platform_ids"] = {
        _s(item["entity_type"]): _s(item["platform_id"])
        for item in conn.execute(
            "SELECT entity_type, platform_id FROM cian.feed_target_ids WHERE target_code = %s",
            (target_code,),
        ).fetchall()
    }

    object_kind = _s(target_settings.get("object_kind")).lower()
    if not object_kind:
        object_kind = "commercial" if target_code.endswith("_commercial") else "flat"
    status_settings = target_settings.get("statuses") or {}
    included_statuses = [
        _s(status)
        for status, mapped in status_settings.items()
        if _s(mapped).lower() not in {"exclude", "excluded"}
    ]
    if not included_statuses:
        included_statuses = ["free", "booked"] if not status_settings else ["__none__"]

    units = conn.execute(
        """
        SELECT
            u.id, u.external_id, u.apartment_number, u.section, u.floor, u.rooms,
            u.is_studio, u.is_penthouse, u.is_free_layout, u.is_euro_layout, u.is_apartments,
            u.area_total, u.area_living, u.area_kitchen, u.area_rooms_raw, u.area_balcony,
            u.area_without_balcony, u.wc_separate, u.wc_combined, u.balconies, u.loggias,
            u.windows_view, u.decoration, u.description, u.status, u.cian_category,
            u.sale_type, u.sale_type_raw, u.mortgage_allowed,
            st.cian_code AS sale_type_code,
            u.latitude, u.longitude,
            u.room_type, u.object_type, u.commercial_type, u.speciality, u.title,
            u.price_type, u.entrance, u.layout, u.object_parking_type, u.vat_type,
            u.building_type, u.transaction_type, u.property_rights,
            u.building_floors_count, u.source_csv,
            j.cian_jk_id, j.name AS jk_name, j.developer AS jk_developer,
            j.address AS jk_address, j.city AS jk_city, j.site_name AS jk_site_name,
            b.cian_house_id, b.name AS building_name, b.address AS building_address,
            b.floors_count, b.material_type, b.ceiling_height,
            b.passenger_lifts, b.cargo_lifts, b.parking_type,
            b.completion_quarter, b.completion_year, b.is_complete,
            b.latitude AS building_latitude, b.longitude AS building_longitude,
            b.sales_phone AS building_sales_phone, b.sales_email AS building_sales_email
        FROM cian.units u
        JOIN cian.buildings b ON b.id = u.building_id
        JOIN cian.jk j ON j.id = b.jk_id
        LEFT JOIN cian.sale_types st ON st.raw_value = u.sale_type_raw
        WHERE u.object_kind = %s AND u.status = ANY(%s)
        ORDER BY u.apartment_number, u.id
        """,
        (object_kind, included_statuses),
    ).fetchall()
    unit_ids = [row["id"] for row in units]
    prices: dict[int, list[dict[str, Any]]] = {}
    photos: dict[int, list[dict[str, Any]]] = {}
    videos: dict[int, list[dict[str, Any]]] = {}
    if unit_ids:
        for price in conn.execute(
            """
            SELECT p.unit_id, p.purchase_type_code, p.price, p.price_per_sqm,
                   p.purchase_method_id, p.action_ids, p.is_base, p.price_type,
                   pt.cian_purchase_type, pt.sort_order
            FROM cian.unit_prices p
            LEFT JOIN cian.purchase_types pt ON pt.code = p.purchase_type_code
            WHERE p.unit_id = ANY(%s)
            ORDER BY p.unit_id, pt.sort_order, p.id
            """,
            (unit_ids,),
        ).fetchall():
            prices.setdefault(price["unit_id"], []).append(price)
        for photo in conn.execute(
            """
            SELECT id, unit_id, url, photo_type, source, sort_order, is_default, title
            FROM cian.unit_photos
            WHERE unit_id = ANY(%s)
            ORDER BY unit_id, sort_order, id
            """,
            (unit_ids,),
        ).fetchall():
            photos.setdefault(photo["unit_id"], []).append(photo)
        for video in conn.execute(
            """
            SELECT id, unit_id, url, title, sort_order
            FROM cian.unit_videos
            WHERE unit_id = ANY(%s)
            ORDER BY unit_id, sort_order, id
            """,
            (unit_ids,),
        ).fetchall():
            videos.setdefault(video["unit_id"], []).append(video)
    return target_settings, units, prices, photos, videos


def _render_feed(
    target_settings: dict[str, Any],
    units: list[dict[str, Any]],
    prices: dict[int, list[dict[str, Any]]],
    photos: dict[int, list[dict[str, Any]]],
    videos: dict[int, list[dict[str, Any]]],
    min_objects: int = 1,
    image_base_url: str | None = None,
    image_root: str | Path | None = None,
) -> tuple[bytes, int, list[dict[str, Any]]]:
    root = ET.Element("feed")
    _add(root, "feed_version", FEED_VERSION)
    skipped: list[dict[str, Any]] = []
    count = 0
    for unit in units:
        unit_id = unit.get("id")
        unit_photos = photos.get(unit_id, [])
        if image_base_url and image_root:
            usable: list[dict[str, Any]] = []
            for photo in unit_photos:
                path = local_image_path(image_root, _s(photo.get("url")))
                if path is not None and path.exists() and path.stat().st_size > 0:
                    usable.append(photo)
            unit_photos = usable
        try:
            obj = build_object(
                unit,
                prices.get(unit_id, []),
                unit_photos,
                videos.get(unit_id, []),
                target_settings,
                image_base_url=image_base_url,
            )
        except FeedSkip as exc:
            skipped.append(
                {
                    "external_id": _s(unit.get("external_id")),
                    "apartment": _s(unit.get("apartment_number")),
                    "reason": str(exc),
                }
            )
            log.warning("feed skip %s", exc)
            continue
        root.append(obj)
        count += 1
    if count < min_objects:
        reasons = "; ".join(item["reason"] for item in skipped[:10])
        raise FeedBuildError(
            f"в фид попало {count} объектов (минимум {min_objects}); причины: {reasons}"
        )
    ET.indent(root, space="  ")
    data = ET.tostring(root, encoding="UTF-8", xml_declaration=True)
    validate_feed_tree(ET.fromstring(data), min_objects=min_objects)
    return data, count, skipped


def _try_lock(conn) -> bool:
    row = conn.execute(
        "SELECT pg_try_advisory_lock(hashtext('cian_feed_build')) AS locked"
    ).fetchone()
    if row is None:
        return False
    if isinstance(row, dict):
        return bool(row.get("locked"))
    return bool(row[0])


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_name, 0o644)
        os.replace(tmp_name, path)
        try:
            dir_fd = os.open(str(path.parent), os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass
    except Exception:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass
        raise


def _record_export(
    conn,
    target_code: str,
    objects_count: int,
    size: int,
    sha256: str,
    file_path: Path | None,
    xsd_valid: bool | None,
    status: str,
    error: str | None,
) -> None:
    conn.execute(
        """
        INSERT INTO cian.feed_exports
            (objects_count, bytes, sha256, file_path, xsd_valid, status, target_code, error)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            objects_count,
            size,
            sha256,
            str(file_path) if file_path else None,
            xsd_valid,
            status,
            target_code,
            error,
        ),
    )


def _validate_xsd(xml_bytes: bytes, xsd_path: str | None) -> bool | None:
    if not xsd_path:
        return None
    path = Path(xsd_path)
    if not path.exists():
        raise FeedBuildError(f"XSD не найден: {path}")
    try:
        from lxml import etree  # type: ignore
    except ImportError as exc:  # pragma: no cover - depends on deployment
        raise FeedBuildError("для XSD-валидации не установлен lxml") from exc
    schema = etree.XMLSchema(etree.parse(str(path)))
    document = etree.fromstring(xml_bytes)
    if not schema.validate(document):
        raise FeedBuildError("XSD: " + "; ".join(str(e) for e in schema.error_log[:20]))
    return True


def build_feed(
    settings: Any,
    target_code: str | None = None,
    *,
    write: bool = True,
    record: bool = True,
) -> FeedBuildResult:
    """Собрать фид одного таргета из БД. При ошибке старый файл не трогаем."""
    target_code = target_code or getattr(settings, "feed_target_code", "cian")
    output: Path | None = None
    result = FeedBuildResult(status="failed", target_code=target_code)
    conn = None
    try:
        if not settings.database_url:
            raise FeedBuildError("DATABASE_URL не задан")
        import psycopg
        from psycopg.rows import dict_row

        conn = psycopg.connect(settings.database_url, row_factory=dict_row)
        if not _try_lock(conn):
            result.status = "locked"
            result.error = "сборка фида уже выполняется"
            return result
        try:
            target_settings, units, prices, photos, videos = _load_data(conn, target_code)
            url_path = _s(target_settings.get("_url_path"))
            if url_path:
                output = Path(getattr(settings, "feed_root", "/srv/feeds")) / url_path.lstrip("/")
            else:
                output = Path(getattr(settings, "feed_output_path", "/srv/feeds/cian/river-house.xml"))
            result.file_path = str(output)
            min_objects = int(getattr(settings, "feed_min_objects", 1) or 1)
            image_base_url = getattr(settings, "feed_image_base_url", None)
            image_root = getattr(settings, "feed_image_root", None)
            if target_code == "cian":
                data, count, skipped = _render_feed(
                    target_settings,
                    units,
                    prices,
                    photos,
                    videos,
                    min_objects=min_objects,
                    image_base_url=image_base_url,
                    image_root=image_root,
                )
            else:
                from .platform_feeds import render_platform_feed

                data, count, skipped = render_platform_feed(
                    target_code,
                    target_settings,
                    units,
                    prices,
                    photos,
                    videos,
                    min_objects=min_objects,
                    image_base_url=image_base_url,
                    image_root=image_root,
                )
            xsd_valid = _validate_xsd(data, getattr(settings, "feed_xsd_path", None)) if target_code == "cian" else None
            digest = hashlib.sha256(data).hexdigest()
            existing = output.read_bytes() if output.exists() else None
            changed = existing != data
            if write and changed:
                _atomic_write(output, data)
            result.objects_count = count
            result.skipped_count = len(skipped)
            result.skipped = skipped
            result.bytes = len(data)
            result.sha256 = digest
            result.changed = changed
            result.xsd_valid = xsd_valid
            result.xml = data
            result.status = "ok"
            result.error = None
            if record:
                _record_export(
                    conn, target_code, count, len(data), digest, output, xsd_valid, "ok", None
                )
                conn.commit()
            return result
        except Exception as exc:  # noqa: BLE001
            conn.rollback()
            result.status = "failed"
            result.error = str(exc)[:1000]
            result.xml = None
            if record:
                try:
                    _record_export(conn, target_code, 0, 0, "", output, None, "failed", result.error)
                    conn.commit()
                except Exception:  # noqa: BLE001
                    conn.rollback()
                    log.exception("не удалось записать feed_exports")
            log.error("фид не собран: %s", result.error)
            return result
    except Exception as exc:  # noqa: BLE001
        result.status = "failed"
        result.error = str(exc)[:1000]
        log.error("фид не собран: %s", result.error)
        return result
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass


def build_cian_feed(
    settings: Any,
    target_code: str | None = None,
    *,
    write: bool = True,
    record: bool = True,
) -> FeedBuildResult:
    """Совместимая обёртка для старого вызова сборки Циан."""
    return build_feed(settings, target_code, write=write, record=record)


# Порядок сборки всех включённых фидов. nmarket использует тот же файл, что и
# yandex, поэтому отдельно не собирается. domrf пока формируется пустым, как у
# подрядчика (объектов ДОМ.РФ в БД нет).
BUILD_TARGETS = (
    "cian",
    "yandex",
    "avito",
    "avito_commercial",
    "cian_commercial",
    "yandex_commercial",
    "domclick",
    "domclick_ready",
    "domrf",
    "csv",
)


def build_all_feeds(
    settings: Any,
    *,
    write: bool = True,
    record: bool = True,
) -> list[FeedBuildResult]:
    results: list[FeedBuildResult] = []
    for code in BUILD_TARGETS:
        result = build_feed(settings, code, write=write, record=record)
        results.append(result)
        log.info("feed build target=%s: %s", code, result.as_dict())
    return results
