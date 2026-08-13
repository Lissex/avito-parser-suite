"""Aggregate status snapshot for the seller parser's operator dashboard:
merges the persisted status file with live ``running`` state and current
output-file info, plus the low-level ``_set_status`` writer the run loop
calls to publish progress.
"""
from __future__ import annotations

from typing import Any

from . import constants, state
from ._io import _now, _read_json, _write_json
from .outputs import _file_info
from .settings import load_avito_seller_settings


def get_avito_seller_status() -> dict[str, Any]:
    saved = _read_json(constants.STATUS_PATH, {})
    running = state.task is not None and not state.task.done()
    if saved.get("running") and not running:
        saved = {
            **saved,
            "running": False,
            "message": "Предыдущий запуск прерван перезапуском сервиса",
            "error": saved.get("error") or "Запуск не был завершен",
        }
    settings = load_avito_seller_settings()
    found = int(saved.get("found_ads") or 0)
    detailed = int(saved.get("detailed_ads") or 0)
    total = max(found, int(saved.get("expected_ads") or 0), 1)
    if running:
        percent = min(99, max(1, int((detailed if settings.get("parse_details") else found) / total * 100)))
    elif saved.get("finished_at") and not saved.get("error"):
        percent = 100
    else:
        percent = int(saved.get("progress_percent") or 0)
    output = _file_info(constants.CSV_PATH)
    return {
        **saved,
        "title": "AVITO продавцы",
        "running": running,
        "settings": settings,
        "output": output,
        "output_xlsx": _file_info(constants.XLSX_PATH),
        "output_json": _file_info(constants.JSON_PATH),
        "result_ready": bool(output.get("exists") and not running),
        "progress": {
            "percent": percent,
            "label": saved.get("message") or ("Добавьте ссылку продавца" if not settings.get("seller_urls") else "Можно запускать"),
            "completed_items": detailed,
            "input_rows": found,
            "last_item": saved.get("current_item") or "",
        },
    }


def _set_status(**updates: Any) -> None:
    status = _read_json(constants.STATUS_PATH, {})
    status.update(updates)
    status["updated_at"] = _now()
    _write_json(constants.STATUS_PATH, status)
