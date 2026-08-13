"""Proxy pool management: load the raw/working proxy lists from disk,
quarantine proxies that get us blocked, track per-run usage/cooldown state on
the settings dict, pick a proxy for the next request, and periodically
re-audit the raw pool against a real Avito URL to refresh the "working" list.

Also owns ``configure_article_source`` (wires an integrator-supplied article
loader into ``state.article_source_loader``) since historically it lived
right alongside this code in the monolith; it has nothing to do with proxies
but is small enough not to warrant its own module.

Depends on ``constants`` (paths, quarantine TTLs, audit URL/concurrency),
``state`` (the quarantine file lock), ``._io`` (json/path helpers) and
``.raw_http`` (the actual HTTP probe used by the auditor).
"""
from __future__ import annotations

import asyncio
import json
import random
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from . import constants, state
from ._io import _ensure_dir, _now, _read_json, _runtime_path, _write_json
from .raw_http import _avito_access_limited, _avito_has_items, _avito_http_get, _avito_request_headers


def configure_article_source(loader: Callable[[], Iterable[str]] | None) -> None:
    """Attach an optional application-specific article source.

    The standalone package has no inventory dependency. Integrators can provide
    a callable that returns currently relevant part numbers; CLI users normally
    pass articles explicitly or through a text/CSV file.
    """
    state.article_source_loader = loader


def _normalize_proxy_line(line: str) -> str:
    text = str(line or '').strip()
    if not text or text.startswith('#'):
        return ''
    if '://' in text:
        return text
    if '@' in text:
        return f'http://{text}'
    parts = text.split(':')
    if len(parts) >= 4:
        host, port, login = parts[0].strip(), parts[1].strip(), parts[2].strip()
        password = ':'.join(parts[3:]).strip()
        if host and port and login and password:
            return f'http://{login}:{password}@{host}:{port}'
    if len(parts) == 2 and parts[0].strip() and parts[1].strip():
        return f'http://{parts[0].strip()}:{parts[1].strip()}'
    return text


def _load_proxy_pool_from(path: Path) -> list[str]:
    if not path.exists():
        return []
    proxies: list[str] = []
    seen: set[str] = set()
    for line in path.read_text(encoding='utf-8', errors='ignore').splitlines():
        proxy = _normalize_proxy_line(line)
        if proxy and proxy not in seen:
            proxies.append(proxy)
            seen.add(proxy)
    return proxies


def _load_proxy_pool(settings: dict[str, Any] | None = None) -> list[str]:
    return _load_proxy_pool_from(_runtime_path(settings, '_proxy_list_path', constants.PROXY_LIST_PATH))


def _load_working_proxy_pool(settings: dict[str, Any] | None = None) -> list[str]:
    return _load_proxy_pool_from(_runtime_path(settings, '_working_proxy_list_path', constants.WORKING_PROXY_LIST_PATH))


def _proxy_pool_count(settings: dict[str, Any] | None = None) -> int:
    return len(_load_proxy_pool(settings))


def _working_proxy_pool_count(settings: dict[str, Any] | None = None) -> int:
    return len(_load_working_proxy_pool(settings))


def _proxy_key(proxy_url: str) -> str:
    if not proxy_url:
        return ''
    try:
        parsed = urlparse(proxy_url)
        if parsed.hostname and parsed.port:
            return f'{parsed.hostname}:{parsed.port}'
    except Exception:
        pass
    return str(proxy_url or '').strip()


def _read_proxy_quarantine(settings: dict[str, Any] | None = None) -> dict[str, Any]:
    with state.proxy_quarantine_lock:
        path = _runtime_path(settings, '_proxy_quarantine_path', constants.PROXY_QUARANTINE_PATH)
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}


def _write_proxy_quarantine(data: dict[str, Any], settings: dict[str, Any] | None = None) -> None:
    _ensure_dir()
    path = _runtime_path(settings, '_proxy_quarantine_path', constants.PROXY_QUARANTINE_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


def _clean_proxy_quarantine(settings: dict[str, Any] | None = None) -> dict[str, Any]:
    data = _read_proxy_quarantine(settings)
    now = time.time()
    active: dict[str, Any] = {}
    for key, item in data.items():
        if not isinstance(item, dict):
            continue
        until = float(item.get('until') or 0)
        if until > now:
            active[key] = item
    return active


def _proxy_quarantine_count(settings: dict[str, Any] | None = None) -> int:
    return len(_clean_proxy_quarantine(settings))


def _is_quarantined_proxy(proxy_url: str, settings: dict[str, Any] | None = None) -> bool:
    key = _proxy_key(proxy_url)
    return bool(key and key in _clean_proxy_quarantine(settings))


def _proxy_quarantine_ttl(settings: dict[str, Any] | None, strikes: int) -> float:
    settings = settings or {}
    if strikes <= 1:
        return float(settings.get('proxy_quarantine_first_sec') or 5400.0)
    if strikes == 2:
        return float(settings.get('proxy_quarantine_second_sec') or 21600.0)
    return float(settings.get('proxy_quarantine_third_sec') or 43200.0)


def _quarantine_proxy(proxy_url: str, reason: str, settings: dict[str, Any] | None = None, ttl_sec: float | None = None) -> None:
    key = _proxy_key(proxy_url)
    if not key:
        return
    with state.proxy_quarantine_lock:
        data = _read_proxy_quarantine(settings)
        previous = data.get(key) if isinstance(data.get(key), dict) else {}
        strikes = int(previous.get('strikes') or 0) + 1
        ttl = float(ttl_sec if ttl_sec is not None else _proxy_quarantine_ttl(settings, strikes))
        data[key] = {'reason': reason[:120], 'until': time.time() + ttl, 'updated_at': _now(), 'strikes': strikes}
        _write_proxy_quarantine(data, settings)


def _release_proxy_quarantine(proxy_url: str, settings: dict[str, Any] | None = None) -> bool:
    key = _proxy_key(proxy_url)
    if not key:
        return False
    with state.proxy_quarantine_lock:
        data = _read_proxy_quarantine(settings)
        if key not in data:
            return False
        data.pop(key, None)
        _write_proxy_quarantine(data, settings)
    return True


def _runtime_proxy_state(settings: dict[str, Any], proxy_url: str) -> dict[str, Any]:
    states = settings.setdefault('_runtime_proxy_state', {})
    key = _proxy_key(proxy_url)
    proxy_state = states.setdefault(key, {'requests': 0, 'successes': 0, 'errors': 0, 'last_used': 0.0, 'cooldown_until': 0.0})
    return proxy_state


def _proxy_runtime_available(settings: dict[str, Any], proxy_url: str) -> bool:
    max_requests = int(settings.get('proxy_max_requests_per_run') or 0)
    cooldown_sec = float(settings.get('proxy_cooldown_sec') or 0)
    if max_requests <= 0:
        return True
    proxy_state = _runtime_proxy_state(settings, proxy_url)
    now = time.time()
    cooldown_until = float(proxy_state.get('cooldown_until') or 0)
    if cooldown_until > now:
        return False
    if cooldown_until and cooldown_until <= now:
        proxy_state['requests'] = 0
        proxy_state['cooldown_until'] = 0.0
    if int(proxy_state.get('requests') or 0) >= max_requests:
        if cooldown_sec > 0:
            proxy_state['cooldown_until'] = now + cooldown_sec
        return False
    return True


def _record_runtime_proxy_result(settings: dict[str, Any], proxy_url: str, success: bool) -> None:
    if not proxy_url or str(settings.get('proxy_url') or '').strip():
        return
    proxy_state = _runtime_proxy_state(settings, proxy_url)
    proxy_state['requests'] = int(proxy_state.get('requests') or 0) + 1
    proxy_state['last_used'] = time.time()
    if success:
        proxy_state['successes'] = int(proxy_state.get('successes') or 0) + 1
    else:
        proxy_state['errors'] = int(proxy_state.get('errors') or 0) + 1
    max_requests = int(settings.get('proxy_max_requests_per_run') or 0)
    cooldown_sec = float(settings.get('proxy_cooldown_sec') or 0)
    if max_requests > 0 and int(proxy_state.get('requests') or 0) >= max_requests and cooldown_sec > 0:
        proxy_state['cooldown_until'] = time.time() + cooldown_sec
    if str(settings.get('_runtime_current_proxy') or '') == proxy_url:
        sticky_requests = int(settings.get('_runtime_current_proxy_requests') or 0) + 1
        settings['_runtime_current_proxy_requests'] = sticky_requests
        if max_requests > 0 and sticky_requests >= max_requests:
            _release_runtime_proxy(settings, proxy_url)


def _release_runtime_proxy(settings: dict[str, Any], proxy_url: str = '') -> bool:
    current = str(settings.get('_runtime_current_proxy') or '')
    if not current or (proxy_url and current != proxy_url):
        return False
    settings.pop('_runtime_current_proxy', None)
    settings.pop('_runtime_current_proxy_requests', None)
    settings['_runtime_proxy_rotations'] = int(settings.get('_runtime_proxy_rotations') or 0) + 1
    return True


def _runtime_proxy_snapshot(settings: dict[str, Any]) -> dict[str, int]:
    states = settings.get('_runtime_proxy_state')
    if not isinstance(states, dict):
        return {
            'used_count': 0,
            'cooldown_count': 0,
            'request_count': 0,
            'sticky_requests': int(settings.get('_runtime_current_proxy_requests') or 0),
            'sticky_limit': int(settings.get('proxy_max_requests_per_run') or 0),
            'rotation_count': int(settings.get('_runtime_proxy_rotations') or 0),
        }
    now = time.time()
    return {
        'used_count': len(states),
        'cooldown_count': sum(1 for state_item in states.values() if isinstance(state_item, dict) and float(state_item.get('cooldown_until') or 0) > now),
        'request_count': sum(int(state_item.get('requests') or 0) for state_item in states.values() if isinstance(state_item, dict)),
        'sticky_requests': int(settings.get('_runtime_current_proxy_requests') or 0),
        'sticky_limit': int(settings.get('proxy_max_requests_per_run') or 0),
        'rotation_count': int(settings.get('_runtime_proxy_rotations') or 0),
    }


def _pick_proxy(settings: dict[str, Any]) -> str:
    manual = str(settings.get('proxy_url') or '').strip()
    if manual:
        return manual
    if not settings.get('use_proxy_pool', True):
        return ''
    pool = [
        proxy
        for proxy in (_load_working_proxy_pool(settings) or _load_proxy_pool(settings))
        if not _is_quarantined_proxy(proxy, settings)
    ]
    if not pool:
        return ''
    bad = settings.get('_runtime_bad_proxies')
    if not isinstance(bad, set):
        bad = set()
    current = str(settings.get('_runtime_current_proxy') or '')
    if current:
        if current in pool and current not in bad and _proxy_runtime_available(settings, current):
            return current
        _release_runtime_proxy(settings, current)
    available = [proxy for proxy in pool if proxy not in bad and _proxy_runtime_available(settings, proxy)]
    if not available:
        raise RuntimeError('Нет доступных рабочих прокси Avito: все в отдыхе или карантине')
    def score(proxy: str) -> tuple[int, float]:
        proxy_state = _runtime_proxy_state(settings, proxy)
        return int(proxy_state.get('requests') or 0), float(proxy_state.get('last_used') or 0.0)
    available.sort(key=score)
    best_requests = score(available[0])[0]
    candidates = [proxy for proxy in available if score(proxy)[0] <= best_requests + 1][:12]
    selected = random.choice(candidates)
    settings['_runtime_current_proxy'] = selected
    settings['_runtime_current_proxy_requests'] = 0
    return selected


def _proxy_public_label(proxy_url: str) -> str:
    if not proxy_url:
        return 'direct'
    try:
        parsed = urlparse(proxy_url)
        if parsed.hostname and parsed.port:
            return f'{parsed.hostname}:{parsed.port}'
        return parsed.hostname or 'proxy'
    except Exception:
        return 'proxy'


def _mark_runtime_proxy_bad(settings: dict[str, Any], proxy_url: str, reason: str) -> None:
    if not proxy_url or str(settings.get('proxy_url') or '').strip():
        return
    _record_runtime_proxy_result(settings, proxy_url, False)
    _release_runtime_proxy(settings, proxy_url)
    bad = settings.setdefault('_runtime_bad_proxies', set())
    if isinstance(bad, set):
        bad.add(proxy_url)
    failures = settings.setdefault('_runtime_proxy_failures', {})
    if isinstance(failures, dict):
        label = _proxy_public_label(proxy_url)
        failures[label] = reason[:120]
    if 'access limited' in reason.lower() or 'http 403' in reason.lower() or 'http 429' in reason.lower():
        _quarantine_proxy(proxy_url, reason, settings=settings)


def _select_proxy_audit_batch(source_pool: list[str], batch_size: int, settings: dict[str, Any] | None = None) -> tuple[list[str], int, int, bool]:
    if not source_pool:
        return [], 0, 0, False
    state_path = _runtime_path(settings, '_proxy_audit_state_path', constants.PROXY_AUDIT_STATE_PATH)
    audit_state = _read_json(state_path, {})
    source_keys = [_proxy_key(proxy) for proxy in source_pool]
    pool_marker = '|'.join(source_keys)
    if audit_state.get('pool_marker') != pool_marker:
        cursor = 0
    else:
        cursor = int(audit_state.get('cursor') or 0) % len(source_pool)
    count = min(max(1, int(batch_size or 1)), len(source_pool))
    end = cursor + count
    if end <= len(source_pool):
        batch = source_pool[cursor:end]
    else:
        batch = source_pool[cursor:] + source_pool[:end - len(source_pool)]
    next_cursor = end % len(source_pool)
    cycle_completed = end >= len(source_pool)
    return batch, cursor, next_cursor, cycle_completed


def _save_proxy_audit_cursor(source_pool: list[str], cursor: int, settings: dict[str, Any] | None = None) -> None:
    state_path = _runtime_path(settings, '_proxy_audit_state_path', constants.PROXY_AUDIT_STATE_PATH)
    _write_json(state_path, {
        'cursor': int(cursor),
        'pool_marker': '|'.join(_proxy_key(proxy) for proxy in source_pool),
        'source_count': len(source_pool),
        'updated_at': _now(),
    })


async def _refresh_working_proxy_pool(settings: dict[str, Any]) -> dict[str, Any]:
    if str(settings.get('proxy_url') or '').strip() or not settings.get('use_proxy_pool', True):
        return {'enabled': False, 'source_count': _proxy_pool_count(settings), 'working_count': _working_proxy_pool_count(settings)}
    source_pool = _load_proxy_pool(settings)
    batch_size = int(settings.get('proxy_audit_batch_size') or 30)
    pool, batch_start, next_cursor, cycle_completed = _select_proxy_audit_batch(source_pool, batch_size, settings)
    working_path = _runtime_path(settings, '_working_proxy_list_path', constants.WORKING_PROXY_LIST_PATH)
    if not pool:
        working_path.parent.mkdir(parents=True, exist_ok=True)
        working_path.write_text('', encoding='utf-8')
        return {'enabled': True, 'source_count': len(source_pool), 'audited_count': 0, 'working_count': 0, 'blocked_count': 0, 'error_count': 0, 'quarantine_count': _proxy_quarantine_count(settings)}

    headers = _avito_request_headers(settings)
    timeout = min(float(settings.get('timeout_sec') or 35.0), 14.0)

    def test_proxy(proxy_url: str) -> tuple[str, str]:
        proxies = {'http': proxy_url, 'https': proxy_url}
        try:
            response = _avito_http_get(constants.PROXY_AUDIT_URL, headers=headers, timeout=timeout, proxies=proxies)
            if _avito_access_limited(response):
                if not _is_quarantined_proxy(proxy_url, settings):
                    _quarantine_proxy(proxy_url, f'HTTP {getattr(response, "status_code", 0)} Avito access limited', settings=settings)
                return proxy_url, 'blocked'
            if int(getattr(response, 'status_code', 0) or 0) == 200 and _avito_has_items(str(getattr(response, 'text', '') or '')):
                released = _release_proxy_quarantine(proxy_url, settings)
                return proxy_url, 'ok_recovered' if released else 'ok'
            return proxy_url, f'http_{getattr(response, "status_code", 0)}'
        except Exception:
            return proxy_url, 'error'

    sem = asyncio.Semaphore(constants.PROXY_AUDIT_CONCURRENCY)

    async def run(proxy_url: str) -> tuple[str, str]:
        async with sem:
            return await asyncio.to_thread(test_proxy, proxy_url)

    results = await asyncio.gather(*(run(proxy) for proxy in pool))
    _save_proxy_audit_cursor(source_pool, next_cursor, settings)
    tested = {proxy for proxy, _ in results}
    successful = {proxy for proxy, result in results if result in {'ok', 'ok_recovered'}}
    source_set = set(source_pool)
    quarantined_keys = set(_clean_proxy_quarantine(settings))
    candidates = {
        proxy for proxy in _load_working_proxy_pool(settings)
        if proxy in source_set and proxy not in tested and _proxy_key(proxy) not in quarantined_keys
    }
    candidates.update(successful)
    working = [proxy for proxy in source_pool if proxy in candidates and _proxy_key(proxy) not in quarantined_keys]
    working_path.parent.mkdir(parents=True, exist_ok=True)
    working_path.write_text('\n'.join(working) + ('\n' if working else ''), encoding='utf-8')
    blocked_count = sum(1 for _, result in results if result == 'blocked')
    error_count = sum(1 for _, result in results if result == 'error')
    recovered_count = sum(1 for _, result in results if result == 'ok_recovered')
    ok_count = sum(1 for _, result in results if result in {'ok', 'ok_recovered'})
    other_count = len(results) - ok_count - blocked_count - error_count
    return {
        'enabled': True,
        'status': 'completed',
        'source_count': len(source_pool),
        'audited_count': len(pool),
        'batch_size': batch_size,
        'batch_start': batch_start,
        'next_cursor': next_cursor,
        'cycle_completed': cycle_completed,
        'ok_count': ok_count,
        'recovered_count': recovered_count,
        'working_count': len(working),
        'blocked_count': blocked_count,
        'error_count': error_count,
        'other_count': other_count,
        'quarantine_count': _proxy_quarantine_count(settings),
        'updated_at': _now(),
    }


def _is_avito_limit_error(exc: Any) -> bool:
    text = str(exc or '').lower()
    return (
        'access limited' in text
        or 'http 403' in text
        or 'http 429' in text
        or 'доступ ограничен' in text
        or 'все в отдыхе или карантине' in text
        or 'net rabochih proxy avito' in text
    )


def _is_transient_proxy_error(exc: Any) -> bool:
    text = str(exc or '').lower()
    return any(marker in text for marker in (
        'connect tunnel failed',
        'tunnel failed',
        'proxy connection failed',
        'err_proxy_connection_failed',
        'err_tunnel_connection_failed',
        'response 502',
        'http 500',
        'http 502',
        'http 503',
        'http 504',
        'bad gateway',
        'connection reset',
        'connection refused',
        'connection aborted',
        'could not connect',
        "couldn\'t connect",
        'cannot connect',
        'timed out',
        'timeout',
        'curl: (7)',
        'curl: (28)',
        'curl: (35)',
        'curl: (52)',
        'curl: (56)',
        'empty reply from server',
    ))
