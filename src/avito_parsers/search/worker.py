"""Top-level run orchestration: validate which worker accounts are active,
fetch+filter+persist rows for one worker's assigned sources, fan out across
all enabled worker accounts, and the public entry points
(``start_avito_market_parser`` / ``stop_avito_market_parser`` /
``run_avito_market_parser`` / ``run_avito_market_parser_for_articles``) that
the CLI and any host application call.

This is the top of the dependency graph — it is the only module that needs
nearly everything else in the package — so nothing else may import from it.
"""
from __future__ import annotations

import asyncio
import random
from pathlib import Path
from typing import Any

from . import constants, state
from .._pacing import periodic_pause_seconds
from .articles import _effective_articles
from .checkpoint import (
    _checkpoint_rows,
    _checkpoint_status,
    _group_sources,
    _load_resume_checkpoint,
    _partition_sources,
    _save_parser_checkpoint,
)
from .extraction import _extract_from_html
from .filters import _filter_only_new_condition, _filter_rows
from .http_client import _fetch, _sleep_between_avito_requests
from .raw_http import _make_http_session
from .outputs import (
    _prepare_output_rows,
    _write_outputs,
    _write_runtime_outputs,
    write_avito_market_outputs_to_paths,
)
from .proxy import (
    _is_avito_limit_error,
    _is_transient_proxy_error,
    _proxy_pool_count,
    _runtime_proxy_snapshot,
    _working_proxy_pool_count,
)
from .proxy import _refresh_working_proxy_pool
from .settings import (
    _normalize_read_settings,
    _normalize_worker_profiles,
    _runtime_worker_settings,
    _set_runtime_status,
    _set_status,
    _worker_profile_statuses,
    get_avito_market_status,
    load_avito_market_settings,
    save_avito_market_settings,
)
from .urls import (
    _alternate_search_status,
    _build_source_urls,
    _is_alternate_source,
    _should_skip_alternate_source,
    _url_for_page,
)


def _active_worker_settings(settings: dict[str, Any]) -> list[dict[str, Any]]:
    workers: list[dict[str, Any]] = []
    for profile in _normalize_worker_profiles(settings.get('worker_profiles')):
        if not profile.get('enabled'):
            continue
        scoped = _runtime_worker_settings(settings, profile)
        if not str(scoped.get('cookies') or '').strip():
            raise ValueError(f"Для {profile['name']} не настроены cookies")
        if settings.get('use_proxy_pool', True) and not str(settings.get('proxy_url') or '').strip() and _proxy_pool_count(scoped) <= 0:
            raise ValueError(f"Для {profile['name']} не загружен прокси-пул")
        workers.append(scoped)
    if not workers:
        raise ValueError('Включите хотя бы один аккаунт Avito')
    if len(workers) > 1 and str(settings.get('proxy_url') or '').strip():
        raise ValueError('Для нескольких аккаунтов отключите общий Proxy URL и используйте раздельные пулы')
    return workers


async def _handle_transient_proxy_error(settings: dict[str, Any], sources: list[tuple[str, str]], rows: list[dict[str, Any]], per_source_counts: dict[str, int], completed_group_keys: set[str], done_pages: int, exc: Exception) -> bool:
    streak = int(settings.get('_runtime_transient_proxy_error_streak') or 0) + 1
    settings['_runtime_transient_proxy_error_streak'] = streak
    settings['_runtime_transient_proxy_error_count'] = int(settings.get('_runtime_transient_proxy_error_count') or 0) + 1
    max_streak = max(10, min(100, _working_proxy_pool_count(settings) or _proxy_pool_count(settings) or 10))
    _save_parser_checkpoint(settings, sources, rows, per_source_counts, completed_group_keys, done_pages)
    _write_runtime_outputs(_prepare_output_rows(rows), settings)
    if streak > max_streak:
        raise RuntimeError(f'Avito proxy errors: превышен лимит временных proxy-сбоев подряд ({max_streak})')
    wait_sec = min(30.0, max(2.0, float(streak)))
    _set_runtime_status(
        settings,
        message=f'Avito parser: временный сбой прокси {streak}/{max_streak}, пробую следующий прокси',
        error=None,
        rows=len(rows),
        checkpoint=_checkpoint_status(settings),
        proxy_runtime=_runtime_proxy_snapshot(settings),
        proxy_errors={
            'streak': streak,
            'count': int(settings.get('_runtime_transient_proxy_error_count') or 0),
            'max_streak': max_streak,
            'last_error': str(exc)[:160],
        },
    )
    await asyncio.sleep(wait_sec)
    return True


async def _handle_avito_limit_pause(settings: dict[str, Any], sources: list[tuple[str, str]], rows: list[dict[str, Any]], per_source_counts: dict[str, int], completed_group_keys: set[str], done_pages: int, exc: Exception) -> bool:
    streak = int(settings.get('_runtime_limit_error_streak') or 0) + 1
    settings['_runtime_limit_error_streak'] = streak
    settings['_runtime_limit_error_count'] = int(settings.get('_runtime_limit_error_count') or 0) + 1
    threshold = int(settings.get('limit_pause_after_errors') or 1)
    pause_sec = float(settings.get('limit_pause_sec') or 0)
    max_cycles = int(settings.get('limit_pause_max_cycles') or 0)
    _save_parser_checkpoint(settings, sources, rows, per_source_counts, completed_group_keys, done_pages)
    _write_runtime_outputs(_prepare_output_rows(rows), settings)
    if streak < threshold:
        wait_sec = min(60.0, max(5.0, 10.0 * streak))
        _set_runtime_status(settings, message=f'лимит доступа {streak}/{threshold}, короткая пауза {int(wait_sec)} сек', error=None, rows=len(rows), checkpoint=_checkpoint_status(settings), proxy_runtime=_runtime_proxy_snapshot(settings), limit_pause={'streak': streak, 'threshold': threshold, 'cycles': int(settings.get('_runtime_limit_pause_cycles') or 0), 'last_error': str(exc)[:160]})
        await asyncio.sleep(wait_sec)
        return True
    cycles = int(settings.get('_runtime_limit_pause_cycles') or 0) + 1
    settings['_runtime_limit_pause_cycles'] = cycles
    settings['_runtime_limit_error_streak'] = 0
    if max_cycles > 0 and cycles > max_cycles:
        raise RuntimeError(f'Avito access limited: превышено число аварийных пауз ({max_cycles})')
    if pause_sec <= 0:
        return True
    _set_runtime_status(settings, message=f'аварийная пауза после лимитов ({int(pause_sec)} сек), цикл {cycles}/{max_cycles or "∞"}', error=None, rows=len(rows), checkpoint=_checkpoint_status(settings), proxy_runtime=_runtime_proxy_snapshot(settings), limit_pause={'active': True, 'pause_sec': pause_sec, 'cycles': cycles, 'max_cycles': max_cycles, 'last_error': str(exc)[:160]})
    await asyncio.sleep(pause_sec)
    _set_runtime_status(settings, message='аварийная пауза завершена, продолжаю с checkpoint', error=None, checkpoint=_checkpoint_status(settings), limit_pause={'active': False, 'cycles': cycles, 'max_cycles': max_cycles})
    return True


async def _sleep_between_free_avito_requests(settings: dict[str, Any], request_count: int) -> None:
    pause_sec, _is_long = periodic_pause_seconds(
        request_count,
        long_every=int(settings.get('long_pause_after_requests') or 0),
        long_pause=float(settings.get('long_pause_after_sec') or 0),
        short_every=int(settings.get('pause_after_requests') or 0),
        short_pause=float(settings.get('pause_after_sec') or 0),
    )
    if pause_sec > 0:
        await asyncio.sleep(pause_sec)
    await asyncio.sleep(random.uniform(settings['min_delay_sec'], settings['max_delay_sec']))


async def _free_avito_wait_after_fetch_error(settings: dict[str, Any], exc: Exception) -> bool:
    if _is_avito_limit_error(exc):
        streak = int(settings.get('_runtime_limit_error_streak') or 0) + 1
        settings['_runtime_limit_error_streak'] = streak
        settings['_runtime_limit_error_count'] = int(settings.get('_runtime_limit_error_count') or 0) + 1
        threshold = int(settings.get('limit_pause_after_errors') or 1)
        pause_sec = float(settings.get('limit_pause_sec') or 0)
        max_cycles = int(settings.get('limit_pause_max_cycles') or 0)
        if streak < threshold:
            await asyncio.sleep(min(60.0, max(5.0, 10.0 * streak)))
            return True
        cycles = int(settings.get('_runtime_limit_pause_cycles') or 0) + 1
        settings['_runtime_limit_pause_cycles'] = cycles
        settings['_runtime_limit_error_streak'] = 0
        if max_cycles > 0 and cycles > max_cycles:
            raise RuntimeError(f'Avito access limited: превышено число аварийных пауз ({max_cycles})')
        if pause_sec > 0:
            await asyncio.sleep(pause_sec)
        return True

    if _is_transient_proxy_error(exc):
        streak = int(settings.get('_runtime_transient_proxy_error_streak') or 0) + 1
        settings['_runtime_transient_proxy_error_streak'] = streak
        settings['_runtime_transient_proxy_error_count'] = int(settings.get('_runtime_transient_proxy_error_count') or 0) + 1
        max_streak = max(10, min(100, _working_proxy_pool_count(settings) or _proxy_pool_count(settings) or 10))
        if streak > max_streak:
            raise RuntimeError(f'Avito proxy errors: превышен лимит временных proxy-сбоев подряд ({max_streak})')
        await asyncio.sleep(min(30.0, max(2.0, float(streak))))
        return True

    return False


async def _run_worker(settings: dict[str, Any], sources: list[tuple[str, str]]) -> list[dict[str, Any]]:
    """Fetch every source assigned to this worker (one account + proxy pool).

    Articles are processed as independent groups (an article plus its
    alternate-spelling variant) so up to ``settings['concurrency']`` groups
    can be in flight at once, each on its own reusable HTTP session — see
    ``process_group`` below. Concurrency defaults to 1, which reproduces the
    exact sequential behaviour this function used to have; raising it is what
    lets a single worker sustain many more requests per hour without touching
    the per-request pacing (``min_delay_sec``/``max_delay_sec``), which is
    what actually keeps a lane safe from Avito's rate limiting.

    Resume/checkpoint granularity changed from "next source index + next
    page" to "set of fully completed article groups": under concurrency,
    groups no longer finish in list order, so a single cursor can't describe
    progress any more. A group that was only partially fetched when the run
    stopped is simply retried from scratch on resume (acceptable in practice
    since the default ``pages=1`` means most groups are a single request).
    """
    rows: list[dict[str, Any]] = []
    total_pages = len(sources) * settings['pages']
    settings['_runtime_bad_proxies'] = set()
    settings['_runtime_proxy_failures'] = {}
    settings['_runtime_proxy_state'] = {}
    settings['_runtime_limit_error_streak'] = 0
    settings['_runtime_limit_error_count'] = 0
    settings['_runtime_limit_pause_cycles'] = 0
    settings['_runtime_transient_proxy_error_streak'] = 0
    settings['_runtime_transient_proxy_error_count'] = 0
    settings['_runtime_price_outliers_removed'] = 0
    settings['_runtime_condition_filtered'] = 0
    settings['_runtime_alternate_queries'] = 0
    settings['_runtime_alternate_skipped'] = 0
    settings['_runtime_real_request_count'] = 0
    _set_runtime_status(settings, running=True, message='запущен', error=None, started_at=None, finished_at=None, rows=0, article_count=int(settings.get('_assigned_article_count') or 0), done_pages=0, total_pages=total_pages, progress=0, proxy_failures={}, checkpoint=_checkpoint_status(settings), limit_pause={}, price_filter={'enabled': bool(settings.get('price_median_filter_enabled', True)), 'removed': 0}, condition_filter={'only_new': bool(settings.get('only_new_condition', True)), 'url_filter': bool(settings.get('only_new_condition', True)), 'filtered': 0}, alternate_search=_alternate_search_status(settings))

    groups = _group_sources(sources)
    progress = {'done_pages': 0}
    per_source_counts: dict[str, int] = {}
    completed_group_keys: set[str] = set()

    checkpoint = _load_resume_checkpoint(settings, sources)
    if checkpoint:
        rows = list(checkpoint.get('rows') or [])
        per_source_counts = {str(k): int(v or 0) for k, v in (checkpoint.get('per_source_counts') or {}).items()}
        completed_group_keys = set(str(k) for k in (checkpoint.get('completed_group_keys') or []))
        progress['done_pages'] = int(checkpoint.get('done_pages') or 0)
        _set_runtime_status(settings, message=f"продолжает с checkpoint: {len(completed_group_keys)}/{len(groups)} артикулов", rows=len(rows), done_pages=progress['done_pages'], total_pages=total_pages, progress=int(progress['done_pages'] * 100 / max(1, total_pages)), checkpoint=_checkpoint_status(settings))
    else:
        _save_parser_checkpoint(settings, sources, rows, per_source_counts, completed_group_keys, progress['done_pages'])

    pending_groups = [group for group in groups if group['key'] not in completed_group_keys]
    concurrency = max(1, int(settings.get('concurrency') or 1))
    session_pool: asyncio.Queue = asyncio.Queue()
    for _ in range(min(concurrency, max(1, len(pending_groups)))):
        session_pool.put_nowait(_make_http_session())
    stop_flag = {'max_ads_reached': False}
    proxy_audit: dict[str, Any] = {}

    # Persisting the partial CSV + checkpoint rewrites the whole accumulated
    # ``rows`` list from scratch (O(n) per call). The original code did this
    # after every single request, which is fine sequentially but turns into
    # an O(n^2) tail cost once concurrency lets many requests land per
    # second — at a few thousand rows it visibly dominates wall time. Persist
    # every ``flush_every`` real requests instead; the run is still always
    # flushed unconditionally on completion, on error and on cancellation
    # (see the try/except block below), so nothing is silently lost, only
    # the crash-resume window grows slightly.
    flush_every = max(5, concurrency)
    flush_state = {'requests_since_flush': 0}

    def persist_progress() -> None:
        flush_state['requests_since_flush'] += 1
        if flush_state['requests_since_flush'] < flush_every:
            return
        flush_state['requests_since_flush'] = 0
        _write_runtime_outputs(_prepare_output_rows(rows), settings)
        _save_parser_checkpoint(settings, sources, rows, per_source_counts, completed_group_keys, progress['done_pages'])

    async def process_group(group: dict[str, Any]) -> None:
        if stop_flag['max_ads_reached'] or state.stop_requested:
            return
        session = await session_pool.get()
        try:
            group_items = group['items']
            start_index = group['start_index']
            for offset, (source_article, source_url) in enumerate(group_items):
                if stop_flag['max_ads_reached']:
                    return
                source_index = start_index + offset
                if state.stop_requested:
                    raise asyncio.CancelledError()
                is_alternate = _is_alternate_source(sources, source_index)
                if _should_skip_alternate_source(sources, source_index, 1, per_source_counts):
                    progress['done_pages'] += settings['pages']
                    settings['_runtime_alternate_skipped'] += 1
                    _set_runtime_status(settings, message=f'альтернативный запрос не нужен: {source_article}', rows=len(rows), done_pages=progress['done_pages'], total_pages=total_pages, progress=int(progress['done_pages'] * 100 / max(1, total_pages)), checkpoint=_checkpoint_status(settings), alternate_search=_alternate_search_status(settings))
                    continue
                if is_alternate:
                    settings['_runtime_alternate_queries'] += 1
                for page in range(1, settings['pages'] + 1):
                    if state.stop_requested:
                        raise asyncio.CancelledError()
                    if stop_flag['max_ads_reached']:
                        return
                    source_key = source_article or source_url
                    per_article_limit = int(settings.get('max_ads_per_article') or 0)
                    if per_article_limit and per_source_counts.get(source_key, 0) >= per_article_limit:
                        progress['done_pages'] += settings['pages'] - page + 1
                        _set_runtime_status(settings, message=f'лимит конкурентов достигнут: {source_article or source_url}', rows=len(rows), done_pages=progress['done_pages'], total_pages=total_pages, progress=int(progress['done_pages'] * 100 / max(1, total_pages)), checkpoint=_checkpoint_status(settings))
                        break
                    page_url = _url_for_page(source_url, page)
                    label = f'{source_article}: страница {page}' if source_article else f'страница {page}'
                    _set_runtime_status(settings, message=f'опрос: {label}', current_url=page_url, current_article=source_article, current_page=page, done_pages=progress['done_pages'], total_pages=total_pages)
                    while True:
                        if state.stop_requested:
                            raise asyncio.CancelledError()
                        try:
                            html = await _fetch(page_url, settings, session)
                            settings['_runtime_limit_error_streak'] = 0
                            settings['_runtime_transient_proxy_error_streak'] = 0
                            break
                        except Exception as exc:
                            if _is_avito_limit_error(exc):
                                await _handle_avito_limit_pause(settings, sources, rows, per_source_counts, completed_group_keys, progress['done_pages'], exc)
                                continue
                            if _is_transient_proxy_error(exc):
                                await _handle_transient_proxy_error(settings, sources, rows, per_source_counts, completed_group_keys, progress['done_pages'], exc)
                                continue
                            raise
                    extracted_rows = _extract_from_html(html, source_url, page)
                    for row in extracted_rows:
                        row['source_article'] = source_article
                    page_rows = _filter_rows(extracted_rows, settings)
                    page_rows = await _filter_only_new_condition(page_rows, settings)
                    limited_rows: list[dict[str, Any]] = []
                    for row in page_rows:
                        if per_article_limit and per_source_counts.get(source_key, 0) >= per_article_limit:
                            continue
                        limited_rows.append(row)
                        per_source_counts[source_key] = per_source_counts.get(source_key, 0) + 1
                    rows.extend(limited_rows)
                    max_ads = int(settings.get('max_ads') or 0)
                    if max_ads and len(rows) > max_ads:
                        del rows[max_ads:]
                    progress['done_pages'] += 1
                    settings['_runtime_real_request_count'] = int(settings.get('_runtime_real_request_count') or 0) + 1
                    persist_progress()
                    _set_runtime_status(settings, rows=len(rows), done_pages=progress['done_pages'], total_pages=total_pages, progress=int(progress['done_pages'] * 100 / max(1, total_pages)), proxy_runtime=_runtime_proxy_snapshot(settings), checkpoint=_checkpoint_status(settings), price_filter={'enabled': bool(settings.get('price_median_filter_enabled', True)), 'removed': int(settings.get('_runtime_price_outliers_removed') or 0)}, condition_filter={'only_new': bool(settings.get('only_new_condition', True)), 'url_filter': bool(settings.get('only_new_condition', True)), 'filtered': int(settings.get('_runtime_condition_filtered') or 0)}, alternate_search=_alternate_search_status(settings))
                    if max_ads and len(rows) >= max_ads:
                        stop_flag['max_ads_reached'] = True
                        return
                    await _sleep_between_avito_requests(settings, int(settings.get('_runtime_real_request_count') or 0))
            completed_group_keys.add(group['key'])
        finally:
            await session_pool.put(session)

    try:
        if settings.get('use_proxy_pool', True) and not str(settings.get('proxy_url') or '').strip():
            _set_runtime_status(settings, message='проверяет свой пул прокси', proxy_audit={'status': 'running', 'source_count': _proxy_pool_count(settings)})
            proxy_audit = await _refresh_working_proxy_pool(settings)
            _set_runtime_status(settings, proxy_audit=proxy_audit, working_proxy_pool_count=proxy_audit.get('working_count', _working_proxy_pool_count(settings)))
            if proxy_audit.get('enabled') and int(proxy_audit.get('working_count') or 0) <= 0:
                raise RuntimeError('Net rabochih proxy Avito v obshchem spiske')

        results = await asyncio.gather(*(process_group(group) for group in pending_groups), return_exceptions=True)
        for result in results:
            if isinstance(result, asyncio.CancelledError):
                raise result
        for result in results:
            if isinstance(result, BaseException):
                raise result

        final_rows = _prepare_output_rows(rows)
        _write_runtime_outputs(final_rows, settings)
        _save_parser_checkpoint(settings, sources, rows, per_source_counts, completed_group_keys, progress['done_pages'], completed=True)
        _set_runtime_status(settings, running=False, message='завершен', error=None, finished_at=None, rows=len(final_rows), done_pages=progress['done_pages'], total_pages=total_pages, progress=100, proxy_failures=settings.get('_runtime_proxy_failures', {}), proxy_audit=proxy_audit, proxy_runtime=_runtime_proxy_snapshot(settings), checkpoint=_checkpoint_status(settings), limit_pause={'cycles': int(settings.get('_runtime_limit_pause_cycles') or 0), 'errors': int(settings.get('_runtime_limit_error_count') or 0)}, proxy_errors={'count': int(settings.get('_runtime_transient_proxy_error_count') or 0)}, price_filter={'enabled': bool(settings.get('price_median_filter_enabled', True)), 'removed': int(settings.get('_runtime_price_outliers_removed') or 0)}, condition_filter={'only_new': bool(settings.get('only_new_condition', True)), 'url_filter': bool(settings.get('only_new_condition', True)), 'filtered': int(settings.get('_runtime_condition_filtered') or 0)}, alternate_search=_alternate_search_status(settings))
        return final_rows
    except asyncio.CancelledError:
        _save_parser_checkpoint(settings, sources, rows, per_source_counts, completed_group_keys, progress['done_pages'])
        _write_runtime_outputs(_prepare_output_rows(rows), settings)
        _set_runtime_status(settings, running=False, message='остановлен', error='Остановка запрошена оператором', finished_at=None, rows=len(rows), done_pages=progress['done_pages'], total_pages=total_pages, checkpoint=_checkpoint_status(settings), alternate_search=_alternate_search_status(settings))
        raise
    except Exception as exc:
        _save_parser_checkpoint(settings, sources, rows, per_source_counts, completed_group_keys, progress['done_pages'])
        _write_runtime_outputs(_prepare_output_rows(rows), settings)
        _set_runtime_status(settings, running=False, message='завершился с ошибкой', error=str(exc), finished_at=None, rows=len(rows), done_pages=progress['done_pages'], total_pages=total_pages, proxy_failures=settings.get('_runtime_proxy_failures', {}), proxy_audit=proxy_audit, proxy_runtime=_runtime_proxy_snapshot(settings), checkpoint=_checkpoint_status(settings), limit_pause={'cycles': int(settings.get('_runtime_limit_pause_cycles') or 0), 'errors': int(settings.get('_runtime_limit_error_count') or 0)}, proxy_errors={'count': int(settings.get('_runtime_transient_proxy_error_count') or 0)}, alternate_search=_alternate_search_status(settings))
        raise


async def _runner(settings: dict[str, Any]) -> None:
    worker_settings = _active_worker_settings(settings)
    sources = _build_source_urls(settings)
    partitions = _partition_sources(sources, len(worker_settings))
    initial_workers = []
    for scoped, assigned in zip(worker_settings, partitions):
        scoped['_assigned_article_count'] = len({article for article, _url in assigned if article})
        initial_workers.append({
            'id': scoped['_worker_id'],
            'name': scoped['_worker_name'],
            'running': True,
            'message': 'ожидает запуска',
            'rows': 0,
            'article_count': scoped['_assigned_article_count'],
            'done_pages': 0,
            'total_pages': len(assigned) * int(settings.get('pages') or 1),
            'progress': 0,
            'proxy_pool_count': _proxy_pool_count(scoped),
            'working_proxy_pool_count': _working_proxy_pool_count(scoped),
            'checkpoint': _checkpoint_status(scoped),
        })
    _set_status(running=True, message=f'Avito parser: запущено воркеров {len(worker_settings)}', error=None, started_at=None, finished_at=None, rows=0, progress=0, workers=initial_workers)

    async def run_staggered(index: int, scoped: dict[str, Any], assigned: list[tuple[str, str]]) -> list[dict[str, Any]]:
        delay_sec = float(settings.get('worker_start_stagger_sec') or 0) * index
        if delay_sec > 0:
            _set_runtime_status(scoped, running=True, message=f'старт через {int(delay_sec)} сек')
            await asyncio.sleep(delay_sec)
        return await _run_worker(scoped, assigned)

    try:
        results = await asyncio.gather(
            *(run_staggered(index, scoped, assigned) for index, (scoped, assigned) in enumerate(zip(worker_settings, partitions))),
            return_exceptions=True,
        )
        merged_rows: list[dict[str, Any]] = []
        errors: list[str] = []
        for scoped, result in zip(worker_settings, results):
            if isinstance(result, BaseException):
                errors.append(f"{scoped['_worker_name']}: {result}")
                merged_rows.extend(_checkpoint_rows(scoped))
            else:
                merged_rows.extend(result)
        final_rows = _prepare_output_rows(merged_rows)
        max_ads = int(settings.get('max_ads') or 0)
        if max_ads:
            final_rows = final_rows[:max_ads]
        _write_outputs(final_rows, settings)
        if errors:
            _set_status(running=False, message='Avito parser завершен частично', error='; '.join(errors)[:1000], finished_at=None, rows=len(final_rows))
        else:
            _set_status(running=False, message='Avito parser завершен', error=None, finished_at=None, rows=len(final_rows), progress=100)
    except asyncio.CancelledError:
        merged_rows = []
        for scoped in worker_settings:
            merged_rows.extend(_checkpoint_rows(scoped))
        final_rows = _prepare_output_rows(merged_rows)
        _write_outputs(final_rows, settings)
        _set_status(running=False, message='Avito parser остановлен', error='Остановка запрошена оператором', finished_at=None, rows=len(final_rows))
    finally:
        state.stop_requested = False


def start_avito_market_parser(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    if state.task is not None and not state.task.done():
        raise RuntimeError('Avito parser уже запущен')
    settings = save_avito_market_settings(payload or {})
    if not _build_source_urls(settings):
        raise ValueError('Добавьте артикулы или ссылки Avito для парсинга')
    _active_worker_settings(settings)
    state.stop_requested = False
    state.task = asyncio.create_task(_runner(settings))
    return get_avito_market_status()


def stop_avito_market_parser() -> dict[str, Any]:
    if state.task is None or state.task.done():
        return get_avito_market_status()
    state.stop_requested = True
    state.task.cancel()
    return get_avito_market_status()


async def run_avito_market_parser(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run the search parser to completion without an application task manager."""
    settings = save_avito_market_settings(payload or {})
    if not _build_source_urls(settings):
        raise ValueError('Добавьте артикулы или ссылки Avito для парсинга')
    _active_worker_settings(settings)
    state.stop_requested = False
    await _runner(settings)
    return get_avito_market_status()


async def run_avito_market_parser_for_articles(
    articles: list[str],
    *,
    output_csv_path: Path,
    progress_callback=None,
) -> dict[str, Any]:
    settings = load_avito_market_settings()
    input_articles = list(dict.fromkeys([str(article or '').strip() for article in articles if str(article or '').strip()]))
    settings['articles'] = input_articles
    settings['auto_load_articles'] = False
    settings['urls'] = []
    settings['resume_from_checkpoint'] = False
    settings = _normalize_read_settings(settings)
    settings['max_articles_per_run'] = int(settings.get('free_max_articles_per_run') or 0)
    selected_articles = _effective_articles(settings)
    sources = _build_source_urls(settings)
    if not sources:
        raise ValueError('Добавьте артикулы для свободного Avito parser')

    worker_settings = _active_worker_settings(settings)
    partitions = _partition_sources(sources, len(worker_settings))
    worker_progress: dict[str, dict[str, Any]] = {}
    total_pages = len(sources) * settings['pages']

    def public_workers() -> list[dict[str, Any]]:
        return [worker_progress[key] for key in sorted(worker_progress)]

    def article_progress() -> dict[str, Any]:
        workers = public_workers()
        done_pages = sum(int(worker.get('done_pages') or 0) for worker in workers)
        done_articles = sum(int(worker.get('done_article_groups') or 0) for worker in workers)
        return {
            'input_articles': len(input_articles),
            'selected_articles': len(selected_articles),
            'queried_articles': min(len(selected_articles), done_articles),
            'limit': int(settings.get('free_max_articles_per_run') or 0),
            'source_count': len(sources),
            'done_pages': min(total_pages, done_pages),
            'total_pages': total_pages,
        }

    def emit_progress() -> None:
        if progress_callback:
            progress_callback(article_progress=article_progress(), worker_progress=public_workers())

    def runtime_status_callback(scoped: dict[str, Any], updates: dict[str, Any]) -> None:
        worker_id = str(scoped.get('_worker_id') or '').strip()
        if not worker_id:
            return
        worker = dict(worker_progress.get(worker_id) or {
            'id': worker_id,
            'name': scoped.get('_worker_name') or worker_id,
        })
        worker.update(updates)
        checkpoint = _checkpoint_status(scoped)
        worker['checkpoint'] = checkpoint
        worker['article_count'] = int(scoped.get('_assigned_article_count') or worker.get('article_count') or checkpoint.get('total_article_groups') or 0)
        if checkpoint.get('done_article_groups') is not None:
            worker['done_article_groups'] = int(checkpoint.get('done_article_groups') or 0)
        if worker.get('article_count'):
            worker['progress'] = int(int(worker.get('done_article_groups') or 0) * 100 / int(worker['article_count']))
        worker_progress[worker_id] = worker
        emit_progress()

    prepared_workers: list[dict[str, Any]] = []
    for scoped, assigned in zip(worker_settings, partitions):
        worker_id = scoped['_worker_id']
        scoped['_assigned_article_count'] = len({article for article, _url in assigned if article})
        scoped['_checkpoint_path'] = constants.DATA_DIR / f'free_checkpoint_{worker_id}.json'
        scoped['_partial_csv_path'] = constants.DATA_DIR / f'free_partial_{worker_id}.csv'
        scoped['_runtime_status_callback'] = runtime_status_callback
        prepared_workers.append(scoped)
        worker_progress[worker_id] = {
            'id': worker_id,
            'name': scoped['_worker_name'],
            'running': True,
            'message': 'ожидает запуска',
            'rows': 0,
            'article_count': scoped['_assigned_article_count'],
            'done_article_groups': 0,
            'done_pages': 0,
            'total_pages': len(assigned) * int(settings.get('pages') or 1),
            'progress': 0,
            'proxy_pool_count': _proxy_pool_count(scoped),
            'working_proxy_pool_count': _working_proxy_pool_count(scoped),
            'checkpoint': _checkpoint_status(scoped),
        }
    emit_progress()

    async def run_staggered(index: int, scoped: dict[str, Any], assigned: list[tuple[str, str]]) -> list[dict[str, Any]]:
        delay_sec = float(settings.get('worker_start_stagger_sec') or 0) * index
        if delay_sec > 0:
            runtime_status_callback(scoped, {'running': True, 'message': f'старт через {int(delay_sec)} сек'})
            await asyncio.sleep(delay_sec)
        return await _run_worker(scoped, assigned)

    results = await asyncio.gather(
        *(run_staggered(index, scoped, assigned) for index, (scoped, assigned) in enumerate(zip(prepared_workers, partitions))),
        return_exceptions=True,
    )

    rows: list[dict[str, Any]] = []
    errors: list[str] = []
    for scoped, result in zip(prepared_workers, results):
        if isinstance(result, BaseException):
            partial_rows = _checkpoint_rows(scoped)
            errors.append(f"{scoped['_worker_name']}: {result}")
            rows.extend(partial_rows)
            runtime_status_callback(scoped, {'running': False, 'message': 'завершился с ошибкой', 'error': str(result), 'rows': len(partial_rows)})
        else:
            rows.extend(result)
            runtime_status_callback(scoped, {'running': False, 'message': 'завершен', 'error': None, 'rows': len(result)})

    final_rows = _prepare_output_rows(rows)
    max_ads = int(settings.get('max_ads') or 0)
    if max_ads:
        final_rows = final_rows[:max_ads]
    write_avito_market_outputs_to_paths(final_rows, csv_path=output_csv_path)
    emit_progress()

    if errors and not final_rows:
        raise RuntimeError('; '.join(errors)[:1000])

    workers = public_workers()
    return {
        'rows': len(final_rows),
        'sources': len(sources),
        'done_pages': sum(int(worker.get('done_pages') or 0) for worker in workers),
        'total_pages': total_pages,
        'article_progress': article_progress(),
        'workers': workers,
        'worker_profiles': _worker_profile_statuses(settings),
        'errors': errors,
        'proxy_audit': {
            'working_count': sum(int((worker.get('proxy_audit') or {}).get('working_count') or 0) for worker in workers),
            'blocked_count': sum(int((worker.get('proxy_audit') or {}).get('blocked_count') or 0) for worker in workers),
            'error_count': sum(int((worker.get('proxy_audit') or {}).get('error_count') or 0) for worker in workers),
        },
        'proxy_errors': {
            'count': sum(int((worker.get('proxy_errors') or {}).get('count') or 0) for worker in workers),
        },
        'price_filter': {
            'enabled': bool(settings.get('price_median_filter_enabled', True)),
            'removed': sum(int((worker.get('price_filter') or {}).get('removed') or 0) for worker in workers),
        },
        'condition_filter': {
            'only_new': bool(settings.get('only_new_condition', True)),
            'filtered': sum(int((worker.get('condition_filter') or {}).get('filtered') or 0) for worker in workers),
        },
    }
