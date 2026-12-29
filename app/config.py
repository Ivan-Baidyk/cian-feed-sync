"""Настройки сервиса. Читаются из окружения, без внешних зависимостей."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    return value if value not in (None, "") else default


@dataclass
class Settings:
    # источник
    spreadsheet_id: str | None = _env("SPREADSHEET_ID")
    sheet_name: str = _env("SHEET_NAME", "Прайс с индикаторами") or "Прайс с индикаторами"
    header_row: int = int(_env("HEADER_ROW", "1") or 1)

    # sheets-proxy
    sheets_proxy_url: str = _env("SHEETS_PROXY_URL", "http://sheets-proxy:5000") or ""
    sheets_api_key: str = _env("SHEETS_API_KEY", "") or ""

    # БД
    database_url: str = _env("DATABASE_URL", "") or ""

    # приложение
    app_api_key: str = _env("APP_API_KEY", "") or ""
    mapping_path: Path = field(default_factory=lambda: BASE_DIR / "mapping.json")
    legacy_map_path: Path = field(default_factory=lambda: BASE_DIR / "legacy_map.json")
    dry_run: bool = (_env("DRY_RUN", "0") or "0") == "1"
    max_errors_ratio: float = float(_env("MAX_ERRORS_RATIO", "0.2") or 0.2)
    request_timeout: int = int(_env("REQUEST_TIMEOUT", "60") or 60)

    # планировщик
    sync_interval_minutes: int = int(_env("SYNC_INTERVAL_MINUTES", "15") or 0)
    sync_on_start: bool = (_env("SYNC_ON_START", "1") or "1") == "1"

    # сборка XML-фида
    feed_enabled: bool = (_env("FEED_ENABLED", "0") or "0") == "1"
    feed_target_code: str = _env("FEED_TARGET_CODE", "cian") or "cian"
    feed_output_path: Path = field(
        default_factory=lambda: Path(
            _env("FEED_OUTPUT_PATH", "/srv/feeds/cian/river-house.xml")
            or "/srv/feeds/cian/river-house.xml"
        )
    )
    feed_min_objects: int = int(_env("FEED_MIN_OBJECTS", "1") or 1)
    feed_xsd_path: str | None = _env("FEED_XSD_PATH")
    # Корень фидов: путь таргета url_path из feed_targets добавляется к нему.
    feed_root: Path = field(
        default_factory=lambda: Path(_env("FEED_ROOT", "/srv/feeds") or "/srv/feeds")
    )
    # Изображения для фида: если FEED_IMAGE_BASE_URL задан, ссылки переписываются
    # на корпоративный публичный путь, а файлы должны лежать в FEED_IMAGE_ROOT.
    feed_image_base_url: str | None = _env("FEED_IMAGE_BASE_URL")
    feed_image_root: Path = field(
        default_factory=lambda: Path(
            _env("FEED_IMAGE_ROOT", "/srv/feeds/images") or "/srv/feeds/images"
        )
    )


settings = Settings()
