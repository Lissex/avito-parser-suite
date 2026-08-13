"""Row-level filtering: region match, condition (new/used) detection,
article/analog matching, price range, whitelist/stop-word/seller-blacklist
filters and price-outlier (median-based) filtering.

Pure functions over row dicts + a settings dict — no network, no I/O.
"""
from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from . import constants
from ._coerce import _to_optional_int
from .extraction import _article_in_listing_text, _normalize_article_match_text, _strip_tags


def _item_location_slug(row: dict[str, Any]) -> str:
    try:
        path = urlparse(str(row.get('url') or '')).path.strip('/')
        return (path.split('/', 1)[0] if path else '').lower()
    except Exception:
        return ''


def _row_matches_region(row: dict[str, Any], settings: dict[str, Any]) -> bool:
    region = str(settings.get('region') or 'all').strip().lower()
    if not region or region == 'all':
        return True
    slug = _item_location_slug(row)
    if not slug:
        return True
    if region == 'moskva_i_mo':
        return slug in constants.MOSCOW_MO_LOCATION_SLUGS or slug.startswith('moskovskaya_oblast_')
    return slug == region


def _has_blocked_condition_text(full_text: str) -> bool:
    text = str(full_text or '').lower().replace('ё', 'е')
    if constants.BU_CONDITION_RE.search(text):
        return True
    return any(marker in text for marker in (
        'под заказ',
        'на заказ',
        'с пробегом',
        'контрактный',
        'контрактная',
        'контрактное',
        'контрактные',
    ))


def _has_new_condition_text(full_text: str) -> bool:
    return bool(constants.NEW_CONDITION_RE.search(str(full_text or '').lower().replace('ё', 'е')))


def _condition_hint_from_text(full_text: str) -> str:
    text = _strip_tags(str(full_text or '')).lower().replace('ё', 'е')
    if not text:
        return ''
    for marker in ('состояние', 'condition'):
        start = text.find(marker)
        while start >= 0:
            window = text[start:start + 220]
            if _has_blocked_condition_text(window):
                return 'used'
            if _has_new_condition_text(window):
                return 'new'
            start = text.find(marker, start + len(marker))
    if _has_blocked_condition_text(text[:5000]):
        return 'used'
    if _has_new_condition_text(text[:2000]):
        return 'new'
    return ''


def _has_analog_part_text(full_text: str) -> bool:
    return bool(constants.ANALOG_PART_RE.search(str(full_text or '').lower()))


def _row_matches_filters(row: dict[str, Any], settings: dict[str, Any]) -> bool:
    full_text = ' '.join(str(row.get(key) or '') for key in ('title', 'seller', 'search_text')).lower()
    source_article = str(row.get('source_article') or '').strip()
    if not _row_matches_region(row, settings):
        return False
    if _has_blocked_condition_text(full_text):
        return False
    if _has_analog_part_text(full_text):
        return False
    declared_part_numbers = {
        _normalize_article_match_text(value)
        for value in row.get('declared_part_numbers') or []
        if _normalize_article_match_text(value)
    }
    if settings.get('strict_article_match') and source_article and declared_part_numbers:
        if _normalize_article_match_text(source_article) not in declared_part_numbers:
            settings['_runtime_declared_part_number_filtered'] = int(settings.get('_runtime_declared_part_number_filtered') or 0) + 1
            return False
    if settings.get('strict_article_match') and source_article and not _article_in_listing_text(source_article, full_text):
        return False
    price = _to_optional_int(row.get('price'))
    min_price = _to_optional_int(settings.get('min_price'))
    max_price = _to_optional_int(settings.get('max_price'))
    if min_price is not None and (price is None or price < min_price):
        return False
    if max_price is not None and (price is None or price > max_price):
        return False
    whitelist = [w.lower() for w in settings.get('whitelist_words') or [] if str(w).strip()]
    if whitelist and not any(word in full_text for word in whitelist):
        return False
    stop_words = [w.lower() for w in settings.get('stop_words') or [] if str(w).strip()]
    if stop_words and any(word in full_text for word in stop_words):
        return False
    sellers = [w.lower() for w in settings.get('seller_blacklist') or [] if str(w).strip()]
    if sellers and any(word in full_text for word in sellers):
        return False
    if settings.get('ignore_reserved') and any(word in full_text for word in ('зарезерв', 'резерв')):
        return False
    if settings.get('ignore_promoted') and any(word in full_text for word in ('реклама', 'продвинут')):
        return False
    return True


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[mid])
    return float((ordered[mid - 1] + ordered[mid]) / 2)


def _price_num(row: dict[str, Any]) -> float | None:
    price = _to_optional_int(row.get('price'))
    if price is None or price <= 0:
        return None
    return float(price)


def _filter_price_outliers_for_group(rows: list[dict[str, Any]], settings: dict[str, Any]) -> list[dict[str, Any]]:
    if not settings.get('price_median_filter_enabled', True):
        return rows
    min_count = int(settings.get('price_median_min_count') or 0)
    priced = [(row, _price_num(row)) for row in rows]
    prices = [price for _row, price in priced if price is not None and price > 0]
    if min_count <= 0 or len(prices) < min_count:
        return rows
    median_price = _median(prices)
    if not median_price or median_price <= 0:
        return rows
    low_factor = max(float(settings.get('price_median_low_factor') or 1), 1.0)
    high_factor = max(float(settings.get('price_median_high_factor') or 1), 1.0)
    low_threshold = median_price / low_factor if low_factor > 1 else 0
    high_threshold = median_price * high_factor if high_factor > 1 else None
    kept: list[dict[str, Any]] = []
    removed = 0
    for row, price in priced:
        if price is None or price <= 0:
            kept.append(row)
            continue
        too_low = low_threshold > 0 and price < low_threshold
        too_high = high_threshold is not None and price > high_threshold
        if too_low or too_high:
            removed += 1
            continue
        kept.append(row)
    if removed:
        settings['_runtime_price_outliers_removed'] = int(settings.get('_runtime_price_outliers_removed') or 0) + removed
    return kept


def _filter_price_outliers(rows: list[dict[str, Any]], settings: dict[str, Any]) -> list[dict[str, Any]]:
    if not settings.get('price_median_filter_enabled', True):
        return rows
    groups: dict[str, list[dict[str, Any]]] = {}
    order: list[str] = []
    for row in rows:
        key = str(row.get('source_article') or row.get('source_url') or '').strip()
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(row)
    filtered_by_id: set[int] = set()
    for key in order:
        for row in _filter_price_outliers_for_group(groups[key], settings):
            filtered_by_id.add(id(row))
    return [row for row in rows if id(row) in filtered_by_id]


def _filter_rows(rows: list[dict[str, Any]], settings: dict[str, Any]) -> list[dict[str, Any]]:
    filtered = [row for row in rows if _row_matches_filters(row, settings)]
    return _filter_price_outliers(filtered, settings)


async def _filter_only_new_condition(rows: list[dict[str, Any]], settings: dict[str, Any]) -> list[dict[str, Any]]:
    if not settings.get('only_new_condition', True):
        return rows
    kept: list[dict[str, Any]] = []
    for row in rows:
        full_text = ' '.join(str(row.get(key) or '') for key in ('title', 'seller', 'search_text'))
        hint = _condition_hint_from_text(full_text)
        if hint == 'used':
            settings['_runtime_condition_filtered'] = int(settings.get('_runtime_condition_filtered') or 0) + 1
            continue
        kept.append(row)
    return kept
