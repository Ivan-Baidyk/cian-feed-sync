"""Формирование фидов Яндекс, Авито, ДомКлик и коммерческого Циан из БД.

Рендереры получают уже загруженные данные (units/prices/photos/videos) и
настройки конкретного таргета из cian.feed_targets. Все изображения
переписываются на корпоративный базовый URL, как и в основном фиде Циан.
"""
from __future__ import annotations

import csv
import io
import logging
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from xml.etree import ElementTree as ET

from .feed_builder import (
    DECORATION_MAP,
    FeedBuildError,
    FeedSkip,
    _add,
    _base_price,
    _bool,
    _bool_text,
    _decimal,
    _fmt,
    _int,
    _map,
    _select_media,
    _s,
    _split_phone,
    _url_ext,
    _video_host_allowed,
    RASTER_EXTENSIONS,
    sanitize_description,
)
from .media_store import local_image_path, public_image_url

log = logging.getLogger("cian-feed")

YANDEX_NS = "http://webmaster.yandex.ru/schemas/feed/realty/2010-06"
ET.register_namespace("", YANDEX_NS)

DECORATION_RU = {
    "none": "без отделки",
    "prefinish": "предчистовая",
    "finish": "чистовая",
    "designer": "дизайнерская",
}
DECORATION_AVITO = {
    "none": "Без отделки",
    "prefinish": "Предчистовая",
    "finish": "Чистовая",
    "designer": "Дизайнерская",
}

CSV_COLUMNS = [
    "ID помещения", "Номер помещения", "Цена", "Описание", "Менеджер", "Покупатель",
    "Владелец", "Адрес", "Подъезд", "Этаж", "Название дома", "Название ЖК",
    "Площадь, м2", "Цена за метр", "Кол-во комнат", "Номер на площадке",
    "Код планировки", "Стадия строительства", "Жилая площадь, м2", "Площадь кухни, м2",
    "Расчетная площадь, м2", "Куда выходят окна", "Кол-во лоджий", "Высота потолков, м",
    "Кол-во балконов", "Кол-во совмещенных санузлов", "Кол-во раздельных санузлов",
    "Студия", "Свободная планировка", "Отделка", "Европланировка", "Цена экспонирования",
    "Типы оплаты", "Тип помещения", "Рекламная цена", "Тип площади", "Категория",
    "Электричество", "Водоснабжение", "Канализация", "Газоснабжение", "Отопление",
    "Номер помещения для БТИ", "Общая площадь по БТИ", "Площадь без балкона",
    "Площадь прихожей, м2", "YouTube ссылка", "Тип продажи", "Тип комнат", "Планировки",
    "Название для сайта", "Краткое описание для сайта", "Стоимость", "Вид из окна",
    "Акция", "Цена кв. м", "Комментарий машиноместа", "Тип машиноместа",
    "Количество мест в составе", "Роза ветров", "Тип сделки", "Стоимость аренды за месяц",
    "Тип планировки", "Большая кухня-гостиная", "Высокие потолки", "Кладовая",
    "2 санузла", "2 лоджии", "Большой балкон", "Распашонка", "2 угловых окна",
    "Просторный холл", "Домашний кинотеатр", "Своя терраса на кровле", "Второй свет",
    "Номер секции", "Площадь балконов / лоджий", "Площадь без балконов / лоджий",
    "Особенности квартир", "Цена м2 в год", "Цена кв.м, руб", "Стоимость кв.м по акции",
    "Тип гаража", "Стоимость по акции", "Вход", "Планировка", "Тип парковки",
    "Доп.акции", "Акция ипотека", "Цена кв. м ипотека", "Стоимость ипотека",
    "Стоимость предчистовой", "Стоимость чистовой", "Цена м с предчистовой",
    "Цена м с чистовой", "В подарок", "отделка", "Статус", "Адрес дома",
    "Дата бронирования", "Дата продажи", "Id сделки", "Дата окончания временной брони",
]


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _csv_num(value: Any) -> str:
    text = _fmt(value)
    return text.replace(".", ",") if text else ""


def _yadd(parent: ET.Element, tag: str, value: Any = None) -> ET.Element:
    element = ET.SubElement(parent, f"{{{YANDEX_NS}}}{tag}")
    if value is not None and str(value) != "":
        element.text = str(value)
    return element


def _usable_photos(
    photos: list[dict[str, Any]],
    image_base_url: str | None,
    image_root: str | Path | None,
) -> list[dict[str, Any]]:
    if not (image_base_url and image_root):
        return photos
    usable: list[dict[str, Any]] = []
    for photo in photos:
        path = local_image_path(image_root, _s(photo.get("url")))
        if path is not None and path.exists() and path.stat().st_size > 0:
            usable.append(photo)
    return usable


def _photo_urls(
    photos: list[dict[str, Any]],
    image_base_url: str | None,
    image_root: str | Path | None,
    *,
    layout_only: bool = False,
    all_layouts: bool = False,
) -> list[str]:
    photos = _usable_photos(photos, image_base_url, image_root)
    if layout_only:
        layout, _ = _select_media(photos)
        return [public_image_url(image_base_url, _s(layout.get("url")))] if layout else []
    if all_layouts:
        layouts = [
            p for p in photos
            if _s(p.get("photo_type")).lower() == "layout"
            and _url_ext(_s(p.get("url"))) in RASTER_EXTENSIONS
        ]
        layouts.sort(
            key=lambda p: (
                0 if _bool(p.get("is_default")) else 1,
                {"profitbase": 0, "site": 1}.get(_s(p.get("source")).lower(), 2),
                _int(p.get("sort_order")) or 0,
                _int(p.get("id")) or 0,
            )
        )
        seen: set[str] = set()
        result: list[str] = []
        for photo in layouts:
            url = _s(photo.get("url"))
            if url and url not in seen:
                seen.add(url)
                result.append(public_image_url(image_base_url, url))
        return result
    layout, others = _select_media(photos)
    urls: list[str] = []
    seen = set()
    if layout:
        url = _s(layout.get("url"))
        if url:
            urls.append(public_image_url(image_base_url, url))
            seen.add(url)
    for photo in others:
        url = _s(photo.get("url"))
        if url and url not in seen:
            seen.add(url)
            urls.append(public_image_url(image_base_url, url))
    return urls


def _price(unit: dict[str, Any], prices: list[dict[str, Any]]) -> Decimal | None:
    base = _base_price(prices)
    return _decimal(base.get("price")) if base else _decimal(unit.get("site_cash_price"))


def _description(unit: dict[str, Any], *, html: bool = False) -> str:
    text = sanitize_description(unit.get("description"))
    if html:
        text = text.replace("\n", "<br>")
        if len(text) > 3000:
            text = text[:3000].rstrip()
    return text


def _decoration_ru(unit: dict[str, Any]) -> str | None:
    return DECORATION_RU.get(_s(unit.get("decoration")).lower())


def _status_value(unit: dict[str, Any], target_settings: dict[str, Any]) -> str:
    status = _s(unit.get("status"))
    mapping = target_settings.get("statuses") or {}
    return _s(mapping.get(status, status))


def _is_commercial(unit: dict[str, Any]) -> bool:
    return _s(unit.get("object_kind")).lower() == "commercial"


def _phone_pair(raw: Any) -> tuple[str, str] | None:
    return _split_phone(raw)


def _yandex_bathroom(unit: dict[str, Any]) -> str:
    separate = _int(unit.get("wc_separate")) or 0
    combined = _int(unit.get("wc_combined")) or 0
    if separate > 0 and combined == 0:
        return "раздельный"
    if separate == 0 and combined == 1:
        return "совмещенный"
    total = separate + combined
    if total >= 2:
        return str(total)
    return ""


def _yandex_balcony(unit: dict[str, Any]) -> str:
    raw = _s(unit.get("balcony_type"))
    if not raw or raw.lower() == "нет":
        return ""
    return raw.lower()


def _avito_bathroom(unit: dict[str, Any]) -> str:
    return "Раздельный" if (_int(unit.get("wc_separate")) or 0) > 0 else "Совмещенный"


def _avito_balcony(unit: dict[str, Any]) -> str | None:
    if (_int(unit.get("loggias")) or 0) > 0:
        return "Лоджия"
    if (_int(unit.get("balconies")) or 0) > 0:
        return "Балкон"
    return None


def _domclick_bathroom(unit: dict[str, Any]) -> str:
    separate = _int(unit.get("wc_separate")) or 0
    combined = _int(unit.get("wc_combined")) or 0
    if combined == 1 and separate == 0:
        return "Совмещенный"
    if separate > 0 and combined == 0:
        return "Раздельный"
    return "Более двух"


def _fresh_photo_score(unit: dict[str, Any]) -> tuple[int, int, int]:
    return (_int(unit.get("floor")) or 0, 0, _int(unit.get("id")) or 0)


def _first_video_url(
    videos: list[dict[str, Any]],
    target_settings: dict[str, Any],
) -> str:
    allowed = [str(h).lower() for h in target_settings.get("allowed_video_hosts", [])]
    for video in videos:
        url = _s(video.get("url"))
        if not url:
            continue
        if not allowed or _video_host_allowed(url, allowed):
            return url
    return ""


def _yandex_images(photos: list[dict[str, Any]], image_base_url: str | None, image_root: str | Path | None) -> list[str]:
    return _photo_urls(photos, image_base_url, image_root)


def _common_skip(unit: dict[str, Any], reason: str) -> dict[str, Any]:
    return {
        "external_id": _s(unit.get("external_id")),
        "apartment": _s(unit.get("apartment_number")),
        "reason": reason,
    }


def _need(value: Any, label: str, name: str) -> Any:
    if value is None or _s(value) == "":
        raise FeedSkip(f"{label}: нет {name}")
    return value


def render_yandex(
    target_settings: dict[str, Any],
    units: list[dict[str, Any]],
    prices: dict[int, list[dict[str, Any]]],
    photos: dict[int, list[dict[str, Any]]],
    videos: dict[int, list[dict[str, Any]]],
    *,
    min_objects: int = 1,
    image_base_url: str | None = None,
    image_root: str | Path | None = None,
    commercial: bool = False,
) -> tuple[bytes, int, list[dict[str, Any]]]:
    root = ET.Element(f"{{{YANDEX_NS}}}realty-feed")
    _yadd(root, "generation-date", _now())
    skipped: list[dict[str, Any]] = []
    count = 0
    platform_ids = target_settings.get("_platform_ids") or {}
    agent_settings = target_settings.get("sales_agent") or {}
    allowed = [str(h).lower() for h in target_settings.get("allowed_video_hosts", [])]
    for unit in units:
        unit_id = unit.get("id")
        label = f"кв. {_s(unit.get('apartment_number')) or _s(unit.get('external_id'))}"
        try:
            status_value = _status_value(unit, target_settings)
            if status_value in {"exclude", "excluded"}:
                raise FeedSkip(f"{label}: статус исключён")
            external_id = _s(_need(unit.get("external_id"), label, "ExternalId"))
            description = _description(unit, html=True)
            if len(description) < 15:
                raise FeedSkip(f"{label}: описание короче 15 символов")
            price = _price(unit, prices.get(unit_id, []))
            if price is None or price <= 0:
                raise FeedSkip(f"{label}: нет цены")
            area = _decimal(unit.get("area_total"))
            if area is None or area <= 0:
                raise FeedSkip(f"{label}: нет площади")
            images = _yandex_images(photos.get(unit_id, []), image_base_url, image_root)
            if not images:
                raise FeedSkip(f"{label}: нет изображений")
            floor = _int(unit.get("floor"))
            if floor is None:
                raise FeedSkip(f"{label}: нет этажа")
            lat = _decimal(unit.get("latitude") if unit.get("latitude") is not None else unit.get("building_latitude"))
            lng = _decimal(unit.get("longitude") if unit.get("longitude") is not None else unit.get("building_longitude"))

            offer = _yadd(root, "offer")
            offer.set("internal-id", external_id)
            _yadd(offer, "type", "продажа")
            _yadd(offer, "creation-date", _now())
            if commercial:
                _yadd(offer, "category", "commercial")
                _yadd(offer, "commercial-type", _s(unit.get("commercial_type")) or "free purpose")
            else:
                _yadd(offer, "category", _s(target_settings.get("category")) or "квартира")
                _yadd(offer, "property-type", _s(target_settings.get("property_type")) or "жилая")
                _yadd(offer, "deal-status", _s(target_settings.get("deal_status")) or "продажа от застройщика")
            decoration = _decoration_ru(unit)
            if decoration:
                _yadd(offer, "renovation", decoration)
            location = _yadd(offer, "location")
            _yadd(location, "country", "Россия")
            _yadd(location, "locality-name", _s(target_settings.get("locality_name")) or _s(unit.get("jk_address")) or "Щелково, Советская, 60")
            _yadd(location, "region", _s(target_settings.get("region")) or "Московская область")
            _yadd(location, "district", _s(target_settings.get("district")))
            if lat is not None and lng is not None:
                _yadd(location, "latitude", _fmt(lat))
                _yadd(location, "longitude", _fmt(lng))
            _yadd(location, "address", _s(target_settings.get("address")) or _s(unit.get("building_address")) or "Советская, 60")
            price_node = _yadd(offer, "price")
            _yadd(price_node, "value", _fmt(price))
            _yadd(price_node, "currency", _s(target_settings.get("currency")) or "RUB")
            agent = _yadd(offer, "sales-agent")
            _yadd(agent, "category", _s(agent_settings.get("category")) or "developer")
            _yadd(agent, "phone", _s(agent_settings.get("phone")))
            _yadd(agent, "url", _s(agent_settings.get("url")))
            _yadd(agent, "name", _s(agent_settings.get("name")))
            _yadd(agent, "organization", _s(agent_settings.get("organization")))
            _yadd(agent, "email", _s(agent_settings.get("email")))
            if agent_settings.get("photo"):
                _yadd(agent, "photo", public_image_url(image_base_url, _s(agent_settings.get("photo"))))
            area_node = _yadd(offer, "area")
            _yadd(area_node, "value", _fmt(area))
            _yadd(area_node, "unit", "кв. м")
            for image in images:
                _yadd(offer, "image", image)
            _yadd(offer, "description", description)
            if not commercial:
                _yadd(offer, "last-update-date", _now())
                living = _decimal(unit.get("area_living"))
                kitchen = _decimal(unit.get("area_kitchen"))
                if living is not None and living > 0:
                    node = _yadd(offer, "living-space")
                    _yadd(node, "value", _fmt(living))
                    _yadd(node, "unit", "кв. м")
                if kitchen is not None and kitchen > 0:
                    node = _yadd(offer, "kitchen-space")
                    _yadd(node, "value", _fmt(kitchen))
                    _yadd(node, "unit", "кв. м")
                bathroom = _yandex_bathroom(unit)
                if bathroom:
                    _yadd(offer, "bathroom-unit", bathroom)
                _yadd(offer, "balcony", _yandex_balcony(unit))
                if _s(unit.get("windows_view")):
                    _yadd(offer, "window-view", _s(unit.get("windows_view")))
                _yadd(offer, "open-plan", "1" if _bool(unit.get("is_free_layout")) else "0")
                _yadd(offer, "new-flat", "1")
                _yadd(offer, "apartments", "true" if _bool(unit.get("is_apartments")) else "false")
                rooms = _int(unit.get("rooms"))
                if rooms is not None:
                    _yadd(offer, "rooms", rooms)
            _yadd(offer, "floor", floor)
            floors_total = (
                _int(unit.get("building_floors_count")) if commercial else _int(unit.get("floors_count"))
            ) or _int(target_settings.get("building_floors"))
            if floors_total:
                _yadd(offer, "floors-total", floors_total)
            _yadd(offer, "building-name", _s(target_settings.get("building_name")) or _s(unit.get("building_name")) or "River House")
            if _s(target_settings.get("building_section")):
                _yadd(offer, "building-section", _s(target_settings.get("building_section")))
            built_year = _int(target_settings.get("built_year")) or _int(unit.get("completion_year"))
            if built_year:
                _yadd(offer, "built-year", built_year)
            ready_quarter = _int(target_settings.get("ready_quarter")) or _int(unit.get("completion_quarter"))
            if ready_quarter:
                _yadd(offer, "ready-quarter", ready_quarter)
            if not commercial:
                building_id = _s(platform_ids.get("jk"))
                if building_id:
                    _yadd(offer, "yandex-building-id", building_id)
            house_id = _s(platform_ids.get("building")) or _s(target_settings.get("yandex_house_id"))
            if house_id:
                _yadd(offer, "yandex-house-id", house_id)
            _yadd(offer, "building-state", _s(target_settings.get("building_state")) or "hand-over")
            if target_settings.get("include_videos", True):
                video_url = _first_video_url(videos.get(unit_id, []), target_settings)
                if video_url:
                    video = _yadd(offer, "video-review")
                    _yadd(video, "youtube-video-review-url", video_url)
            count += 1
        except FeedSkip as exc:
            skipped.append(_common_skip(unit, str(exc)))
            log.warning("yandex skip %s", exc)
    if count < min_objects:
        reasons = "; ".join(item["reason"] for item in skipped[:10])
        raise FeedBuildError(f"Яндекс: объектов {count}, минимум {min_objects}; причины: {reasons}")
    data = ET.tostring(root, encoding="UTF-8", xml_declaration=True)
    _validate_yandex(data, min_objects)
    return data, count, skipped


def _validate_yandex(data: bytes, min_objects: int) -> None:
    root = ET.fromstring(data)
    ns = f"{{{YANDEX_NS}}}"
    offers = root.findall(ns + "offer")
    errors: list[str] = []
    if root.tag != ns + "realty-feed":
        errors.append("не realty-feed")
    if len(offers) < min_objects:
        errors.append(f"offers={len(offers)}, min={min_objects}")
    ids: set[str] = set()
    for index, offer in enumerate(offers, start=1):
        ext = offer.get("internal-id") or ""
        if not ext or ext in ids:
            errors.append(f"offer #{index}: пустой/дублирующийся internal-id")
        ids.add(ext)
        for tag in ("type", "category", "location", "price", "sales-agent", "area", "description", "image", "floor", "building-name"):
            if offer.find(ns + tag) is None:
                errors.append(f"offer {ext}: нет {tag}")
        price = offer.findtext(ns + "price/" + ns + "value")
        try:
            if price is None or Decimal(price) <= 0:
                errors.append(f"offer {ext}: цена <= 0")
        except Exception:  # noqa: BLE001
            errors.append(f"offer {ext}: цена не число")
    if errors:
        raise FeedBuildError("; ".join(errors[:25]))


def render_avito(
    target_settings: dict[str, Any],
    units: list[dict[str, Any]],
    prices: dict[int, list[dict[str, Any]]],
    photos: dict[int, list[dict[str, Any]]],
    videos: dict[int, list[dict[str, Any]]],
    *,
    min_objects: int = 1,
    image_base_url: str | None = None,
    image_root: str | Path | None = None,
    commercial: bool = False,
) -> tuple[bytes, int, list[dict[str, Any]]]:
    root = ET.Element("Ads", {"formatVersion": "3", "target": "Avito.ru"})
    skipped: list[dict[str, Any]] = []
    count = 0
    platform_ids = target_settings.get("_platform_ids") or {}
    for unit in units:
        unit_id = unit.get("id")
        label = f"кв. {_s(unit.get('apartment_number')) or _s(unit.get('external_id'))}"
        try:
            status_value = _status_value(unit, target_settings)
            if status_value in {"exclude", "excluded"}:
                raise FeedSkip(f"{label}: статус исключён")
            external_id = _s(_need(unit.get("external_id"), label, "Id"))
            price = _price(unit, prices.get(unit_id, []))
            if price is None or price <= 0:
                raise FeedSkip(f"{label}: нет цены")
            area = _decimal(unit.get("area_total"))
            if area is None or area <= 0:
                raise FeedSkip(f"{label}: нет площади")
            description = _description(unit, html=True)
            if len(description) < 15:
                raise FeedSkip(f"{label}: описание короче 15")
            floor = _int(unit.get("floor"))
            if floor is None:
                raise FeedSkip(f"{label}: нет этажа")
            images = _photo_urls(
                photos.get(unit_id, []), image_base_url, image_root,
                layout_only=commercial,
            )
            if not images:
                raise FeedSkip(f"{label}: нет изображений")
            ad = _add(root, "Ad")
            _add(ad, "Id", external_id)
            _add(ad, "ContactMethod", _s(target_settings.get("contact_method")) or "По телефону")
            _add(ad, "ManagerName", _s(target_settings.get("manager_name")) or "Отдел продаж")
            _add(ad, "ContactPhone", _s(target_settings.get("contact_phone")))
            _add(ad, "Category", _s(target_settings.get("category")) or ("Коммерческая недвижимость" if commercial else "Квартиры"))
            _add(ad, "OperationType", _s(target_settings.get("operation_type")) or "Продам")
            _add(ad, "PropertyRights", _s(target_settings.get("property_rights")) or ("Собственник" if commercial else "Застройщик"))
            _add(ad, "Address", _s(target_settings.get("address")) or _s(unit.get("building_address")))
            if commercial:
                lat = _decimal(unit.get("latitude") if unit.get("latitude") is not None else unit.get("building_latitude"))
                lng = _decimal(unit.get("longitude") if unit.get("longitude") is not None else unit.get("building_longitude"))
                if lat is not None and lng is not None:
                    _add(ad, "Latitude", _fmt(lat))
                    _add(ad, "Longitude", _fmt(lng))
            _add(ad, "Description", description)
            _add(ad, "Price", _fmt(price))
            _add(ad, "Square", _fmt(area))
            _add(ad, "Decoration", DECORATION_AVITO.get(_s(unit.get("decoration")).lower()) or "Без отделки")
            _add(ad, "Floor", floor)
            if commercial:
                _add(ad, "ParkingType", _s(unit.get("object_parking_type")) or _s(target_settings.get("parking_type")) or "В здании")
            images_node = _add(ad, "Images")
            for image in images:
                _add(images_node, "Image", image)
            if commercial:
                _add(ad, "AdStatus", _s(target_settings.get("ad_status")) or "Free")
                _add(ad, "ObjectType", _s(unit.get("object_type")) or "Помещение свободного назначения")
                _add(ad, "Title", _s(unit.get("title")) or _s(unit.get("apartment_number")) or external_id)
                _add(ad, "PriceType", _s(unit.get("price_type")) or _s(target_settings.get("price_type")) or "за все")
                _add(ad, "BuildingType", _s(unit.get("building_type")) or _s(target_settings.get("building_type")) or "Жилой дом")
                _add(ad, "Entrance", _s(unit.get("entrance")) or _s(target_settings.get("entrance")) or "С улицы")
                _add(ad, "Layout", _s(unit.get("layout")) or _s(target_settings.get("layout")) or "Открытая")
                _add(ad, "TransactionType", _s(unit.get("transaction_type")) or _s(target_settings.get("transaction_type")) or "Продажа")
            else:
                _add(ad, "Status", _s(target_settings.get("status")) or "Квартира")
                _add(ad, "MarketType", _s(target_settings.get("market_type")) or "Новостройка")
                new_dev = _s(platform_ids.get("jk")) or _s(target_settings.get("new_development_id"))
                if new_dev:
                    _add(ad, "NewDevelopmentId", new_dev)
                rooms = _int(unit.get("rooms"))
                if rooms is not None:
                    _add(ad, "Rooms", rooms)
                if _int(unit.get("completion_year")):
                    _add(ad, "BuiltYear", _int(unit.get("completion_year")))
                if _decimal(unit.get("area_kitchen")) is not None:
                    _add(ad, "KitchenSpace", _fmt(unit.get("area_kitchen")))
                if _decimal(unit.get("area_living")) is not None:
                    _add(ad, "LivingSpace", _fmt(unit.get("area_living")))
                if _int(unit.get("floors_count")):
                    _add(ad, "Floors", _int(unit.get("floors_count")))
                _add(ad, "HouseType", _s(target_settings.get("house_type")) or "Монолитно-кирпичный")
                bathroom_node = _add(ad, "BathroomMulti")
                _add(bathroom_node, "Option", _avito_bathroom(unit))
                _add(ad, "DealType", _s(target_settings.get("deal_type")) or "ДКП")
                _add(ad, "AdStatus", _s(target_settings.get("ad_status")) or "Free")
                if target_settings.get("include_videos", True):
                    video_url = _first_video_url(videos.get(unit_id, []), target_settings)
                    if video_url:
                        _add(ad, "VideoURL", video_url)
                if _s(unit.get("room_type")):
                    room_type = _add(ad, "RoomType")
                    _add(room_type, "Option", _s(unit.get("room_type")))
                balcony = _avito_balcony(unit)
                if balcony:
                    balcony_node = _add(ad, "BalconyOrLoggiaMulti")
                    _add(balcony_node, "Option", balcony)
            count += 1
        except FeedSkip as exc:
            skipped.append(_common_skip(unit, str(exc)))
            log.warning("avito skip %s", exc)
    if count < min_objects:
        reasons = "; ".join(item["reason"] for item in skipped[:10])
        raise FeedBuildError(f"Авито: объектов {count}, минимум {min_objects}; причины: {reasons}")
    data = ET.tostring(root, encoding="UTF-8", xml_declaration=True)
    _validate_avito(data, min_objects)
    return data, count, skipped


def _validate_avito(data: bytes, min_objects: int) -> None:
    root = ET.fromstring(data)
    ads = root.findall("Ad")
    errors: list[str] = []
    if root.tag != "Ads" or root.attrib.get("target") != "Avito.ru":
        errors.append("не Ads/Avito.ru")
    if len(ads) < min_objects:
        errors.append(f"Ad={len(ads)}, min={min_objects}")
    ids: set[str] = set()
    for ad in ads:
        ext = ad.findtext("Id") or ""
        if not ext or ext in ids:
            errors.append(f"Ad {ext}: пустой/дублирующийся Id")
        ids.add(ext)
        for tag in ("Category", "Description", "Price", "Square", "Images", "AdStatus"):
            if ad.find(tag) is None:
                errors.append(f"Ad {ext}: нет {tag}")
    if errors:
        raise FeedBuildError("; ".join(errors[:25]))


def render_cian_commercial(
    target_settings: dict[str, Any],
    units: list[dict[str, Any]],
    prices: dict[int, list[dict[str, Any]]],
    photos: dict[int, list[dict[str, Any]]],
    videos: list[dict[str, Any]] | dict[int, list[dict[str, Any]]],
    *,
    min_objects: int = 1,
    image_base_url: str | None = None,
    image_root: str | Path | None = None,
) -> tuple[bytes, int, list[dict[str, Any]]]:
    root = ET.Element("feed")
    _add(root, "feed_version", "2")
    skipped: list[dict[str, Any]] = []
    count = 0
    phone = _phone_pair(target_settings.get("sales_phone") or "9262683627")
    if phone is None:
        raise FeedBuildError("Циан-коммерция: не удалось разобрать телефон")
    for unit in units:
        unit_id = unit.get("id")
        label = f"помещение {_s(unit.get('external_id'))}"
        try:
            if _status_value(unit, target_settings) in {"exclude", "excluded"}:
                raise FeedSkip(f"{label}: статус исключён")
            external_id = _s(_need(unit.get("external_id"), label, "ExternalId"))
            description = sanitize_description(unit.get("description"))
            if len(description) < 15:
                raise FeedSkip(f"{label}: описание короче 15")
            price = _price(unit, prices.get(unit_id, []))
            if price is None or price <= 0:
                raise FeedSkip(f"{label}: нет цены")
            area = _decimal(unit.get("area_total"))
            if area is None or area <= 0:
                raise FeedSkip(f"{label}: нет площади")
            floor = _int(unit.get("floor"))
            if floor is None:
                raise FeedSkip(f"{label}: нет этажа")
            selected_videos = videos.get(unit_id, []) if isinstance(videos, dict) else []
            images = _photo_urls(photos.get(unit_id, []), image_base_url, image_root)
            if target_settings.get("require_media", True) and not images:
                raise FeedSkip(f"{label}: нет изображений")
            obj = _add(root, "object")
            _add(obj, "Category", "freeAppointmentObjectSale")
            _add(obj, "Description", description)
            _add(obj, "Address", _s(target_settings.get("address")) or _s(unit.get("building_address")))
            _add(obj, "ExternalId", external_id)
            phones = _add(obj, "Phones")
            phone_schema = _add(phones, "PhoneSchema")
            _add(phone_schema, "CountryCode", phone[0])
            _add(phone_schema, "Number", phone[1])
            _add(obj, "TotalArea", _fmt(area))
            booking = _add(obj, "Booking")
            status = _status_value(unit, target_settings)
            _add(booking, "Status", status if status in {"free", "booked"} else "free")
            layout, selected = _select_media(_usable_photos(photos.get(unit_id, []), image_base_url, image_root))
            if layout:
                node = _add(obj, "LayoutPhoto")
                _add(node, "FullUrl", public_image_url(image_base_url, _s(layout.get("url"))))
                _add(node, "IsDefault", "1")
            if selected:
                node = _add(obj, "Photos")
                for photo in selected:
                    schema = _add(node, "PhotoSchema")
                    _add(schema, "FullUrl", public_image_url(image_base_url, _s(photo.get("url"))))
                    _add(schema, "IsDefault", "0")
            _add(obj, "FloorNumber", floor)
            if _s(unit.get("decoration")):
                decoration = _map(unit.get("decoration"), DECORATION_MAP)
                if decoration:
                    _add(obj, "Decoration", decoration)
            building = _add(obj, "Building")
            _add(building, "Name", _s(target_settings.get("building_name")) or _s(unit.get("building_name")) or "River House")
            floors = _int(unit.get("building_floors_count")) or _int(target_settings.get("building_floors"))
            if floors:
                _add(building, "FloorsCount", floors)
            _add(building, "Developer", _s(target_settings.get("developer")) or _s(unit.get("jk_developer")))
            bargain = _add(obj, "BargainTerms")
            _add(bargain, "Price", _fmt(price))
            _add(bargain, "currency", "rur")
            _add(bargain, "VatType", _s(unit.get("vat_type")) or _s(target_settings.get("vat_type")) or "included")
            speciality = _s(unit.get("speciality")) or "Свободное назначение"
            speciality_node = _add(obj, "Speciality")
            types = _add(speciality_node, "Types")
            _add(types, "String", speciality)
            allowed = [str(h).lower() for h in target_settings.get("allowed_video_hosts", [])]
            if target_settings.get("include_videos", True):
                for video in selected_videos:
                    url = _s(video.get("url"))
                    if url and (not allowed or _video_host_allowed(url, allowed)):
                        videos_node = _add(obj, "Videos")
                        schema = _add(videos_node, "VideoSchema")
                        _add(schema, "Url", url)
                        break
            count += 1
        except FeedSkip as exc:
            skipped.append(_common_skip(unit, str(exc)))
            log.warning("cian commercial skip %s", exc)
    if count < min_objects:
        reasons = "; ".join(item["reason"] for item in skipped[:10])
        raise FeedBuildError(f"Циан-коммерция: объектов {count}, минимум {min_objects}; причины: {reasons}")
    data = ET.tostring(root, encoding="UTF-8", xml_declaration=True)
    _validate_cian_commercial(data, min_objects)
    return data, count, skipped


def _validate_cian_commercial(data: bytes, min_objects: int) -> None:
    root = ET.fromstring(data)
    objects = root.findall("object")
    errors: list[str] = []
    if root.findtext("feed_version") != "2":
        errors.append("feed_version != 2")
    if len(objects) < min_objects:
        errors.append(f"object={len(objects)}, min={min_objects}")
    ids: set[str] = set()
    for obj in objects:
        ext = obj.findtext("ExternalId") or ""
        if not ext or ext in ids:
            errors.append(f"object {ext}: пустой/дублирующийся ExternalId")
        ids.add(ext)
        for tag in ("Category", "Description", "Address", "ExternalId", "Phones", "TotalArea", "Booking", "FloorNumber", "Building", "BargainTerms", "Speciality"):
            if obj.find(tag) is None:
                errors.append(f"object {ext}: нет {tag}")
        if obj.findtext("Category") != "freeAppointmentObjectSale":
            errors.append(f"object {ext}: неверная Category")
    if errors:
        raise FeedBuildError("; ".join(errors[:25]))


def render_domclick(
    target_settings: dict[str, Any],
    units: list[dict[str, Any]],
    prices: dict[int, list[dict[str, Any]]],
    photos: dict[int, list[dict[str, Any]]],
    videos: dict[int, list[dict[str, Any]]],
    *,
    min_objects: int = 1,
    image_base_url: str | None = None,
    image_root: str | Path | None = None,
) -> tuple[bytes, int, list[dict[str, Any]]]:
    complex_settings = target_settings.get("complex") or {}
    if not complex_settings:
        raise FeedBuildError("ДомКлик: в feed_targets.settings нет complex")
    root = ET.Element("complexes")
    complex_node = _add(root, "complex")
    _add(complex_node, "id", complex_settings.get("id") or "")
    _add(complex_node, "name", complex_settings.get("name") or "River House")
    _add(complex_node, "latitude", complex_settings.get("latitude") or "")
    _add(complex_node, "longitude", complex_settings.get("longitude") or "")
    _add(complex_node, "address", complex_settings.get("address") or "")
    images_node = _add(complex_node, "images")
    for image in complex_settings.get("images") or []:
        _add(images_node, "image", public_image_url(image_base_url, _s(image)))
    desc = complex_settings.get("description_main") or {}
    desc_node = _add(complex_node, "description_main")
    _add(desc_node, "title", desc.get("title") or "")
    _add(desc_node, "text", desc.get("text") or "")
    infrastructure = complex_settings.get("infrastructure") or {}
    infra_node = _add(complex_node, "infrastructure")
    for key in ("parking", "security", "sports_ground", "playground"):
        _add(infra_node, key, infrastructure.get(key) or "")
    videos_node = _add(complex_node, "videos")
    for video in complex_settings.get("videos") or []:
        node = _add(videos_node, "video")
        _add(node, "type", video.get("type") or "")
        _add(node, "url", video.get("url") or "")
    profits_node = _add(complex_node, "profits_main")
    for profit in complex_settings.get("profits_main") or []:
        node = _add(profits_node, "profit_main")
        _add(node, "title", profit.get("title") or "")
        _add(node, "text", profit.get("text") or "")
        _add(node, "image", public_image_url(image_base_url, _s(profit.get("image"))))
    sales_info = complex_settings.get("sales_info") or {}
    sales_node = _add(complex_node, "sales_info")
    for key in ("sales_phone", "sales_address", "sales_latitude", "sales_longitude", "timezone"):
        _add(sales_node, key, sales_info.get(key) or "")
    work_days_node = _add(sales_node, "work_days")
    for day in sales_info.get("work_days") or []:
        wd = _add(work_days_node, "work_day")
        _add(wd, "day", day.get("day") or "")
        _add(wd, "open_at", day.get("open_at") or "")
        _add(wd, "close_at", day.get("close_at") or "")
    developer = complex_settings.get("developer") or {}
    dev_node = _add(complex_node, "developer")
    _add(dev_node, "logo", public_image_url(image_base_url, _s(developer.get("logo"))))
    _add(dev_node, "id", developer.get("id") or "")
    _add(dev_node, "name", developer.get("name") or "")
    _add(dev_node, "site", developer.get("site") or "")
    buildings_node = _add(complex_node, "buildings")
    building_node = _add(buildings_node, "building")
    building = complex_settings.get("building") or {}
    sample = units[0] if units else {}
    _add(building_node, "id", building.get("id") or "")
    _add(building_node, "fz_214", building.get("fz_214") or "")
    _add(building_node, "name", _s(sample.get("building_name")) or building.get("name") or "")
    _add(building_node, "floors", _int(sample.get("floors_count")) or building.get("floors") or "")
    _add(building_node, "building_state", building.get("building_state") or "")
    _add(building_node, "built_year", _int(sample.get("completion_year")) or building.get("built_year") or "")
    _add(building_node, "ready_quarter", _int(sample.get("completion_quarter")) or building.get("ready_quarter") or "")
    _add(building_node, "building_type", building.get("building_type") or "")
    _add(building_node, "image", public_image_url(image_base_url, _s(building.get("image"))))
    flats_node = _add(building_node, "flats")

    skipped: list[dict[str, Any]] = []
    count = 0
    for unit in units:
        unit_id = unit.get("id")
        label = f"кв. {_s(unit.get('apartment_number'))}"
        try:
            if _status_value(unit, target_settings) in {"exclude", "excluded"}:
                raise FeedSkip(f"{label}: статус исключён")
            external_id = _s(_need(unit.get("external_id"), label, "flat_id"))
            apartment = _s(_need(unit.get("apartment_number"), label, "apartment"))
            price = _price(unit, prices.get(unit_id, []))
            if price is None or price <= 0:
                raise FeedSkip(f"{label}: нет цены")
            area = _decimal(unit.get("area_total"))
            if area is None or area <= 0:
                raise FeedSkip(f"{label}: нет площади")
            plans = _photo_urls(
                photos.get(unit_id, []), image_base_url, image_root, all_layouts=True
            )
            if not plans:
                raise FeedSkip(f"{label}: нет планировок")
            flat = _add(flats_node, "flat")
            _add(flat, "flat_id", external_id)
            _add(flat, "apartment", apartment)
            _add(flat, "floor", _int(unit.get("floor")))
            _add(flat, "room", _int(unit.get("rooms")))
            plans_node = _add(flat, "plans")
            for plan in plans:
                _add(plans_node, "plan", plan)
            _add(flat, "balcony", _int(unit.get("balconies")) or 0)
            _add(flat, "loggia", _int(unit.get("loggias")) or 0)
            _add(flat, "renovation", _decoration_ru(unit) or "без отделки")
            _add(flat, "price", _fmt(price))
            _add(flat, "area", _fmt(area))
            _add(flat, "kitchen_area", _fmt(unit.get("area_kitchen")))
            _add(flat, "living_area", _fmt(unit.get("area_living")))
            _add(flat, "window_view", _s(unit.get("windows_view")))
            _add(flat, "bathroom", _domclick_bathroom(unit))
            _add(flat, "housing_type", "0")
            count += 1
        except FeedSkip as exc:
            skipped.append(_common_skip(unit, str(exc)))
            log.warning("domclick skip %s", exc)
    if count < min_objects:
        reasons = "; ".join(item["reason"] for item in skipped[:10])
        raise FeedBuildError(f"ДомКлик: квартир {count}, минимум {min_objects}; причины: {reasons}")
    data = ET.tostring(root, encoding="UTF-8", xml_declaration=True)
    _validate_domclick(data, min_objects)
    return data, count, skipped


def _validate_domclick(data: bytes, min_objects: int) -> None:
    root = ET.fromstring(data)
    errors: list[str] = []
    complex_node = root.find("complex")
    if complex_node is None:
        raise FeedBuildError("ДомКлик: нет complex")
    flats = complex_node.findall("buildings/building/flats/flat")
    if len(flats) < min_objects:
        errors.append(f"flat={len(flats)}, min={min_objects}")
    ids: set[str] = set()
    for flat in flats:
        ext = flat.findtext("flat_id") or ""
        if not ext or ext in ids:
            errors.append(f"flat {ext}: пустой/дублирующийся flat_id")
        ids.add(ext)
        if not flat.findall("plans/plan"):
            errors.append(f"flat {ext}: нет планировок")
        if flat.findtext("price") is None or flat.findtext("area") is None:
            errors.append(f"flat {ext}: нет цены/площади")
    if errors:
        raise FeedBuildError("; ".join(errors[:25]))


def render_domrf_empty(
    target_settings: dict[str, Any],
    units: list[dict[str, Any]],
    prices: dict[int, list[dict[str, Any]]],
    photos: dict[int, list[dict[str, Any]]],
    videos: dict[int, list[dict[str, Any]]],
    *,
    min_objects: int = 0,
    image_base_url: str | None = None,
    image_root: str | Path | None = None,
) -> tuple[bytes, int, list[dict[str, Any]]]:
    root = ET.Element("complexes")
    data = ET.tostring(root, encoding="UTF-8", xml_declaration=True)
    return data, 0, []


def render_yandex_empty(
    target_settings: dict[str, Any],
    units: list[dict[str, Any]],
    prices: dict[int, list[dict[str, Any]]],
    photos: dict[int, list[dict[str, Any]]],
    videos: dict[int, list[dict[str, Any]]],
    *,
    min_objects: int = 0,
    image_base_url: str | None = None,
    image_root: str | Path | None = None,
) -> tuple[bytes, int, list[dict[str, Any]]]:
    root = ET.Element(f"{{{YANDEX_NS}}}realty-feed")
    _yadd(root, "generation-date", _now())
    data = ET.tostring(root, encoding="UTF-8", xml_declaration=True)
    return data, 0, []


def render_csv(
    target_settings: dict[str, Any],
    units: list[dict[str, Any]],
    prices: dict[int, list[dict[str, Any]]],
    photos: dict[int, list[dict[str, Any]]],
    videos: dict[int, list[dict[str, Any]]],
    *,
    min_objects: int = 1,
    image_base_url: str | None = None,
    image_root: str | Path | None = None,
) -> tuple[bytes, int, list[dict[str, Any]]]:
    """CSV-таблица в формате выгрузки подрядчика (103 колонки).

    Сырые значения хранятся в units.source_csv; актуальные ключевые поля
    (ID, цена, площадь, этаж, комнатность, тип комнат, статус, видео)
    перезаписываются из БД. Строки с объектами без изображения не попадают.
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(CSV_COLUMNS)
    skipped: list[dict[str, Any]] = []
    count = 0
    for unit in units:
        unit_id = unit.get("id")
        label = f"кв. {_s(unit.get('apartment_number'))}"
        try:
            if _status_value(unit, target_settings) in {"exclude", "excluded"}:
                raise FeedSkip(f"{label}: статус исключён")
            if target_settings.get("require_media") and not _usable_photos(
                photos.get(unit_id, []), image_base_url, image_root
            ):
                raise FeedSkip(f"{label}: нет изображений")
            row = dict(unit.get("source_csv") or {})
            price = _price(unit, prices.get(unit_id, []))
            area = _decimal(unit.get("area_total"))
            status = _s(unit.get("status"))
            video = _first_video_url(videos.get(unit_id, []), target_settings)
            if row:
                # Сырые значения используем только для колонок, которых нет в
                # нашей БД/листе. Ключевые поля всегда берём из актуальной БД.
                row["ID помещения"] = _s(unit.get("external_id"))
                row["Номер помещения"] = _s(unit.get("apartment_number"))
                row["Цена"] = _fmt(price) if price is not None else row.get("Цена", "")
                row["Описание"] = _s(unit.get("description")) or row.get("Описание", "")
                row["Этаж"] = _fmt(unit.get("floor")) or row.get("Этаж", "")
                row["Площадь, м2"] = _csv_num(area) if area is not None else row.get("Площадь, м2", "")
                row["Кол-во комнат"] = _fmt(unit.get("rooms")) or row.get("Кол-во комнат", "")
                row["Тип комнат"] = _s(unit.get("room_type")) or row.get("Тип комнат", "")
                row["Статус"] = {
                    "free": "Свободно",
                    "booked": "Забронировано",
                    "sold": "Продано",
                    "second_phase": "2 очередь",
                    "archive": "Архив",
                }.get(status, row.get("Статус", ""))
                row["YouTube ссылка"] = video or row.get("YouTube ссылка", "")
                row["Площадь без балконов / лоджий"] = (
                    _csv_num(unit.get("area_without_balcony"))
                    or row.get("Площадь без балконов / лоджий", "")
                )
            else:
                row = {
                    "ID помещения": _s(unit.get("external_id")),
                    "Номер помещения": _s(unit.get("apartment_number")),
                    "Цена": _fmt(price) if price is not None else "",
                    "Описание": _s(unit.get("description")),
                    "Этаж": _fmt(unit.get("floor")) or "",
                    "Площадь, м2": _fmt(area) if area is not None else "",
                    "Кол-во комнат": _fmt(unit.get("rooms")) or "",
                    "Тип комнат": _s(unit.get("room_type")),
                    "Статус": "Свободно" if status == "free" else "",
                    "YouTube ссылка": video,
                }
            writer.writerow(["" if row.get(column) is None else row.get(column) for column in CSV_COLUMNS])
            count += 1
        except FeedSkip as exc:
            skipped.append(_common_skip(unit, str(exc)))
            log.warning("csv skip %s", exc)
    if count < min_objects:
        reasons = "; ".join(item["reason"] for item in skipped[:10])
        raise FeedBuildError(f"CSV: строк {count}, минимум {min_objects}; причины: {reasons}")
    data = buffer.getvalue().encode("utf-8-sig")
    return data, count, skipped


def render_platform_feed(
    target_code: str,
    target_settings: dict[str, Any],
    units: list[dict[str, Any]],
    prices: dict[int, list[dict[str, Any]]],
    photos: dict[int, list[dict[str, Any]]],
    videos: dict[int, list[dict[str, Any]]],
    *,
    min_objects: int = 1,
    image_base_url: str | None = None,
    image_root: str | Path | None = None,
) -> tuple[bytes, int, list[dict[str, Any]]]:
    common = dict(
        min_objects=min_objects,
        image_base_url=image_base_url,
        image_root=image_root,
    )
    if target_code in {"yandex", "yandex_commercial", "nmarket"}:
        return render_yandex(
            target_settings, units, prices, photos, videos,
            commercial=target_code == "yandex_commercial", **common,
        )
    if target_code in {"avito", "avito_commercial"}:
        return render_avito(
            target_settings, units, prices, photos, videos,
            commercial=target_code == "avito_commercial", **common,
        )
    if target_code == "cian_commercial":
        return render_cian_commercial(
            target_settings, units, prices, photos, videos, **common,
        )
    if target_code == "domclick":
        return render_domclick(
            target_settings, units, prices, photos, videos, **common,
        )
    if target_code == "domrf":
        return render_domrf_empty(
            target_settings, units, prices, photos, videos, **common,
        )
    if target_code == "domclick_ready":
        return render_yandex_empty(
            target_settings, units, prices, photos, videos, **common,
        )
    if target_code == "csv":
        return render_csv(
            target_settings, units, prices, photos, videos, **common,
        )
    raise FeedBuildError(f"для цели {target_code!r} нет рендерера")
