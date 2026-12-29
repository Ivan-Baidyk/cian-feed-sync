"""Сценарий синхронизации листа с Postgres."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone

from .config import Settings
from .repo import Repo, row_hash
from .sheets_client import SheetsClient
from .validate import build_record, extract_building

SYNC_SHEET = "Синк"
SYNC_HEADER = ["external_id", "статус", "ошибка", "обновлено"]


@dataclass
class SyncResult:
    status: str
    read: int
    upserted: int
    skipped: int
    failed: int
    run_id: int | None = None
    error: str | None = None

    def as_dict(self) -> dict:
        return {
            "status": self.status,
            "read": self.read,
            "upserted": self.upserted,
            "skipped": self.skipped,
            "failed": self.failed,
            "run_id": self.run_id,
            "error": self.error,
        }


def rows_from_values(values: list[list[str]]) -> list[dict]:
    if not values:
        return []
    headers = [h.strip() for h in values[0]]
    rows = []
    for raw in values[1:]:
        padded = list(raw) + [""] * (len(headers) - len(raw))
        rows.append(dict(zip(headers, padded)))
    return rows


def fetch_rows(client: SheetsClient, settings: Settings) -> list[dict]:
    if not settings.spreadsheet_id:
        raise RuntimeError("SPREADSHEET_ID не задан")
    values = client.get_values(settings.spreadsheet_id, settings.sheet_name)
    return rows_from_values(values)


def _content_hash(rows: list[dict]) -> str:
    payload = json.dumps(rows, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


def run_sync(
    settings: Settings,
    mapping: dict,
    legacy: dict[str, str],
    rows: list[dict],
    triggered_by: str = "cron",
    writeback: bool = False,
) -> SyncResult:
    if not rows:
        return SyncResult("failed", 0, 0, 0, 0, error="источник пуст")

    client = SheetsClient(settings.sheets_proxy_url, settings.sheets_api_key, settings.request_timeout)
    result = SyncResult("running", len(rows), 0, 0, 0)

    with Repo(settings.database_url) as repo:
        if not repo.try_lock():
            return SyncResult("locked", 0, 0, 0, 0, error="синк уже выполняется")
        run_id = repo.start_run("price_sheet", triggered_by)
        result.run_id = run_id
        try:
            building_id = repo.ensure_building(mapping)
            repo.update_building(building_id, extract_building(rows[0], mapping))
            # Для уже существующих квартир сохраняем их external_id из БД.
            # Это защищает от ситуации, когда legacy_map отстал (например,
            # квартира 42 была перенесена на Profitbase ID 11395526).
            legacy = {**legacy, **repo.existing_external_ids()}
            statuses: dict[str, tuple[str, str]] = {}

            for index, row in enumerate(rows, start=2):
                record, errors = build_record(row, mapping, legacy)
                if errors:
                    result.failed += 1
                    repo.log_error(run_id, index, row.get("Квартира №"), "; ".join(errors))
                    statuses[str(row.get("Квартира №") or index)] = ("error", "; ".join(errors))
                    continue

                digest = row_hash(record)
                state = repo.get_state(record.external_id)
                if state and state[1] == digest:
                    result.skipped += 1
                    statuses[record.apartment_number] = ("ok", "")
                    continue

                unit_id = repo.upsert_unit(record, building_id, legacy.get(record.apartment_number))
                repo.replace_prices(unit_id, record)
                repo.replace_features(unit_id, record.features)
                repo.save_row_map(unit_id, index, digest, run_id)
                result.upserted += 1
                statuses[record.apartment_number] = ("ok", "")

            result.status = (
                "failed" if result.failed > len(rows) * settings.max_errors_ratio
                else "partial" if result.failed else "ok"
            )
            repo.finish_run(run_id, result.status, result.read, result.upserted, result.skipped, result.failed)
            if result.status != "failed":
                repo.touch_state("price_sheet", settings.spreadsheet_id or "", settings.sheet_name, _content_hash(rows))
            repo.conn.commit()
        except Exception as exc:  # noqa: BLE001
            repo.conn.rollback()
            failed_run = repo.start_run("price_sheet", triggered_by)
            repo.finish_run(failed_run, "failed", result.read, result.upserted, result.skipped, result.failed, str(exc)[:1000])
            repo.conn.commit()
            raise

        if writeback and settings.spreadsheet_id:
            _writeback(client, settings, statuses)

    return result


def _writeback(client: SheetsClient, settings: Settings, statuses: dict[str, tuple[str, str]]) -> None:
    now = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    values = [SYNC_HEADER] + [
        [apartment, status, error, now] for apartment, (status, error) in sorted(statuses.items())
    ]
    client.ensure_sheet(settings.spreadsheet_id, SYNC_SHEET)
    client.update_values(settings.spreadsheet_id, SYNC_SHEET, values, cell_range="A1")
