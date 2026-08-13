"""Resume/checkpoint persistence for a seller-parser run: which phase
("listing" vs "details") it was in, and the accumulated sellers/rows, so an
interrupted run can pick up where it left off.
"""
from __future__ import annotations

from typing import Any

from . import constants
from ._io import _now, _write_json


def _checkpoint_signature(settings: dict[str, Any]) -> dict[str, Any]:
    return {
        "seller_urls": settings.get("seller_urls") or [],
        "max_pages": settings.get("max_pages"),
        "max_ads": settings.get("max_ads"),
        "parse_details": settings.get("parse_details"),
    }


def _save_checkpoint(settings: dict[str, Any], sellers: list[dict[str, Any]], rows: list[dict[str, Any]], phase: str, detail_index: int = 0) -> None:
    _write_json(constants.CHECKPOINT_PATH, {
        "signature": _checkpoint_signature(settings),
        "sellers": sellers,
        "rows": rows,
        "phase": phase,
        "detail_index": detail_index,
        "updated_at": _now(),
        "completed": phase == "completed",
    })
