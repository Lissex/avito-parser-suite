"""Tiny generic file/JSON helpers shared by settings, proxy pool and
checkpoint code. No app-level knowledge lives here — just "read/write a JSON
file" and "resolve a per-worker path override with a default"."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from . import constants


def _now() -> str:
    return datetime.now(constants.MSK_TZ).strftime('%d.%m.%Y %H:%M:%S')


def _ensure_dir() -> None:
    constants.DATA_DIR.mkdir(parents=True, exist_ok=True)


def _read_json(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    if not path.exists():
        return dict(default)
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return dict(default)


def _write_json(path: Path, data: Any) -> None:
    _ensure_dir()
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    if path == constants.ACCOUNT_SECRETS_PATH:
        path.chmod(0o600)


def _runtime_path(settings: dict[str, Any] | None, key: str, default: Path) -> Path:
    value = (settings or {}).get(key)
    return Path(value) if value else default


def _csv_row_count() -> int:
    if not constants.CSV_PATH.exists():
        return 0
    try:
        with constants.CSV_PATH.open('r', encoding='utf-8', newline='') as fh:
            return max(0, sum(1 for _ in fh) - 1)
    except Exception:
        return 0
