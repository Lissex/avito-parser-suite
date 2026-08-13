"""Generic settings-value coercion helpers: turn a loosely-typed value coming
from JSON settings / env / CLI flags into a bool/int/float, with a safe
default on any parse failure. No app-level knowledge lives here."""
from __future__ import annotations

from typing import Any


def _to_bool(value: Any, default: bool = False) -> bool:
    if value in (None, ''):
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {'1', 'true', 'yes', 'y', 'on', 'да'}:
        return True
    if text in {'0', 'false', 'no', 'n', 'off', 'нет'}:
        return False
    return default


def _to_int(value: Any, default: int, minimum: int | None = None, maximum: int | None = None) -> int:
    try:
        result = int(float(str(value).replace(',', '.')))
    except Exception:
        result = default
    if minimum is not None:
        result = max(minimum, result)
    if maximum is not None:
        result = min(maximum, result)
    return result


def _to_float(value: Any, default: float, minimum: float | None = None, maximum: float | None = None) -> float:
    try:
        result = float(str(value).replace(',', '.'))
    except Exception:
        result = default
    if minimum is not None:
        result = max(minimum, result)
    if maximum is not None:
        result = min(maximum, result)
    return result


def _to_optional_int(value: Any) -> int | None:
    if value in (None, ''):
        return None
    try:
        return int(float(str(value).replace(',', '.')))
    except Exception:
        return None
