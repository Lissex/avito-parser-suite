"""Turn accumulated row dicts into the final CSV/XLSX/JSON output files (and
the smaller "partial" CSV a worker writes mid-run so progress is visible
before the whole job finishes).

Depends only on ``constants`` (output paths/columns) and ``._io``.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from . import constants
from ._io import _ensure_dir, _now
from .settings import load_avito_market_settings


def _prepare_output_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    parsed_at = _now()
    result: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for row in rows:
        avito_id = str(row.get('avito_id') or '').strip()
        source_article = str(row.get('source_article') or '').strip()
        identity = (source_article, avito_id)
        if avito_id and identity in seen:
            continue
        if avito_id:
            seen.add(identity)
        item = {key: row.get(key, '') for key in constants.OUTPUT_COLUMNS}
        item['parsed_at'] = parsed_at
        result.append(item)
    return result


def _read_csv_rows() -> list[dict[str, Any]]:
    if not constants.CSV_PATH.exists():
        return []
    with constants.CSV_PATH.open('r', encoding='utf-8', newline='') as fh:
        return list(csv.DictReader(fh))


def _write_outputs(rows: list[dict[str, Any]], settings: dict[str, Any] | None = None) -> None:
    if settings is None:
        settings = load_avito_market_settings()
    _ensure_dir()
    if settings.get('save_csv', True):
        with constants.CSV_PATH.open('w', encoding='utf-8', newline='') as fh:
            writer = csv.DictWriter(fh, fieldnames=constants.OUTPUT_COLUMNS, extrasaction='ignore')
            writer.writeheader()
            writer.writerows(rows)
    elif constants.CSV_PATH.exists():
        constants.CSV_PATH.unlink()
    if settings.get('save_json', True):
        constants.JSON_PATH.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding='utf-8')
    elif constants.JSON_PATH.exists():
        constants.JSON_PATH.unlink()
    if not settings.get('save_xlsx', True):
        if constants.XLSX_PATH.exists():
            constants.XLSX_PATH.unlink()
        return
    try:
        from openpyxl import Workbook
    except Exception:
        if constants.XLSX_PATH.exists():
            constants.XLSX_PATH.unlink()
        return
    wb = Workbook()
    ws = wb.active
    ws.title = 'Avito parser'
    ws.append(constants.OUTPUT_COLUMNS)
    for row in rows:
        ws.append([row.get(key, '') for key in constants.OUTPUT_COLUMNS])
    wb.save(constants.XLSX_PATH)


def _write_runtime_outputs(rows: list[dict[str, Any]], settings: dict[str, Any]) -> None:
    partial_path = settings.get('_partial_csv_path')
    if not partial_path:
        _write_outputs(rows, settings)
        return
    path = Path(partial_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', encoding='utf-8', newline='') as fh:
        writer = csv.DictWriter(fh, fieldnames=constants.OUTPUT_COLUMNS, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)


def write_avito_market_outputs_to_paths(
    rows: list[dict[str, Any]],
    *,
    csv_path: Path,
    xlsx_path: Path | None = None,
    json_path: Path | None = None,
) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open('w', encoding='utf-8', newline='') as fh:
        writer = csv.DictWriter(fh, fieldnames=constants.OUTPUT_COLUMNS, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)
    if json_path is not None:
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding='utf-8')
    if xlsx_path is None:
        return
    try:
        from openpyxl import Workbook
    except Exception:
        return
    xlsx_path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = 'Free Avito parser'
    ws.append(constants.OUTPUT_COLUMNS)
    for row in rows:
        ws.append([row.get(key, '') for key in constants.OUTPUT_COLUMNS])
    wb.save(xlsx_path)


def avito_market_download_path(fmt: str) -> Path:
    fmt = (fmt or 'csv').lower()
    if fmt == 'json':
        return constants.JSON_PATH
    if fmt == 'xlsx':
        if not constants.XLSX_PATH.exists() and constants.CSV_PATH.exists():
            _write_outputs(_read_csv_rows())
        return constants.XLSX_PATH
    return constants.CSV_PATH
