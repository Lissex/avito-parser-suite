"""Lowest-level HTTP transport primitive: build headers, make one GET
request (optionally through a reused ``Session`` for connection pooling),
and classify a raw response as "Avito blocked us" or "looks like a real
listing page".

Deliberately has almost no dependencies on the rest of the package (only
``constants``) so it can be used both by the proxy pool auditor (which needs
to make raw requests to test candidate proxies) and by the higher-level
fetch/retry/pacing logic in ``http_client`` — without those two ever needing
each other, which would create an import cycle.

``http_requests`` / ``CurlHttpVersion`` are patched directly by tests
(``patch.object(raw_http, 'http_requests', ...)``), so every function here
reads them as plain module globals (never re-imported elsewhere) to stay
patchable.
"""
from __future__ import annotations

import base64
import os
from pathlib import Path
from typing import Any

from . import constants

try:
    from curl_cffi import requests as http_requests
    from curl_cffi.const import CurlHttpVersion
except Exception:  # pragma: no cover
    import requests as http_requests
    CurlHttpVersion = None


def _read_dotenv_value(name: str) -> str:
    env_path = Path(".env")
    if not env_path.exists():
        return ""
    try:
        from dotenv import dotenv_values
        value = dotenv_values(env_path).get(name)
        return str(value or "").strip()
    except Exception:
        prefix = f"{name}="
        for line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or not stripped.startswith(prefix):
                continue
            value = stripped[len(prefix):].strip().strip(chr(34)).strip(chr(39))
            return value.strip()
    return ""


def _decode_cookie_b64(value: str) -> str:
    try:
        return base64.b64decode(value.encode("ascii"), validate=True).decode("utf-8").strip()
    except Exception:
        return ""


def _avito_cookie_header(settings: dict[str, Any]) -> str:
    explicit = str(settings.get("cookies") or "").strip()
    if explicit:
        return explicit
    for key in ("AVITO_PARSER_COOKIES_B64", "AVITO_COOKIES_B64", "AVITO_COOKIE_B64"):
        encoded = str(os.environ.get(key) or "").strip() or _read_dotenv_value(key)
        decoded = _decode_cookie_b64(encoded) if encoded else ""
        if decoded:
            return decoded
    for key in ("AVITO_PARSER_COOKIES", "AVITO_COOKIES", "AVITO_COOKIE"):
        value = str(os.environ.get(key) or "").strip() or _read_dotenv_value(key)
        if value:
            return value
    return ""


def _avito_request_headers(settings: dict[str, Any]) -> dict[str, str]:
    headers = {
        'user-agent': str(settings.get('user_agent') or constants.DEFAULT_USER_AGENT),
        'accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8',
        'accept-language': 'ru-RU,ru;q=0.9,en;q=0.8',
        'accept-encoding': 'gzip, deflate, br',
        'referer': 'https://www.avito.ru/',
        'upgrade-insecure-requests': '1',
        'sec-ch-ua': '"Chromium";v="136", "Not.A/Brand";v="99", "Google Chrome";v="136"',
        'sec-ch-ua-mobile': '?0',
        'sec-ch-ua-platform': '"Windows"',
        'sec-fetch-site': 'same-origin',
        'sec-fetch-mode': 'navigate',
        'sec-fetch-user': '?1',
        'sec-fetch-dest': 'document',
    }
    cookie_header = _avito_cookie_header(settings)
    if cookie_header:
        headers['cookie'] = cookie_header
    return headers


def _avito_http_get(url: str, *, headers: dict[str, str], timeout: float, proxies: dict[str, str] | None, session: Any = None) -> Any:
    kwargs: dict[str, Any] = {
        'headers': headers,
        'timeout': timeout,
        'proxies': proxies,
    }
    if CurlHttpVersion is not None:
        kwargs['impersonate'] = 'chrome136'
        kwargs['http_version'] = CurlHttpVersion.V1_1
    getter = session.get if session is not None else http_requests.get
    try:
        return getter(url, **kwargs)
    except TypeError:
        kwargs.pop('impersonate', None)
        kwargs.pop('http_version', None)
        return getter(url, **kwargs)


def _make_http_session() -> Any:
    """Build a reusable HTTP session so keep-alive connections are pooled per
    concurrency lane instead of paying a fresh TCP/TLS handshake on every
    single request (the original code called the module-level ``.get()``
    helper, which never reused a connection)."""
    try:
        return http_requests.Session()
    except Exception:
        return None


def _avito_access_limited(response: Any) -> bool:
    status_code = int(getattr(response, 'status_code', 0) or 0)
    if status_code in {403, 429}:
        return True
    text = str(getattr(response, 'text', '') or '')
    return 'Доступ ограничен' in text or 'проблема с IP' in text


def _avito_has_items(html: str) -> bool:
    return 'data-marker="item"' in html or 'data-item-id' in html
