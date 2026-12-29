"""Корпоративное зеркало изображений для XML-фида.

Исходные ссылки в БД могут указывать на profitbase-зеркало или на сайт.
Файлы складываются в FEED_IMAGE_ROOT в путь:

    <root>/<host>/<path>

Публичный URL для фида:

    <FEED_IMAGE_BASE_URL>/<host>/<path>

Зеркало запускается отдельным сервисом с host-network (у контейнера cian-sync
нет прямого доступа к внешним источникам изображений).
"""
from __future__ import annotations

import argparse
import logging
import os
import ssl
import tempfile
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import unquote, urlparse

log = logging.getLogger("cian-media")

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg"}


@dataclass
class MirrorResult:
    total: int = 0
    exists: int = 0
    downloaded: int = 0
    failed: int = 0
    bytes_downloaded: int = 0
    failures: list[dict[str, str]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "exists": self.exists,
            "downloaded": self.downloaded,
            "failed": self.failed,
            "bytes_downloaded": self.bytes_downloaded,
            "failures": self.failures,
        }


def _s(value: Any) -> str:
    return "" if value is None else str(value).strip()


def image_rel_path(url: str) -> str | None:
    """Относительный путь в зеркале: <host>/<path>."""
    parsed = urlparse(_s(url))
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    path = unquote(parsed.path)
    parts = [part for part in path.split("/") if part]
    if not parts or any(part in {".", ".."} for part in parts):
        return None
    host = parsed.hostname or parsed.netloc
    return "/".join([host.lower(), *parts])


def local_image_path(root: str | Path, url: str) -> Path | None:
    rel = image_rel_path(url)
    if not rel:
        return None
    base = Path(root).resolve()
    target = (base / rel).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        return None
    return target


def public_image_url(base_url: str | None, url: str) -> str:
    """Переписать ссылку на корпоративный путь, сохранив host и путь."""
    if not base_url:
        return url
    base = base_url.rstrip("/")
    if url.startswith(base + "/"):
        return url
    parsed = urlparse(_s(url))
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return url
    path = parsed.path.lstrip("/")
    if not path:
        return url
    host = (parsed.hostname or parsed.netloc).lower()
    return f"{base}/{host}/{path}"


def _download_one(url: str, target: Path, timeout: int, retries: int) -> tuple[int, str]:
    last_error = "unknown error"
    context = ssl.create_default_context()
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "cian-feed-media-mirror/1.0"}
            )
            with urllib.request.urlopen(req, timeout=timeout, context=context) as response:
                content_type = (response.headers.get("Content-Type") or "").lower()
                if content_type and not (content_type.startswith("image/") or "svg" in content_type or content_type.startswith("application/octet-stream")):
                    raise ValueError(f"неожиданный Content-Type: {content_type}")
                data = response.read()
            if not data:
                raise ValueError("пустой ответ")
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
            )
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(data)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.chmod(tmp_name, 0o644)
                os.replace(tmp_name, target)
            except Exception:
                try:
                    os.unlink(tmp_name)
                except FileNotFoundError:
                    pass
                raise
            return len(data), content_type
        except Exception as exc:  # noqa: BLE001
            last_error = f"{type(exc).__name__}: {exc}"
            if attempt < retries:
                time.sleep(1)
    raise RuntimeError(last_error)


def mirror_urls(
    root: str | Path,
    urls: Iterable[str],
    timeout: int = 60,
    retries: int = 2,
) -> MirrorResult:
    unique: list[str] = []
    seen: set[str] = set()
    for url in urls:
        value = _s(url)
        if value and value not in seen:
            seen.add(value)
            unique.append(value)

    result = MirrorResult(total=len(unique))
    for url in unique:
        target = local_image_path(root, url)
        if target is None:
            result.failed += 1
            result.failures.append({"url": url, "error": "не удалось построить путь"})
            continue
        if target.exists() and target.stat().st_size > 0:
            result.exists += 1
            continue
        try:
            size, content_type = _download_one(url, target, timeout, retries)
            result.downloaded += 1
            result.bytes_downloaded += size
            log.info("media downloaded: %s -> %s (%s, %s bytes)", url, target, content_type, size)
        except Exception as exc:  # noqa: BLE001
            result.failed += 1
            result.failures.append({"url": url, "error": str(exc)[:300]})
            log.warning("media download failed: %s: %s", url, exc)
    return result


def load_unit_photo_urls(database_url: str) -> list[str]:
    if not database_url:
        raise RuntimeError("DATABASE_URL не задан")
    import psycopg

    with psycopg.connect(database_url) as conn:
        rows = conn.execute(
            "SELECT DISTINCT url FROM cian.unit_photos WHERE url IS NOT NULL AND url <> '' ORDER BY url"
        ).fetchall()
    return [row[0] for row in rows]


def _is_image_url(value: str) -> bool:
    try:
        parsed = urlparse(value)
        if parsed.scheme not in ("http", "https"):
            return False
        return Path(parsed.path).suffix.lower() in IMAGE_EXTENSIONS
    except Exception:  # noqa: BLE001
        return False


def iter_image_urls(value: Any) -> Iterable[str]:
    """Рекурсивно собрать URL картинок из JSON-настроек таргета."""
    if isinstance(value, dict):
        for item in value.values():
            yield from iter_image_urls(item)
    elif isinstance(value, list):
        for item in value:
            yield from iter_image_urls(item)
    elif isinstance(value, str) and _is_image_url(value):
        yield value


def load_target_image_urls(database_url: str) -> list[str]:
    if not database_url:
        raise RuntimeError("DATABASE_URL не задан")
    import psycopg
    from psycopg.rows import dict_row

    with psycopg.connect(database_url, row_factory=dict_row) as conn:
        rows = conn.execute(
            "SELECT settings FROM cian.feed_targets WHERE enabled"
        ).fetchall()
    result: list[str] = []
    for row in rows:
        result.extend(iter_image_urls(row.get("settings") or {}))
    return sorted(set(result))


def mirror_all(settings: Any) -> MirrorResult:
    urls = list(dict.fromkeys(load_unit_photo_urls(settings.database_url) + load_target_image_urls(settings.database_url)))
    result = mirror_urls(
        settings.feed_image_root,
        urls,
        timeout=int(getattr(settings, "request_timeout", 60) or 60),
    )
    log.info("media mirror: %s", result.as_dict())
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Зеркало изображений для фида")
    parser.add_argument("--once", action="store_true", help="один прогон и выход")
    parser.add_argument("--interval", type=int, default=300, help="интервал, сек")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    from .config import settings

    while True:
        try:
            mirror_all(settings)
        except Exception:  # noqa: BLE001
            log.exception("media mirror failed")
        if args.once:
            return 0
        time.sleep(max(30, int(args.interval or 300)))


if __name__ == "__main__":
    raise SystemExit(main())
