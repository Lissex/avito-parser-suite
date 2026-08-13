"""Top-level run orchestration for the seller parser: fetch a seller's
profile, page through their listing, optionally enrich each ad with its
detail page, and the public entry points (``start_avito_seller_parser`` /
``stop_avito_seller_parser`` / ``run_avito_seller_parser``) the CLI calls.

This is the top of this package's dependency graph — it is the only module
that needs nearly everything else here plus the ``search`` package's HTTP
fetch layer — so nothing else may import from it.
"""
from __future__ import annotations

import asyncio
import random
from pathlib import Path
from typing import Any

from ..search import _fetch as avito_fetch
from ..search import _runtime_proxy_snapshot, load_avito_market_settings
from .._pacing import periodic_pause_seconds
from . import constants, state
from .checkpoint import _checkpoint_signature, _save_checkpoint
from .extraction import (
    _extract_detail,
    _find_all_items_url,
    _seller_profile,
    _validated_listing_rows,
    _with_page,
)
from ._io import _now, _read_json
from .outputs import _write_outputs
from .settings import save_avito_seller_settings
from .status import _set_status, get_avito_seller_status


def _runtime_settings(settings: dict[str, Any]) -> dict[str, Any]:
    runtime = load_avito_market_settings()
    for key in (
        "min_delay_sec",
        "max_delay_sec",
        "pause_after_requests",
        "pause_after_sec",
        "long_pause_after_requests",
        "long_pause_after_sec",
        "timeout_sec",
        "retries",
        "use_proxy_pool",
    ):
        runtime[key] = settings[key]
    runtime["_runtime_bad_proxies"] = set()
    runtime["_runtime_proxy_failures"] = {}
    runtime["_runtime_proxy_state"] = {}
    runtime["_runtime_limit_error_streak"] = 0
    runtime["_runtime_limit_error_count"] = 0
    runtime["_runtime_limit_pause_cycles"] = 0
    runtime["_runtime_transient_proxy_error_streak"] = 0
    runtime["_runtime_transient_proxy_error_count"] = 0
    return runtime


async def _wait_between_requests(settings: dict[str, Any], request_count: int) -> None:
    pause_sec, _is_long = periodic_pause_seconds(
        request_count,
        long_every=int(settings.get("long_pause_after_requests") or 0),
        long_pause=float(settings.get("long_pause_after_sec") or 0),
        short_every=int(settings.get("pause_after_requests") or 0),
        short_pause=float(settings.get("pause_after_sec") or 0),
    )
    if pause_sec > 0:
        _set_status(message=f"Парсер продавца Avito: пауза {int(pause_sec)} сек после {request_count} запросов")
        await asyncio.sleep(pause_sec)
    await asyncio.sleep(random.uniform(float(settings["min_delay_sec"]), float(settings["max_delay_sec"])))


async def _runner(settings: dict[str, Any]) -> None:
    runtime = _runtime_settings(settings)
    sellers: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []
    request_count = 0
    detail_start = 0
    current_phase = "listing"
    checkpoint = _read_json(constants.CHECKPOINT_PATH, {}) if settings.get("resume_from_checkpoint") else {}
    if checkpoint.get("signature") == _checkpoint_signature(settings) and not checkpoint.get("completed"):
        sellers = list(checkpoint.get("sellers") or [])
        rows = list(checkpoint.get("rows") or [])
        if checkpoint.get("phase") == "details":
            detail_start = int(checkpoint.get("detail_index") or 0)
            current_phase = "details"
    _set_status(
        running=True,
        message="Парсер продавца Avito запущен",
        error=None,
        started_at=_now(),
        finished_at=None,
        found_ads=len(rows),
        detailed_ads=detail_start,
        current_page=0,
        current_item="",
        sellers=[],
    )
    try:
        if not rows or checkpoint.get("phase") != "details":
            sellers = []
            rows = []
            seen_ids: set[str] = set()
            rejected_rows = 0
            for seller_index, source_url in enumerate(settings["seller_urls"], start=1):
                if state.stop_requested:
                    raise asyncio.CancelledError()
                _set_status(message=f"Открываю профиль продавца {seller_index} из {len(settings['seller_urls'])}", current_seller_url=source_url)
                profile_html = await avito_fetch(source_url, runtime)
                request_count += 1
                profile = _seller_profile(profile_html, source_url)
                items_url = _find_all_items_url(profile_html, source_url)
                profile["items_url"] = items_url
                sellers.append(profile)
                expected = sum(int(item.get("seller_items_count") or 0) for item in sellers)
                seller_expected = int(profile.get("seller_items_count") or 0)
                seller_found = 0
                empty_pages = 0
                for page in range(1, int(settings["max_pages"]) + 1):
                    if state.stop_requested:
                        raise asyncio.CancelledError()
                    page_url = _with_page(items_url, page)
                    if page == 1 and page_url == source_url:
                        html = profile_html
                    else:
                        await _wait_between_requests(settings, request_count)
                        html = await avito_fetch(page_url, runtime)
                        request_count += 1
                    extracted, rejected = _validated_listing_rows(html, items_url, page)
                    rejected_rows += rejected
                    new_count = 0
                    for row in extracted:
                        avito_id = str(row.get("avito_id") or "").strip()
                        if not avito_id or avito_id in seen_ids:
                            continue
                        if seller_expected and seller_found >= seller_expected:
                            break
                        seen_ids.add(avito_id)
                        rows.append({
                            **profile,
                            "avito_id": avito_id,
                            "article": "",
                            "title": row.get("title") or "",
                            "price": row.get("price") if row.get("price") is not None else "",
                            "quantity": "",
                            "views": "",
                            "brand": "",
                            "condition": "",
                            "location": "",
                            "published_at": "",
                            "description": "",
                            "image_url": "",
                            "url": row.get("url") or "",
                            "list_page": page,
                            "parsed_at": _now(),
                            "detail_error": "",
                        })
                        new_count += 1
                        seller_found += 1
                        if len(rows) >= int(settings["max_ads"]):
                            break
                    _write_outputs(rows, sellers)
                    _save_checkpoint(settings, sellers, rows, "listing")
                    _set_status(
                        message=f"Собираю объявления: найдено {len(rows)}, страница {page}",
                        found_ads=len(rows),
                        expected_ads=expected,
                        current_page=page,
                        sellers=sellers,
                        rejected_rows=rejected_rows,
                        proxy_runtime=_runtime_proxy_snapshot(runtime),
                    )
                    if len(rows) >= int(settings["max_ads"]):
                        break
                    if seller_expected and seller_found >= seller_expected:
                        break
                    if not extracted or new_count == 0:
                        empty_pages += 1
                    else:
                        empty_pages = 0
                    if empty_pages >= 1:
                        break
                if len(rows) >= int(settings["max_ads"]):
                    break
            _save_checkpoint(settings, sellers, rows, "details", 0)
            detail_start = 0
            current_phase = "details"

        if settings.get("parse_details"):
            for index in range(detail_start, len(rows)):
                if state.stop_requested:
                    raise asyncio.CancelledError()
                row = rows[index]
                _set_status(
                    message=f"Читаю карточки объявлений: {index + 1} из {len(rows)}",
                    found_ads=len(rows),
                    detailed_ads=index,
                    current_item=row.get("avito_id") or "",
                    current_item_url=row.get("url") or "",
                )
                try:
                    if request_count:
                        await _wait_between_requests(settings, request_count)
                    detail_html = await avito_fetch(str(row.get("url") or ""), runtime)
                    request_count += 1
                    rows[index] = _extract_detail(detail_html, row)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    rows[index]["detail_error"] = str(exc)[:240]
                if (index + 1) % 10 == 0 or index + 1 == len(rows):
                    _write_outputs(rows, sellers)
                    _save_checkpoint(settings, sellers, rows, "details", index + 1)
                _set_status(
                    found_ads=len(rows),
                    detailed_ads=index + 1,
                    sellers=sellers,
                    proxy_runtime=_runtime_proxy_snapshot(runtime),
                )

        _write_outputs(rows, sellers)
        _save_checkpoint(settings, sellers, rows, "completed", len(rows))
        current_phase = "completed"
        _set_status(
            running=False,
            message=f"Парсинг продавца завершен: {len(rows)} объявлений",
            error=None,
            finished_at=_now(),
            found_ads=len(rows),
            detailed_ads=len(rows) if settings.get("parse_details") else 0,
            sellers=sellers,
            proxy_runtime=_runtime_proxy_snapshot(runtime),
            progress_percent=100,
        )
    except asyncio.CancelledError:
        _write_outputs(rows, sellers)
        _save_checkpoint(settings, sellers, rows, current_phase, int(get_avito_seller_status().get("detailed_ads") or 0))
        _set_status(running=False, message="Парсинг продавца остановлен", error="Остановка запрошена оператором", finished_at=_now(), found_ads=len(rows), sellers=sellers)
    except Exception as exc:
        _write_outputs(rows, sellers)
        _save_checkpoint(settings, sellers, rows, current_phase, int(get_avito_seller_status().get("detailed_ads") or 0))
        _set_status(running=False, message="Парсер продавца завершился с ошибкой", error=str(exc), finished_at=_now(), found_ads=len(rows), sellers=sellers, proxy_runtime=_runtime_proxy_snapshot(runtime))
    finally:
        state.stop_requested = False


def start_avito_seller_parser(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    if state.task is not None and not state.task.done():
        return get_avito_seller_status()
    settings = save_avito_seller_settings(payload or {})
    if not settings.get("seller_urls"):
        raise ValueError("Добавьте ссылку на продавца Avito")
    state.stop_requested = False
    state.task = asyncio.create_task(_runner(settings))
    return get_avito_seller_status()


def stop_avito_seller_parser() -> dict[str, Any]:
    if state.task is None or state.task.done():
        return get_avito_seller_status()
    state.stop_requested = True
    state.task.cancel()
    return get_avito_seller_status()


async def run_avito_seller_parser(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run the seller parser to completion without an application task manager."""
    settings = save_avito_seller_settings(payload or {})
    if not settings.get("seller_urls"):
        raise ValueError("Добавьте ссылку на продавца Avito")
    state.stop_requested = False
    await _runner(settings)
    return get_avito_seller_status()


def avito_seller_download_path(fmt: str) -> Path:
    normalized = str(fmt or "csv").lower()
    if normalized == "xlsx":
        return constants.XLSX_PATH
    if normalized == "json":
        return constants.JSON_PATH
    return constants.CSV_PATH
