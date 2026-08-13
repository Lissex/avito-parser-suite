"""Tiny generic file/JSON helpers for the seller package. Writes are atomic
(write to a ``.tmp`` file, then ``replace()``) since the seller run loop
persists status/checkpoint far more often than the search worker does and a
half-written file after a crash would corrupt resume state.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from . import constants


def _now() -> str:
    return datetime.now(constants.MSK_TZ).strftime("%d.%m.%Y %H:%M:%S")


def _ensure_dir() -> None:
    constants.DATA_DIR.mkdir(parents=True, exist_ok=True)


def _read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default.copy() if isinstance(default, dict) else default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default.copy() if isinstance(default, dict) else default


def _write_json(path: Path, value: Any) -> None:
    _ensure_dir()
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)
