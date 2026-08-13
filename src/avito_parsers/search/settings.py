"""Settings load/save/normalize, per-worker-account secrets and paths, and
the aggregate status snapshot (``get_avito_market_status``) that the CLI/API
layer polls while a run is in progress.

This is the layer that ties ``_coerce``, ``constants`` and ``._io`` together
with the lower "pure resource" modules (``.raw_http`` for cookie/auth
plumbing, ``.proxy`` for pool counts, ``.checkpoint`` for per-worker resume
status, ``.articles`` for the auto-loaded article counters) into one place
that answers "what does the operator's dashboard need to show right now".

``get_avito_market_status``/``_set_status``/``_set_runtime_status`` live here
rather than in ``worker.py`` specifically to avoid an import cycle:
``save_avito_market_settings`` (needed by ``worker.py`` to normalize a run's
settings) also needs to read+write the aggregate status, and status
construction needs the worker-profile/settings helpers defined here — putting
both sides in one module keeps the dependency graph acyclic.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from . import constants, state
from ._coerce import _to_bool, _to_float, _to_int, _to_optional_int
from ._io import _csv_row_count, _ensure_dir, _read_json, _write_json
from .articles import _avito_article_count_status
from .checkpoint import _checkpoint_status
from .proxy import _proxy_pool_count, _proxy_quarantine_count, _working_proxy_pool_count
from .raw_http import _avito_cookie_header


def _split_values(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        raw = value.replace(',', '\n').splitlines()
    else:
        raw = list(value)
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        text = str(item or '').strip()
        if not text or text in seen:
            continue
        out.append(text)
        seen.add(text)
    return out


def _worker_number(worker_id: str) -> int | None:
    match = constants.WORKER_ID_PATTERN.fullmatch(str(worker_id or '').strip())
    return int(match.group(1)) if match else None


def _normalize_worker_profiles(value: Any) -> list[dict[str, Any]]:
    supplied = value if isinstance(value, list) else []
    supplied_by_id: dict[str, dict[str, Any]] = {}
    for item in supplied:
        if not isinstance(item, dict):
            continue
        worker_id = str(item.get('id') or '').strip()
        if _worker_number(worker_id) is None or worker_id in supplied_by_id:
            continue
        supplied_by_id[worker_id] = item
    defaults_by_id = {item['id']: item for item in constants.DEFAULT_WORKER_PROFILES}
    worker_ids = set(defaults_by_id) | set(supplied_by_id)
    profiles: list[dict[str, Any]] = []
    for worker_id in sorted(worker_ids, key=lambda item: _worker_number(item) or constants.MAX_WORKER_PROFILES + 1):
        number = _worker_number(worker_id)
        if number is None:
            continue
        default = defaults_by_id.get(worker_id, {})
        item = supplied_by_id.get(worker_id, {})
        user_agent = str(item.get('user_agent') or default.get('user_agent') or constants.DEFAULT_USER_AGENT).strip()
        profiles.append({
            'id': worker_id,
            'name': f'Avito аккаунт {number}',
            'enabled': _to_bool(item.get('enabled'), bool(default.get('enabled', False))),
            'user_agent': user_agent or constants.DEFAULT_USER_AGENT,
            'proxy_pool_id': f'avito_account_{number}',
        })
    return profiles[:constants.MAX_WORKER_PROFILES]


def _load_account_secrets() -> dict[str, str]:
    raw = _read_json(constants.ACCOUNT_SECRETS_PATH, {})
    return {
        key: str(value or '').strip()
        for key, value in raw.items()
        if _worker_number(key) is not None and str(value or '').strip()
    }


def _save_account_secrets(secrets: dict[str, str]) -> None:
    clean = {
        key: str(value or '').strip()
        for key, value in secrets.items()
        if _worker_number(key) is not None and str(value or '').strip()
    }
    _write_json(constants.ACCOUNT_SECRETS_PATH, clean)


def _public_settings(settings: dict[str, Any]) -> dict[str, Any]:
    public = dict(settings)
    public['cookies'] = ''
    secrets = _load_account_secrets()
    legacy_cookie = str(settings.get('cookies') or '').strip()
    profiles: list[dict[str, Any]] = []
    for profile in _normalize_worker_profiles(settings.get('worker_profiles')):
        item = dict(profile)
        item['cookies'] = ''
        item['cookies_configured'] = bool(
            secrets.get(profile['id'])
            or (profile['id'] == 'account_1' and (legacy_cookie or _avito_cookie_header(settings)))
        )
        profiles.append(item)
    public['worker_profiles'] = profiles
    return public


def _normalize_settings(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    current = load_avito_market_settings()
    data = {**current, **(payload or {})}
    return _normalize_read_settings(data)


def load_avito_market_settings() -> dict[str, Any]:
    _ensure_dir()
    return _normalize_read_settings(_read_json(constants.SETTINGS_PATH, constants.DEFAULT_SETTINGS))


def _normalize_read_settings(data: dict[str, Any]) -> dict[str, Any]:
    settings = dict(constants.DEFAULT_SETTINGS)
    settings.update(data or {})
    for key in ('articles', 'urls', 'whitelist_words', 'stop_words', 'seller_blacklist', 'notification_recipients'):
        settings[key] = _split_values(settings.get(key))
    for key in ('search_url_template', 'region', 'category', 'search_query', 'sort_order', 'proxy_url', 'cookies'):
        settings[key] = str(settings.get(key) or '').strip()
    settings['worker_profiles'] = _normalize_worker_profiles(settings.get('worker_profiles'))
    if not settings['search_url_template']:
        settings['search_url_template'] = constants.DEFAULT_SETTINGS['search_url_template']
    if settings.get('sort_order') not in {'default', 'price_asc'}:
        settings['sort_order'] = 'default'
    settings['pages'] = _to_int(settings.get('pages'), 1, 1, 50)
    settings['max_ads'] = _to_int(settings.get('max_ads'), 1500, 0, 100000)
    settings['max_articles_per_run'] = _to_int(settings.get('max_articles_per_run'), 300, 0, 100000)
    settings['free_max_articles_per_run'] = _to_int(settings.get('free_max_articles_per_run'), 0, 0, 100000)
    settings['max_ads_per_article'] = _to_int(settings.get('max_ads_per_article'), 5, 0, 1000)
    settings['price_median_min_count'] = _to_int(settings.get('price_median_min_count'), 3, 0, 1000)
    settings['price_median_low_factor'] = _to_float(settings.get('price_median_low_factor'), 2.0, 1.0)
    settings['price_median_high_factor'] = _to_float(settings.get('price_median_high_factor'), 5.0, 1.0)
    settings['min_price'] = '' if _to_optional_int(settings.get('min_price')) is None else str(_to_optional_int(settings.get('min_price')))
    settings['max_price'] = '' if _to_optional_int(settings.get('max_price')) is None else str(_to_optional_int(settings.get('max_price')))
    settings['max_age_days'] = '' if _to_optional_int(settings.get('max_age_days')) is None else str(_to_optional_int(settings.get('max_age_days')))
    settings['min_delay_sec'] = _to_float(settings.get('min_delay_sec'), 40.0, 0.0)
    settings['max_delay_sec'] = max(settings['min_delay_sec'], _to_float(settings.get('max_delay_sec'), 50.0, 0.0))
    settings['pause_after_requests'] = _to_int(settings.get('pause_after_requests'), 25, 0, 100000)
    settings['pause_after_sec'] = _to_float(settings.get('pause_after_sec'), 120.0, 0.0)
    settings['long_pause_after_requests'] = _to_int(settings.get('long_pause_after_requests'), 500, 0, 100000)
    settings['long_pause_after_sec'] = _to_float(settings.get('long_pause_after_sec'), 600.0, 0.0)
    settings['timeout_sec'] = _to_float(settings.get('timeout_sec'), 35.0, 5.0)
    settings['retries'] = _to_int(settings.get('retries'), 2, 0, 5)
    settings['concurrency'] = _to_int(settings.get('concurrency'), 1, 1, 64)
    settings['proxy_audit_batch_size'] = _to_int(settings.get('proxy_audit_batch_size'), 30, 1, 1000)
    settings['proxy_max_requests_per_run'] = _to_int(settings.get('proxy_max_requests_per_run'), 500, 0, 100000)
    settings['proxy_cooldown_sec'] = _to_float(settings.get('proxy_cooldown_sec'), 3600.0, 0.0)
    settings['proxy_quarantine_first_sec'] = _to_float(settings.get('proxy_quarantine_first_sec'), 5400.0, 0.0)
    settings['proxy_quarantine_second_sec'] = _to_float(settings.get('proxy_quarantine_second_sec'), 21600.0, 0.0)
    settings['proxy_quarantine_third_sec'] = _to_float(settings.get('proxy_quarantine_third_sec'), 43200.0, 0.0)
    settings['limit_pause_after_errors'] = _to_int(settings.get('limit_pause_after_errors'), 3, 1, 1000)
    settings['limit_pause_sec'] = _to_float(settings.get('limit_pause_sec'), 1200.0, 0.0)
    settings['limit_pause_max_cycles'] = _to_int(settings.get('limit_pause_max_cycles'), 3, 0, 1000)
    settings['worker_start_stagger_sec'] = _to_float(settings.get('worker_start_stagger_sec'), 20.0, 0.0)
    settings['monitor_interval_min'] = _to_int(settings.get('monitor_interval_min'), 60, 1, 1440)
    settings['run_mode'] = 'monitor' if str(settings.get('run_mode') or '').lower() == 'monitor' else 'once'
    for key in ('auto_load_articles', 'resume_from_checkpoint', 'strict_article_match', 'price_median_filter_enabled', 'only_new_condition', 'ignore_reserved', 'ignore_promoted', 'parse_views', 'parse_phone', 'use_proxy_pool', 'save_csv', 'save_xlsx', 'save_json', 'save_db', 'notify_telegram', 'notify_vk', 'separate_files'):
        settings[key] = _to_bool(settings.get(key), bool(constants.DEFAULT_SETTINGS.get(key, False)))
    return settings


def save_avito_market_settings(payload: dict[str, Any]) -> dict[str, Any]:
    incoming = dict(payload or {})
    current = load_avito_market_settings()
    secrets = _load_account_secrets()
    legacy_cookie = str(incoming.get('cookies') or current.get('cookies') or '').strip()
    if legacy_cookie and not secrets.get('account_1'):
        secrets['account_1'] = legacy_cookie

    clean_profiles: list[dict[str, Any]] = []
    for profile in incoming.get('worker_profiles') or []:
        if not isinstance(profile, dict):
            continue
        worker_id = str(profile.get('id') or '').strip()
        if _worker_number(worker_id) is None:
            continue
        cookie_value = str(profile.get('cookies') or '').strip()
        if cookie_value:
            secrets[worker_id] = cookie_value
        clean_profile = dict(profile)
        clean_profile.pop('cookies', None)
        clean_profile.pop('cookies_configured', None)
        clean_profiles.append(clean_profile)
    if clean_profiles:
        incoming['worker_profiles'] = clean_profiles
    incoming['cookies'] = ''
    _save_account_secrets(secrets)

    settings = _normalize_settings(incoming)
    _write_json(constants.SETTINGS_PATH, settings)
    status = get_avito_market_status()
    status['settings'] = _public_settings(settings)
    _write_json(constants.STATUS_PATH, status)
    return settings


def _output_status() -> dict[str, Any]:
    return {
        'csv': str(constants.CSV_PATH),
        'xlsx': str(constants.XLSX_PATH),
        'json': str(constants.JSON_PATH),
        'exists': constants.CSV_PATH.exists() or constants.XLSX_PATH.exists() or constants.JSON_PATH.exists(),
        'csv_exists': constants.CSV_PATH.exists(),
        'xlsx_exists': constants.XLSX_PATH.exists(),
        'json_exists': constants.JSON_PATH.exists(),
        'rows': _csv_row_count(),
    }


def _worker_paths(worker_id: str) -> dict[str, Path]:
    if _worker_number(worker_id) is None:
        raise ValueError('Некорректный идентификатор воркера Avito')
    suffix = '' if worker_id == 'account_1' else f'_{worker_id}'
    return {
        '_proxy_list_path': constants.DATA_DIR / ('proxies.txt' if worker_id == 'account_1' else f'proxies{suffix}.txt'),
        '_working_proxy_list_path': constants.DATA_DIR / ('working_proxies.txt' if worker_id == 'account_1' else f'working_proxies{suffix}.txt'),
        '_proxy_quarantine_path': constants.DATA_DIR / ('quarantined_proxies.json' if worker_id == 'account_1' else f'quarantined_proxies{suffix}.json'),
        '_proxy_audit_state_path': constants.DATA_DIR / ('proxy_audit_state.json' if worker_id == 'account_1' else f'proxy_audit_state{suffix}.json'),
        '_checkpoint_path': constants.DATA_DIR / f'checkpoint_{worker_id}.json',
        '_partial_csv_path': constants.DATA_DIR / f'partial_{worker_id}.csv',
    }


def _worker_profile_statuses(settings: dict[str, Any]) -> list[dict[str, Any]]:
    secrets = _load_account_secrets()
    legacy_cookie = str(settings.get('cookies') or '').strip()
    result: list[dict[str, Any]] = []
    for profile in _normalize_worker_profiles(settings.get('worker_profiles')):
        scoped = {**settings, **_worker_paths(profile['id'])}
        configured = bool(
            secrets.get(profile['id'])
            or (profile['id'] == 'account_1' and (legacy_cookie or _avito_cookie_header(settings)))
        )
        result.append({
            **profile,
            'cookies_configured': configured,
            'proxy_pool_count': _proxy_pool_count(scoped),
            'working_proxy_pool_count': _working_proxy_pool_count(scoped),
            'proxy_quarantine_count': _proxy_quarantine_count(scoped),
            'checkpoint': _checkpoint_status(scoped),
        })
    return result


def _runtime_worker_settings(settings: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any]:
    worker_id = profile['id']
    secrets = _load_account_secrets()
    cookie = secrets.get(worker_id, '')
    if worker_id == 'account_1' and not cookie:
        cookie = str(settings.get('cookies') or '').strip() or _avito_cookie_header(settings)
    scoped = {
        **settings,
        **_worker_paths(worker_id),
        '_worker_id': worker_id,
        '_worker_name': profile['name'],
        'cookies': cookie,
        'user_agent': profile.get('user_agent') or constants.DEFAULT_USER_AGENT,
    }
    return scoped


def _aggregate_checkpoint(workers: list[dict[str, Any]]) -> dict[str, Any]:
    checkpoints = [item.get('checkpoint') or {} for item in workers]
    existing = [item for item in checkpoints if item.get('exists')]
    if not existing:
        return {'exists': False}
    return {
        'exists': True,
        'completed': bool(existing) and all(bool(item.get('completed')) for item in existing),
        'done_pages': sum(int(item.get('done_pages') or 0) for item in existing),
        'done_article_groups': sum(int(item.get('done_article_groups') or 0) for item in existing),
        'total_article_groups': sum(int(item.get('total_article_groups') or 0) for item in existing),
        'rows': sum(int(item.get('rows') or 0) for item in existing),
        'updated_at': max((str(item.get('updated_at') or '') for item in existing), default=''),
    }


def _default_status() -> dict[str, Any]:
    settings = load_avito_market_settings() if constants.SETTINGS_PATH.exists() else dict(constants.DEFAULT_SETTINGS)
    worker_profiles = _worker_profile_statuses(settings)
    return {
        'running': False,
        'message': 'Avito parser ожидает запуска',
        'error': None,
        'started_at': None,
        'finished_at': None,
        'rows': 0,
        'current_url': '',
        'current_page': 0,
        'total_pages': 0,
        'progress': 0,
        'output': _output_status(),
        'settings': _public_settings(settings),
        'worker_profiles': worker_profiles,
        'workers': [],
        'proxy_pool_count': sum(int(item.get('proxy_pool_count') or 0) for item in worker_profiles),
        'working_proxy_pool_count': sum(int(item.get('working_proxy_pool_count') or 0) for item in worker_profiles),
        'checkpoint': _aggregate_checkpoint(worker_profiles),
        **_avito_article_count_status(settings),
    }


def _auth_status(settings: dict[str, Any]) -> dict[str, bool]:
    profiles = _worker_profile_statuses(settings)
    configured = [item for item in profiles if item.get('enabled') and item.get('cookies_configured')]
    return {
        "auth_cookie_configured": bool(configured),
        "auth_workers_configured": len(configured),
    }


def get_avito_market_status() -> dict[str, Any]:
    status = _read_json(constants.STATUS_PATH, _default_status())
    running = state.task is not None and not state.task.done()
    status['running'] = running
    output_rows = _csv_row_count()
    status['output'] = _output_status()
    settings = load_avito_market_settings() if constants.SETTINGS_PATH.exists() else dict(constants.DEFAULT_SETTINGS)
    worker_profiles = _worker_profile_statuses(settings)
    status['settings'] = _public_settings(settings)
    status['worker_profiles'] = worker_profiles
    status['proxy_pool_count'] = sum(int(item.get('proxy_pool_count') or 0) for item in worker_profiles)
    status['working_proxy_pool_count'] = sum(int(item.get('working_proxy_pool_count') or 0) for item in worker_profiles)
    status['proxy_quarantine_count'] = sum(int(item.get('proxy_quarantine_count') or 0) for item in worker_profiles)
    status['checkpoint'] = _aggregate_checkpoint(status.get('workers') or worker_profiles)
    status.update(_auth_status(settings))
    status.update(_avito_article_count_status(settings))
    if not running:
        status['rows'] = int(status.get('rows') or output_rows)
    status['items_count'] = int(status.get('rows') or output_rows)
    status['updated_at'] = status.get('finished_at') or status.get('started_at') or ''
    return status


def _set_status(**updates: Any) -> None:
    with state.status_lock:
        status = get_avito_market_status()
        status.update(updates)
        _write_json(constants.STATUS_PATH, status)


def _set_runtime_status(settings: dict[str, Any], **updates: Any) -> None:
    runtime_callback = settings.get('_runtime_status_callback')
    if callable(runtime_callback):
        runtime_callback(settings, updates)
        return
    worker_id = str(settings.get('_worker_id') or '').strip()
    if not worker_id:
        _set_status(**updates)
        return
    with state.status_lock:
        status = _read_json(constants.STATUS_PATH, _default_status())
        workers = list(status.get('workers') or [])
        worker = next((dict(item) for item in workers if item.get('id') == worker_id), {
            'id': worker_id,
            'name': settings.get('_worker_name') or worker_id,
        })
        worker.update(updates)
        checkpoint = _checkpoint_status(settings)
        worker['checkpoint'] = checkpoint
        worker['article_count'] = int(settings.get('_assigned_article_count') or worker.get('article_count') or checkpoint.get('total_article_groups') or 0)
        if checkpoint.get('done_article_groups') is not None:
            worker['done_article_groups'] = int(checkpoint.get('done_article_groups') or 0)
        if worker.get('article_count'):
            worker['progress'] = int(int(worker.get('done_article_groups') or 0) * 100 / int(worker['article_count']))
        workers = [item for item in workers if item.get('id') != worker_id] + [worker]
        workers.sort(key=lambda item: str(item.get('id') or ''))
        status['workers'] = workers
        done_groups = sum(int(item.get('done_article_groups') or 0) for item in workers)
        total_groups = sum(int(item.get('article_count') or 0) for item in workers)
        status['rows'] = sum(int(item.get('rows') or 0) for item in workers)
        status['progress'] = int(done_groups * 100 / max(1, total_groups))
        status['current_article'] = worker.get('current_article') or ''
        status['message'] = f"{worker.get('name')}: {worker.get('message') or 'работает'}"
        status['checkpoint'] = _aggregate_checkpoint(workers)
        _write_json(constants.STATUS_PATH, status)
