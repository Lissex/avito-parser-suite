"""Parse Avito search-result HTML into row dicts.

Three extraction strategies run and merge (see ``_extract_from_html``):
item cards in the DOM (``data-marker="item"``), the page's embedded initial
JSON state, and a generic anchor fallback. None of this needs network or
settings — pure text in, list of dicts out.
"""
from __future__ import annotations

import json
import re
from html import unescape
from typing import Any
from urllib.parse import urljoin

from . import constants


def _clean_text(value: str) -> str:
    return unescape(re.sub(r'\s+', ' ', str(value or '')).strip())


def _strip_tags(value: str) -> str:
    return _clean_text(re.sub(r'<[^>]+>', ' ', value or ''))


def _normalize_article_match_text(value: Any) -> str:
    text = str(value or '').upper().translate(constants._CONFUSABLE_ARTICLE_CHARS)
    return re.sub(r'[^A-Z0-9]+', '', text)


def _article_in_listing_text(article: Any, text: Any) -> bool:
    needle = _normalize_article_match_text(article)
    if not needle:
        return True
    haystack = _normalize_article_match_text(text)
    return bool(haystack and needle in haystack)


def _json_string(value: str) -> str:
    try:
        return json.loads(chr(34) + value + chr(34))
    except Exception:
        return value


def _json_field(blob: str, names: tuple[str, ...]) -> str:
    for name in names:
        match = re.search(r'"' + re.escape(name) + r'"\s*:\s*"([^"\\]*(?:\\.[^"\\]*)*)"', blob)
        if match:
            return _clean_text(_json_string(match.group(1)))
    return ''


def _json_search_text(blob: str) -> str:
    pieces: list[str] = []
    for name in ('title', 'description', 'name', 'sellerName', 'userName', 'companyName', 'shopName'):
        value = _json_field(blob, (name,))
        if value:
            pieces.append(value)
    return _clean_text(' '.join(pieces))[:3000]


def _parse_price(text: str) -> int | None:
    match = re.search(r'([0-9][0-9\s]{2,})\s*(?:₽|руб)', text, re.I)
    if not match:
        return None
    try:
        return int(re.sub(r'\D+', '', match.group(1)))
    except Exception:
        return None


def _extract_from_initial_json(html: str, source_url: str, page: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    item_seen: set[str] = set()
    for match in re.finditer(r'"id"\s*:\s*"?(\d{6,})"?', html):
        item_id = match.group(1)
        if item_id in item_seen:
            continue
        start = max(0, match.start() - 2500)
        end = min(len(html), match.end() + 3500)
        blob = html[start:end]
        title_match = re.search(r'"title"\s*:\s*"([^"\\]*(?:\\.[^"\\]*)*)"', blob)
        price_match = re.search(r'"price"\s*:\s*(?:\{[^{}]*"value"\s*:\s*)?"?(\d{2,})"?', blob)
        url_match = re.search(r'"urlPath"\s*:\s*"([^"\\]+)"', blob) or re.search(r'"url"\s*:\s*"([^"\\]+)"', blob)
        title = _json_string(title_match.group(1)) if title_match else ''
        seller = _json_field(blob, ('sellerName', 'userName', 'companyName', 'shopName', 'name'))
        search_text = _json_search_text(blob)
        price = int(price_match.group(1)) if price_match else None
        href = urljoin('https://www.avito.ru', url_match.group(1).replace('\\/', '/')) if url_match else ''
        if title or href:
            rows.append({'avito_id': item_id, 'title': _clean_text(title), 'price': price, 'seller': seller, 'search_text': search_text, 'url': href, 'source_url': source_url, 'page': page})
            item_seen.add(item_id)
    return rows


def _extract_declared_part_numbers(block: str) -> list[str]:
    match = re.search(
        r'data-marker=["\']item-sp-params["\'][^>]*>(.*?)</(?:p|div)>',
        block,
        re.I | re.S,
    )
    if not match:
        return []
    text = _strip_tags(match.group(1))
    if '•' not in text:
        return []
    tail = text.split('•', 1)[1]
    numbers: list[str] = []
    for value in re.split(r'\s*[,;/|]\s*', tail):
        normalized = _normalize_article_match_text(value)
        if 5 <= len(normalized) <= 32 and any(char.isdigit() for char in normalized) and normalized not in numbers:
            numbers.append(normalized)
    return numbers


def _extract_from_item_blocks(html: str, source_url: str, page: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    pattern = re.compile(
        r'data-marker=["\']item["\'][^>]*data-item-id=["\'](\d{6,})["\']|'
        r'data-item-id=["\'](\d{6,})["\'][^>]*data-marker=["\']item["\']',
        re.I,
    )
    matches = list(pattern.finditer(html))
    seen: set[str] = set()
    for idx, match in enumerate(matches):
        item_id = match.group(1) or match.group(2) or ''
        if not item_id or item_id in seen:
            continue
        end = matches[idx + 1].start() if idx + 1 < len(matches) else min(len(html), match.start() + 80000)
        block = html[match.start():end]
        title_match = re.search(r'data-marker=["\']item-title["\'][^>]*\btitle=["\']([^"\']+)["\']', block, re.I | re.S)
        title = _clean_text(title_match.group(1)) if title_match else ''
        if not title:
            title_body = re.search(r'data-marker=["\']item-title["\'][^>]*>(.*?)</a>', block, re.I | re.S)
            title = _strip_tags(title_body.group(1)) if title_body else ''
        if not title:
            alt_match = re.search(r'<img\b[^>]*\balt=["\']([^"\']+)["\']', block, re.I | re.S)
            title = _clean_text(alt_match.group(1)) if alt_match else ''
        href_match = re.search(r'data-marker=["\']item-title["\'][^>]*\bhref=["\']([^"\']+)["\']', block, re.I | re.S)
        if not href_match:
            href_match = re.search(r'itemProp=["\']url["\'][^>]*\bhref=["\']([^"\']+)["\']', block, re.I | re.S)
        href = urljoin('https://www.avito.ru', href_match.group(1).replace('&amp;', '&')) if href_match else ''
        price_match = re.search(r'itemProp=["\']price["\']\s+content=["\'](\d+)["\']', block, re.I)
        price = int(price_match.group(1)) if price_match else _parse_price(_strip_tags(block))
        seller = ''
        seller_match = re.search(r'data-marker=["\']seller-info/name["\'][^>]*>(.*?)</', block, re.I | re.S)
        if seller_match:
            seller = _strip_tags(seller_match.group(1))
        search_text = _strip_tags(block)[:3000]
        declared_part_numbers = _extract_declared_part_numbers(block)
        if title or href:
            rows.append({
                'avito_id': item_id,
                'title': title,
                'price': price,
                'seller': seller,
                'search_text': search_text,
                'declared_part_numbers': declared_part_numbers,
                'url': href,
                'source_url': source_url,
                'page': page,
            })
            seen.add(item_id)
    return rows


def _extract_from_html(html: str, source_url: str, page: int) -> list[dict[str, Any]]:
    rows = _extract_from_item_blocks(html, source_url, page)
    seen = {r.get('avito_id') for r in rows if r.get('avito_id')}
    for row in _extract_from_initial_json(html, source_url, page):
        avito_id = row.get('avito_id')
        if avito_id and avito_id in seen:
            continue
        rows.append(row)
        if avito_id:
            seen.add(avito_id)
    for match in re.finditer(r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', html, re.I | re.S):
        href = match.group(1) or ''
        id_match = re.search(r'_(\d{6,})(?:[/?#]|$)', href)
        if not id_match:
            continue
        item_id = id_match.group(1)
        if item_id in seen:
            continue
        text = _strip_tags(match.group(2))
        if len(text) < 4:
            continue
        rows.append({
            'avito_id': item_id,
            'title': text[:240],
            'price': _parse_price(text),
            'seller': '',
            'search_text': text,
            'url': urljoin('https://www.avito.ru', href),
            'source_url': source_url,
            'page': page,
        })
        seen.add(item_id)
    return rows
