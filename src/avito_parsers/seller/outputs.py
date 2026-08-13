"""Turn accumulated seller/row dicts into the final CSV/XLSX/JSON output
files, and describe an output file's on-disk state (exists/size/mtime/rows)
for the status API.
"""
from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path
from typing import Any

from . import constants
from ._io import _ensure_dir, _now, _write_json


def _file_info(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"exists": False, "path": str(path), "rows": 0}
    rows = 0
    if path.suffix.lower() == ".csv":
        try:
            with path.open("r", encoding="utf-8-sig", newline="") as handle:
                rows = sum(1 for _ in csv.DictReader(handle))
        except Exception:
            rows = 0
    return {
        "exists": True,
        "path": str(path),
        "size": path.stat().st_size,
        "mtime": datetime.fromtimestamp(path.stat().st_mtime, constants.MSK_TZ).strftime("%d.%m.%Y %H:%M:%S"),
        "rows": rows,
    }


def _write_outputs(rows: list[dict[str, Any]], sellers: list[dict[str, Any]]) -> None:
    _ensure_dir()
    parsed_at = _now()
    prepared: list[dict[str, Any]] = []
    for row in rows:
        item = {key: row.get(key, "") for key in constants.OUTPUT_COLUMNS}
        item["parsed_at"] = item.get("parsed_at") or parsed_at
        prepared.append(item)
    with constants.CSV_PATH.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=constants.OUTPUT_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(prepared)
    _write_json(constants.JSON_PATH, {"sellers": sellers, "rows": prepared, "updated_at": parsed_at})
    try:
        from openpyxl import Workbook

        workbook = Workbook()
        ads_sheet = workbook.active
        ads_sheet.title = "Объявления"
        ads_sheet.append(constants.OUTPUT_COLUMNS)
        for row in prepared:
            ads_sheet.append([row.get(key, "") for key in constants.OUTPUT_COLUMNS])
        seller_sheet = workbook.create_sheet("Продавцы")
        seller_columns = ["seller_url", "items_url", "seller_id", "seller_name", "seller_rating", "seller_reviews", "seller_items_count"]
        seller_sheet.append(seller_columns)
        for seller in sellers:
            seller_sheet.append([seller.get(key, "") for key in seller_columns])
        workbook.save(constants.XLSX_PATH)
    except Exception:
        pass
