"""Parse a seller's profile page and listing/detail pages: seller identity
and rating, the "show all items" link, validated listing rows (stricter
than the generic market parser — see ``_validated_listing_rows``), and
per-ad detail-page fields.

Pure text in, dict/list out — no network, no settings. Builds on the
generic HTML/JSON helpers from ``avito_parsers.search`` (``_json_field``,
``_strip_tags``, ``_extract_from_item_blocks``) rather than duplicating
them.
"""
from __future__ import annotations

import json
import re
from html import unescape
from typing import Any
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

from ..search import _extract_from_item_blocks as extract_listing_item_blocks
from ..search import _json_field, _strip_tags


def _seller_id(url: str, html: str = "") -> str:
    query = dict(parse_qsl(urlparse(url).query, keep_blank_values=True))
    value = str(query.get("sellerId") or query.get("seller_id") or "").strip()
    if value:
        return value
    for pattern in (
        r'"sellerId"\s*:\s*"([^"\\]+)"',
        r'"seller_id"\s*:\s*"([^"\\]+)"',
        r'[?&]sellerId=([a-zA-Z0-9_-]+)',
    ):
        match = re.search(pattern, html)
        if match:
            return unescape(match.group(1))
    return ""


def _json_number(html: str, names: tuple[str, ...], *, decimal: bool = False) -> int | float | None:
    for name in names:
        match = re.search(r'"' + re.escape(name) + r'"\s*:\s*"?([0-9]+(?:[.,][0-9]+)?)', html, re.I)
        if not match:
            continue
        raw = match.group(1).replace(",", ".")
        try:
            return float(raw) if decimal or "." in raw else int(raw)
        except Exception:
            continue
    return None


def _meta_content(html: str, *, property_name: str = "", name: str = "") -> str:
    attr = "property" if property_name else "name"
    value = property_name or name
    if not value:
        return ""
    patterns = (
        rf'<meta\b[^>]*{attr}=["\']{re.escape(value)}["\'][^>]*content=["\']([^"\']*)["\']',
        rf'<meta\b[^>]*content=["\']([^"\']*)["\'][^>]*{attr}=["\']{re.escape(value)}["\']',
    )
    for pattern in patterns:
        match = re.search(pattern, html, re.I | re.S)
        if match:
            return unescape(match.group(1)).strip()
    return ""


def _seller_profile(html: str, source_url: str) -> dict[str, Any]:
    seller_name = _json_field(html, ("sellerName", "companyName", "shopName", "userName"))
    if not seller_name:
        title = _meta_content(html, property_name="og:title")
        seller_name = re.sub(r"\s*[—|-].*?Авито.*$", "", title, flags=re.I).strip()
    rating = _json_number(html, ("rating", "ratingScore", "score"), decimal=True)
    reviews = _json_number(html, ("reviewsCount", "reviewCount", "reviews_count"))
    items_count = _json_number(html, ("itemsCount", "activeItemsCount", "totalItemsCount", "totalCount"))
    if reviews is None:
        match = re.search(r'([0-9][0-9\s]*)\s+(?:отзыв|отзыва|отзывов)', _strip_tags(html), re.I)
        reviews = int(re.sub(r"\D+", "", match.group(1))) if match else None
    if items_count is None:
        match = re.search(r'([0-9][0-9\s]*)\s+объявлен', _strip_tags(html), re.I)
        items_count = int(re.sub(r"\D+", "", match.group(1))) if match else None
    return {
        "seller_url": source_url,
        "seller_id": _seller_id(source_url, html),
        "seller_name": seller_name,
        "seller_rating": rating if rating is not None else "",
        "seller_reviews": reviews if reviews is not None else "",
        "seller_items_count": items_count if items_count is not None else "",
    }


def _find_all_items_url(html: str, source_url: str) -> str:
    seller = _seller_id(source_url, html)
    candidates: list[tuple[int, str]] = []
    for match in re.finditer(r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', html, re.I | re.S):
        href = unescape(match.group(1)).replace("\\/", "/")
        text = _strip_tags(match.group(2)).lower()
        absolute = urljoin("https://www.avito.ru", href)
        parsed = urlparse(absolute)
        if (parsed.hostname or "").lower() not in {"avito.ru", "www.avito.ru", "m.avito.ru"}:
            continue
        score = 0
        if "показать все" in text or "все объявления" in text:
            score += 100
        if "/items/all" in parsed.path:
            score += 80
        if parsed.path.rstrip("/").endswith("/all"):
            score += 30
        if "profile_search_show_all" in parsed.query:
            score += 40
        if seller and seller in parsed.query:
            score += 20
        if score:
            candidates.append((score, absolute))
    if candidates:
        candidates.sort(key=lambda item: item[0], reverse=True)
        selected = candidates[0][1]
        if seller:
            parsed = urlparse(selected)
            query = parse_qsl(parsed.query, keep_blank_values=True)
            if not any(key == "sellerId" for key, _value in query):
                query.append(("sellerId", seller))
                selected = urlunparse(parsed._replace(query=urlencode(query)))
        return selected
    return source_url


def _with_page(url: str, page: int) -> str:
    parsed = urlparse(url)
    query = [(key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True) if key != "p"]
    if page > 1:
        query.append(("p", str(page)))
    return urlunparse(parsed._replace(query=urlencode(query)))


def _item_id_from_url(url: str) -> str:
    try:
        path = urlparse(str(url or "")).path
    except Exception:
        return ""
    match = re.search(r"_(\d{6,})(?:/|$)", path)
    return match.group(1) if match else ""


def _validated_listing_rows(html: str, source_url: str, page: int) -> tuple[list[dict[str, Any]], int]:
    """Use only visible listing cards and require the card ID to match its URL.

    Avito pages contain many unrelated numeric IDs in embedded JSON. The generic
    market parser deliberately scans that JSON as a fallback, but seller pages
    must be stricter because those IDs include instalment, service and widget
    objects that are not seller listings.
    """
    valid: list[dict[str, Any]] = []
    rejected = 0
    seen: set[str] = set()
    for row in extract_listing_item_blocks(html, source_url, page):
        avito_id = str(row.get("avito_id") or "").strip()
        url_id = _item_id_from_url(str(row.get("url") or ""))
        if not avito_id or not url_id or avito_id != url_id:
            rejected += 1
            continue
        if avito_id in seen:
            continue
        seen.add(avito_id)
        valid.append({**row, "avito_id": url_id})

    # Brand/profile pages currently render lightweight card shells with only
    # data-item-id. Their titles, prices and URLs live in embedded JSON. Use the
    # shell IDs as an allow-list and derive the ID from each URL, never from an
    # unrelated JSON `id` field.
    card_ids = set(re.findall(r'data-item-id=["\'](\d{6,})["\']', html, re.I))
    url_pattern = re.compile(r'"(?:urlPath|url)"\s*:\s*"([^"\\]*(?:\\.[^"\\]*)*)"', re.I)
    title_pattern = re.compile(r'"title"\s*:\s*"([^"\\]*(?:\\.[^"\\]*)*)"', re.I)
    price_pattern = re.compile(r'"price"\s*:\s*(?:\{[^{}]{0,500}?"value"\s*:\s*)?"?(\d{1,12})', re.I)
    for match in url_pattern.finditer(html):
        raw_url = match.group(1)
        try:
            decoded_url = json.loads('"' + raw_url + '"')
        except Exception:
            decoded_url = raw_url.replace("\\/", "/")
        absolute_url = urljoin("https://www.avito.ru", decoded_url)
        url_id = _item_id_from_url(absolute_url)
        if not url_id or url_id not in card_ids or url_id in seen:
            continue
        start = max(0, match.start() - 2600)
        end = min(len(html), match.end() + 1200)
        blob = html[start:end]
        anchor = match.start() - start
        title_matches = list(title_pattern.finditer(blob))
        title_match = min(title_matches, key=lambda item: abs(item.start() - anchor)) if title_matches else None
        title = ""
        if title_match:
            try:
                title = json.loads('"' + title_match.group(1) + '"')
            except Exception:
                title = title_match.group(1).replace("\\/", "/")
        price_matches = list(price_pattern.finditer(blob))
        price_match = min(price_matches, key=lambda item: abs(item.start() - anchor)) if price_matches else None
        price = int(price_match.group(1)) if price_match else None
        seen.add(url_id)
        valid.append({
            "avito_id": url_id,
            "title": _strip_tags(str(title or ""))[:300],
            "price": price,
            "seller": "",
            "search_text": _strip_tags(str(title or ""))[:3000],
            "url": absolute_url,
            "source_url": source_url,
            "page": page,
        })
    rejected = max(rejected, len(card_ids - seen))
    return valid, rejected


def _detail_text_value(text: str, labels: tuple[str, ...], *, max_length: int = 160) -> str:
    for label in labels:
        match = re.search(rf'(?:^|[|;\n])\s*{re.escape(label)}\s*[:№-]?\s*([^|;\n]{{1,{max_length}}})', text, re.I)
        if match:
            return match.group(1).strip(" :-")[:max_length]
    return ""


def _itemprop_integer(html: str, property_name: str) -> int | None:
    escaped = re.escape(property_name)
    patterns = (
        rf'<[^>]*\bcontent=["\'](\d+)["\'][^>]*\bitemprop=["\']{escaped}["\']',
        rf'<[^>]*\bitemprop=["\']{escaped}["\'][^>]*\bcontent=["\'](\d+)["\']',
    )
    for pattern in patterns:
        match = re.search(pattern, html, re.I | re.S)
        if match:
            try:
                return int(match.group(1))
            except Exception:
                pass
    return None


def _extract_article_number(html: str, visible: str) -> str:
    # Analytics payload on Avito spare-parts cards.
    match = re.search(r'nomer_detali_oem\\?["\']\s*:\s*\\?["\']([^"\'\\]{2,160})', html, re.I)
    if match:
        return match.group(1).strip()
    # Public characteristic rendered as "Номер запчасти: 0445011509".
    for label in ("Номер запчасти", "Артикул", "OEM", "Каталожный номер"):
        match = re.search(rf'{re.escape(label)}\s*:\s*([A-ZА-ЯЁ0-9][A-ZА-ЯЁ0-9._/-]{{2,159}})', visible, re.I)
        if match:
            return match.group(1).strip()
    return ""


def _extract_detail(html: str, row: dict[str, Any]) -> dict[str, Any]:
    visible = _strip_tags(html)
    title = _meta_content(html, property_name="og:title") or str(row.get("title") or "")
    description = _meta_content(html, name="description") or _json_field(html, ("description",))
    image_url = _meta_content(html, property_name="og:image")
    price = _json_number(html, ("price", "priceValue"))
    if price is None:
        price = _itemprop_integer(html, "price")
    views = _json_number(html, ("totalViews", "viewsCount", "viewCount"))
    if views is None:
        match = re.search(r'([0-9][0-9\s]*)\s+просмотр', visible, re.I)
        views = int(re.sub(r"\D+", "", match.group(1))) if match else None
    quantity = _json_number(html, ("availableQuantity", "stockCount", "quantity"))
    if quantity is None:
        match = re.search(r'(?:в наличии|осталось|количество)\s*[:—-]?\s*([0-9]+)\s*(?:шт)?', visible, re.I)
        quantity = int(match.group(1)) if match else None
    article = _json_field(html, ("vendorCode", "article", "sku", "partNumber", "oem"))
    if not article:
        article = _extract_article_number(html, visible)
    brand = _json_field(html, ("brandName", "brand")) or _detail_text_value(visible, ("Бренд", "Производитель", "Марка"))
    condition = _json_field(html, ("condition", "conditionName")) or _detail_text_value(visible, ("Состояние",))
    location = _json_field(html, ("locationName", "address", "city"))
    published_at = _json_field(html, ("publishedAt", "publicationDate", "createdAt"))
    return {
        **row,
        "article": article,
        "title": title[:300],
        "price": price if price is not None else row.get("price", ""),
        "quantity": quantity if quantity is not None else "",
        "views": views if views is not None else "",
        "brand": brand,
        "condition": condition,
        "location": location,
        "published_at": published_at,
        "description": description[:5000],
        "image_url": image_url,
        "detail_error": "",
    }
