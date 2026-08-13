"""Seller-parser settings: parse/validate seller URLs (must be avito.ru),
normalize/bound the numeric knobs, and load/save to disk.

Numeric bounding reuses ``avito_parsers.search._coerce`` (``_to_int`` /
``_to_float``) instead of re-implementing the same clamp-with-default logic
here — those are pure, dependency-free functions so borrowing them from the
search package doesn't add any coupling beyond "both packages ship in the
same distribution".
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse, urlunparse

from ..search._coerce import _to_float, _to_int
from . import constants, state
from ._io import _read_json, _write_json


def _split_urls(value: Any) -> list[str]:
    if isinstance(value, str):
        raw = re.split(r"[\r\n,;]+", value)
    elif isinstance(value, (list, tuple, set)):
        raw = list(value)
    else:
        raw = []
    result: list[str] = []
    for item in raw:
        url = str(item or "").strip()
        if not url or url in result:
            continue
        parsed = urlparse(url if "://" in url else f"https://{url}")
        host = (parsed.hostname or "").lower()
        if host not in {"avito.ru", "www.avito.ru", "m.avito.ru"}:
            raise ValueError("Ссылка продавца должна вести на avito.ru")
        normalized = urlunparse(parsed._replace(scheme="https", netloc="www.avito.ru", fragment=""))
        result.append(normalized)
    return result[:20]


def _normalize_settings(payload: dict[str, Any] | None) -> dict[str, Any]:
    current = _read_json(constants.SETTINGS_PATH, constants.DEFAULT_SETTINGS)
    merged = {**constants.DEFAULT_SETTINGS, **current, **(payload or {})}
    merged["seller_urls"] = _split_urls(merged.get("seller_urls"))
    merged["max_pages"] = _to_int(merged.get("max_pages"), 120, 1, 500)
    merged["max_ads"] = _to_int(merged.get("max_ads"), 3000, 1, 10000)
    merged["parse_details"] = bool(merged.get("parse_details", True))
    merged["resume_from_checkpoint"] = bool(merged.get("resume_from_checkpoint", True))
    merged["min_delay_sec"] = _to_float(merged.get("min_delay_sec"), 40.0, 1.0, 600.0)
    merged["max_delay_sec"] = _to_float(merged.get("max_delay_sec"), 60.0, merged["min_delay_sec"], 900.0)
    merged["pause_after_requests"] = _to_int(merged.get("pause_after_requests"), 50, 0, 10000)
    merged["pause_after_sec"] = _to_float(merged.get("pause_after_sec"), 300.0, 0.0, 7200.0)
    merged["long_pause_after_requests"] = _to_int(merged.get("long_pause_after_requests"), 200, 0, 10000)
    merged["long_pause_after_sec"] = _to_float(merged.get("long_pause_after_sec"), 600.0, 0.0, 14400.0)
    merged["timeout_sec"] = _to_float(merged.get("timeout_sec"), 35.0, 5.0, 180.0)
    merged["retries"] = _to_int(merged.get("retries"), 2, 0, 8)
    merged["use_proxy_pool"] = bool(merged.get("use_proxy_pool", True))
    return merged


def load_avito_seller_settings() -> dict[str, Any]:
    return _normalize_settings({})


def save_avito_seller_settings(payload: dict[str, Any] | None) -> dict[str, Any]:
    if state.task is not None and not state.task.done():
        raise RuntimeError("Нельзя менять настройки, пока идет парсинг продавца")
    settings = _normalize_settings(payload)
    _write_json(constants.SETTINGS_PATH, settings)
    return settings
