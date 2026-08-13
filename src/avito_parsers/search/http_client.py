"""High-level "fetch one Avito URL" used by every worker loop: picks a proxy,
makes the request, retries on failure/blocking (marking the proxy bad as it
goes), and paces requests between calls per the configured delay/pause
settings.

Sits above ``.raw_http`` (the actual HTTP primitive) and ``.proxy`` (pool
selection/health bookkeeping) without either of those needing to know about
this module, so there is no cycle.
"""
from __future__ import annotations

import asyncio
import random
import re
from typing import Any

from .._pacing import periodic_pause_seconds
from .proxy import _mark_runtime_proxy_bad, _pick_proxy, _record_runtime_proxy_result
from .raw_http import _avito_access_limited, _avito_http_get, _avito_request_headers
from .settings import _set_runtime_status


async def _fetch(url: str, settings: dict[str, Any], session: Any = None) -> str:
    headers = _avito_request_headers(settings)
    last_exc: Exception | None = None
    for attempt in range(int(settings.get('retries', 0)) + 1):
        proxy_url = ''
        try:
            proxy_url = _pick_proxy(settings)
            proxies = {'http': proxy_url, 'https': proxy_url} if proxy_url else None
            response = await asyncio.to_thread(
                _avito_http_get,
                url,
                headers=headers,
                timeout=settings['timeout_sec'],
                proxies=proxies,
                session=session,
            )
            if _avito_access_limited(response):
                reason = f'HTTP {getattr(response, "status_code", 0)} Avito access limited'
                _mark_runtime_proxy_bad(settings, proxy_url, reason)
                raise RuntimeError(reason)
            if getattr(response, 'status_code', 0) >= 400:
                reason = f'HTTP {response.status_code}'
                _mark_runtime_proxy_bad(settings, proxy_url, reason)
                raise RuntimeError(reason)
            if proxy_url:
                _record_runtime_proxy_result(settings, proxy_url, True)
            return response.text
        except Exception as exc:
            last_exc = exc
            exc_text = str(exc)
            if proxy_url and not re.match(r'^HTTP \d+', exc_text):
                _mark_runtime_proxy_bad(settings, proxy_url, exc_text)
            if attempt < int(settings.get('retries', 0)):
                await asyncio.sleep(min(5, 1 + attempt * 2))
    raise RuntimeError(str(last_exc or 'Avito не ответил'))


async def _sleep_between_avito_requests(settings: dict[str, Any], request_count: int) -> None:
    # pause_after_requests / long_pause_after_requests were calibrated for a
    # single sequential lane (one request in flight at a time). With
    # concurrency > 1, several lanes share the same real-request counter and
    # blow past those thresholds N times faster than intended, which used to
    # mean several lanes independently hit a 120s/600s pause within seconds
    # of each other instead of roughly once every few minutes of wall clock.
    # Scaling the thresholds by concurrency keeps the same wall-clock pacing
    # while still letting concurrency multiply raw throughput in between.
    concurrency = max(1, int(settings.get('concurrency') or 1))
    pause_sec, is_long = periodic_pause_seconds(
        request_count,
        long_every=int(settings.get('long_pause_after_requests') or 0) * concurrency,
        long_pause=float(settings.get('long_pause_after_sec') or 0),
        short_every=int(settings.get('pause_after_requests') or 0) * concurrency,
        short_pause=float(settings.get('pause_after_sec') or 0),
    )
    if pause_sec > 0:
        reason = 'большая пауза' if is_long else 'пауза'
        _set_runtime_status(settings, message=f'{reason} после {request_count} запросов ({int(pause_sec)} сек)')
        await asyncio.sleep(pause_sec)
    await asyncio.sleep(random.uniform(settings['min_delay_sec'], settings['max_delay_sec']))
