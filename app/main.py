"""HTTP-интерфейс и встроенный планировщик синхронизации."""
from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException, Response

from .config import settings
from .feed_builder import FeedBuildError, build_all_feeds, build_feed
from .sheets_client import SheetsClient
from .sync_service import fetch_rows, run_sync

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
log = logging.getLogger("cian-sync")

_sync_task: asyncio.Task | None = None
_in_process_lock = asyncio.Lock()


def _require_key(api_key: str | None) -> None:
    if settings.app_api_key and api_key != settings.app_api_key:
        raise HTTPException(status_code=401, detail="unauthorized")


def _load_mapping() -> dict:
    with open(settings.mapping_path, encoding="utf-8") as fh:
        return json.load(fh)


def _load_legacy() -> dict[str, str]:
    if not settings.legacy_map_path.exists():
        return {}
    with open(settings.legacy_map_path, encoding="utf-8") as fh:
        return json.load(fh)


def _sync_once(triggered_by: str, writeback: bool = False) -> dict:
    client = SheetsClient(settings.sheets_proxy_url, settings.sheets_api_key, settings.request_timeout)
    rows = fetch_rows(client, settings)
    result = run_sync(settings, _load_mapping(), _load_legacy(), rows, triggered_by=triggered_by, writeback=writeback)
    log.info("sync finished: %s", result.as_dict())
    return result.as_dict()


def _feed_once(triggered_by: str) -> dict:
    results = build_all_feeds(settings)
    failed = [result for result in results if result.status != "ok"]
    for result in results:
        log.info("feed build (%s) %s: %s", triggered_by, result.target_code, result.as_dict())
    return {
        "status": "ok" if not failed else "partial",
        "results": [result.as_dict() for result in results],
        "failed": len(failed),
    }


async def _scheduler_loop() -> None:
    interval = settings.sync_interval_minutes * 60
    log.info("scheduler started: every %s min, sync_on_start=%s", settings.sync_interval_minutes, settings.sync_on_start)
    try:
        if settings.sync_on_start:
            await asyncio.sleep(5)
            await _run_scheduled("startup")
        while True:
            await asyncio.sleep(interval)
            await _run_scheduled("scheduler")
    except asyncio.CancelledError:
        log.info("scheduler stopped")
        raise


async def _run_scheduled(triggered_by: str) -> None:
    if _in_process_lock.locked():
        log.warning("sync skipped: previous run still in progress")
        return
    async with _in_process_lock:
        try:
            await asyncio.to_thread(_sync_once, triggered_by)
        except Exception:  # noqa: BLE001
            log.exception("sync failed (trigger=%s)", triggered_by)
        if settings.feed_enabled:
            try:
                await asyncio.to_thread(_feed_once, triggered_by)
            except Exception:  # noqa: BLE001
                log.exception("feed build failed (trigger=%s)", triggered_by)


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    global _sync_task
    if settings.sync_interval_minutes > 0:
        _sync_task = asyncio.create_task(_scheduler_loop())
    try:
        yield
    finally:
        if _sync_task is not None:
            _sync_task.cancel()
            try:
                await _sync_task
            except asyncio.CancelledError:
                pass


app = FastAPI(title="cian-sync", version="0.2.0", lifespan=_lifespan)


@app.get("/health")
def health() -> dict:
    db_ok, last_run = False, None
    last_feed = None
    try:
        import psycopg

        with psycopg.connect(settings.database_url, connect_timeout=5) as conn:
            db_ok = True
            row = conn.execute(
                "SELECT id, status, finished_at, rows_upserted, rows_failed FROM cian.sync_runs ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if row:
                last_run = {"id": row[0], "status": row[1], "finished_at": str(row[2]), "upserted": row[3], "failed": row[4]}
            frow = conn.execute(
                """SELECT id, status, generated_at, objects_count, bytes, sha256, error
                   FROM cian.feed_exports WHERE target_code = %s ORDER BY id DESC LIMIT 1""",
                (settings.feed_target_code,),
            ).fetchone()
            if frow:
                last_feed = {
                    "id": frow[0], "status": frow[1], "generated_at": str(frow[2]),
                    "objects_count": frow[3], "bytes": frow[4], "sha256": frow[5], "error": frow[6],
                }
    except Exception as exc:  # noqa: BLE001
        last_run = {"error": str(exc)[:300]}

    proxy_ok = False
    try:
        client = SheetsClient(settings.sheets_proxy_url, settings.sheets_api_key, timeout=10)
        proxy_ok = "error" not in client._request("GET", "/health")
    except Exception:  # noqa: BLE001
        proxy_ok = False

    feed_file = None
    try:
        path = settings.feed_output_path
        if path.exists():
            stat = path.stat()
            from datetime import datetime, timezone

            feed_file = {
                "path": str(path),
                "bytes": stat.st_size,
                "mtime_utc": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
            }
    except Exception:  # noqa: BLE001
        feed_file = {"error": "не удалось прочитать файл фида"}

    return {
        "status": "ok" if db_ok else "degraded",
        "db": db_ok,
        "sheets_proxy": proxy_ok,
        "scheduler": {
            "enabled": settings.sync_interval_minutes > 0,
            "interval_minutes": settings.sync_interval_minutes,
        },
        "last_run": last_run,
        "feed": {
            "enabled": settings.feed_enabled,
            "target_code": settings.feed_target_code,
            "output_path": str(settings.feed_output_path),
            "file": feed_file,
            "last_export": last_feed,
        },
    }


@app.post("/sync")
async def sync(x_api_key: str | None = Header(default=None), writeback: bool = False) -> dict:
    _require_key(x_api_key)
    if _in_process_lock.locked():
        raise HTTPException(status_code=409, detail="sync already running")
    async with _in_process_lock:
        result = await asyncio.to_thread(_sync_once, "api", writeback)
        if settings.feed_enabled:
            try:
                result = dict(result)
                result["feed"] = await asyncio.to_thread(_feed_once, "api")
            except Exception:  # noqa: BLE001
                log.exception("feed build failed (trigger=api)")
    return result


@app.post("/feed/build")
async def feed_build(
    x_api_key: str | None = Header(default=None),
    target: str | None = None,
) -> dict:
    _require_key(x_api_key)
    try:
        if target:
            result = await asyncio.to_thread(build_feed, settings, target)
            if result.status == "locked":
                raise HTTPException(status_code=409, detail=result.error or "feed build already running")
            return result.as_dict()
        result = await asyncio.to_thread(_feed_once, "api")
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)[:500]) from exc
    return result


@app.get("/feed/preview")
def feed_preview(
    target: str = "cian",
    x_api_key: str | None = Header(default=None),
) -> Response:
    _require_key(x_api_key)
    try:
        result = build_feed(settings, target, write=False, record=False)
    except FeedBuildError as exc:
        raise HTTPException(status_code=400, detail=str(exc)[:1000]) from exc
    if result.status != "ok" or not result.xml:
        raise HTTPException(status_code=400, detail=(result.error or "feed not built")[:1000])
    return Response(content=result.xml, media_type="application/xml; charset=utf-8")


@app.get("/runs")
def runs(limit: int = 20, x_api_key: str | None = Header(default=None)) -> list[dict]:
    _require_key(x_api_key)
    import psycopg

    with psycopg.connect(settings.database_url) as conn:
        rows = conn.execute(
            """SELECT id, source, status, started_at, finished_at, rows_read, rows_upserted,
                      rows_skipped, rows_failed, error
               FROM cian.sync_runs ORDER BY id DESC LIMIT %s""",
            (limit,),
        ).fetchall()
    keys = ["id", "source", "status", "started_at", "finished_at", "read", "upserted", "skipped", "failed", "error"]
    return [dict(zip(keys, [str(v) if hasattr(v, "isoformat") else v for v in row])) for row in rows]
