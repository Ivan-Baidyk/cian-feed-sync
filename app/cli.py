"""CLI: отчёт по листу/CSV без записи в БД и запуск синка."""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

from .config import settings
from .validate import build_record


def load_mapping(path: Path | None = None) -> dict:
    with open(path or settings.mapping_path, encoding="utf-8") as fh:
        return json.load(fh)


def load_legacy(path: Path | None = None) -> dict[str, str]:
    path = path or settings.legacy_map_path
    if not Path(path).exists():
        return {}
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def read_csv(path: str) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def cmd_report(args: argparse.Namespace) -> int:
    mapping = load_mapping()
    legacy = load_legacy()
    rows = read_csv(args.csv)

    headers = set(rows[0].keys()) if rows else set()
    missing_columns = [c["header"] for c in mapping["columns"] if c["header"] not in headers]
    missing_prices = [p["header"] for p in mapping["prices"] if p["header"] not in headers]

    records, row_errors = [], []
    for idx, row in enumerate(rows, start=2):
        record, errors = build_record(row, mapping, legacy)
        if errors:
            row_errors.append((idx, row.get("Квартира №"), errors))
            continue
        records.append(record)

    statuses = Counter(r.status for r in records)
    prices = Counter(p.code for r in records for p in r.prices)
    print(f"Строк в источнике: {len(rows)}")
    print(f"Готовы к записи:   {len(records)}")
    print(f"С ошибками:        {len(row_errors)}")
    print(f"Статусы:           {dict(statuses)}")
    print(f"Цены:              {dict(prices)}")
    print(f"Объектов с базовой ценой: {sum(1 for r in records if any(p.is_base for p in r.prices))}")
    if missing_columns:
        print(f"Нет колонок:       {', '.join(missing_columns)}")
    if missing_prices:
        print(f"Нет колонок цен:   {', '.join(missing_prices)}")
    if row_errors:
        print("\nПервые ошибки:")
        for idx, flat, errors in row_errors[: args.show_errors]:
            print(f"  строка {idx} (кв. {flat}): {'; '.join(errors)}")
    warning_counter = Counter(w for r in records for w in r.warnings)
    if warning_counter:
        print(f"\nПредупреждения ({sum(warning_counter.values())}):")
        for text, count in warning_counter.most_common():
            print(f"  {count:4d}× {text}")
    return 0 if not row_errors else 1


def cmd_load(args: argparse.Namespace) -> int:
    """Собрать идемпотентный SQL из CSV (для заливки через psql)."""
    from .sql_emitter import emit_script

    mapping = load_mapping()
    legacy = load_legacy()
    rows = read_csv(args.csv)

    pairs, failed = [], 0
    for row in rows:
        record, errors = build_record(row, mapping, legacy)
        if errors:
            failed += 1
            continue
        pairs.append((record, legacy.get(record.apartment_number)))

    script = emit_script(
        pairs,
        mapping,
        {"read": len(rows), "failed": failed, "upserted": len(pairs)},
    )
    Path(args.out).write_text(script, encoding="utf-8")
    print(f"Записано в {args.out}: объектов {len(pairs)}, ошибок {failed}, размер {len(script)} байт")
    return 0 if not failed else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cian-sync")
    sub = parser.add_subparsers(dest="command", required=True)

    report = sub.add_parser("report", help="проверить источник без записи в БД")
    report.add_argument("--csv", required=True)
    report.add_argument("--show-errors", type=int, default=10)
    report.set_defaults(func=cmd_report)

    load = sub.add_parser("load", help="сгенерировать SQL для заливки в БД")
    load.add_argument("--csv", required=True)
    load.add_argument("--out", required=True)
    load.set_defaults(func=cmd_load)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
