"""Public surface of the Avito search engine package.

This package used to be a single 2500+ line module (``search.py``). It is
now split by responsibility (see each submodule's docstring for its place in
the dependency graph: ``constants`` -> ``_io``/``state``/``_coerce`` ->
``raw_http``/``extraction`` -> ``filters``/``articles`` -> ``urls``/``proxy``
-> ``checkpoint``/``settings`` -> ``http_client``/``outputs`` -> ``worker``).

Everything below is re-exported here so external callers (``cli.py``,
``seller.py``, integrators) can keep doing ``from avito_parsers import
search`` / ``from .search import X`` exactly as before the split.

Important: re-exporting a NAME here makes ``avito_parsers.search.NAME``
resolve to *a copy of the reference at import time*. That's fine for
functions (a function object carries its own defining module's globals with
it forever, so it stays correctly patchable no matter how many aliases point
to it) and fine for read-only external use of constants (e.g. ``cli.py``
reading ``search.PROXY_LIST_PATH``). It is NOT fine for tests that want to
*monkeypatch* a constant or a same-module function call — those must patch
the submodule where the code under test actually resolves the name from
(e.g. ``patch.object(search.constants, 'PROXY_LIST_PATH', ...)``, not
``patch.object(search, 'PROXY_LIST_PATH', ...)``). The submodules themselves
(``constants``, ``state``, ``raw_http``, ``proxy``, etc.) are importable as
attributes of this package too, since importing from them below registers
them as submodule attributes automatically.
"""
from __future__ import annotations

from . import (
    _coerce,
    _io,
    articles,
    checkpoint,
    constants,
    extraction,
    filters,
    http_client,
    outputs,
    proxy,
    raw_http,
    settings,
    state,
    urls,
    worker,
)

# --- constants / paths -----------------------------------------------------
from .constants import (
    ACCOUNT_SECRETS_PATH,
    ALTERNATE_ARTICLE_MIN_RESULTS,
    AVITO_NEW_CONDITION_FILTER,
    CHECKPOINT_PATH,
    CSV_PATH,
    DATA_DIR,
    DEFAULT_SETTINGS,
    DEFAULT_USER_AGENT,
    DEFAULT_WORKER_PROFILES,
    JSON_PATH,
    MAX_WORKER_PROFILES,
    MOSCOW_MO_LOCATION_SLUGS,
    MSK_TZ,
    OUTPUT_COLUMNS,
    PROXY_AUDIT_CONCURRENCY,
    PROXY_AUDIT_STATE_PATH,
    PROXY_AUDIT_URL,
    PROXY_LIST_PATH,
    PROXY_QUARANTINE_PATH,
    PROXY_QUARANTINE_TTL_SEC,
    SETTINGS_PATH,
    STATUS_PATH,
    WORKER_ID_PATTERN,
    WORKING_PROXY_LIST_PATH,
    XLSX_PATH,
)

# --- raw HTTP transport (patchable globals used by tests) ------------------
from .raw_http import (
    CurlHttpVersion,
    http_requests,
    _avito_access_limited,
    _avito_cookie_header,
    _avito_has_items,
    _avito_http_get,
    _avito_request_headers,
    _make_http_session,
)

# --- HTML/JSON extraction ---------------------------------------------------
from .extraction import (
    _article_in_listing_text,
    _clean_text,
    _extract_declared_part_numbers,
    _extract_from_html,
    _extract_from_initial_json,
    _extract_from_item_blocks,
    _json_field,
    _json_search_text,
    _json_string,
    _normalize_article_match_text,
    _parse_price,
    _strip_tags,
)

# --- row filters -------------------------------------------------------------
from .filters import (
    _condition_hint_from_text,
    _filter_only_new_condition,
    _filter_price_outliers,
    _filter_price_outliers_for_group,
    _filter_rows,
    _has_analog_part_text,
    _has_blocked_condition_text,
    _has_new_condition_text,
    _item_location_slug,
    _median,
    _price_num,
    _row_matches_filters,
    _row_matches_region,
)

# --- article resolution ------------------------------------------------------
from .articles import (
    _all_effective_articles,
    _avito_article_count_status,
    _avito_volume_plan,
    _effective_articles,
    _load_auto_avito_article_buckets,
    _load_auto_avito_articles,
)

# --- URL building --------------------------------------------------------------
from .urls import (
    _alternate_search_status,
    _article_query_variants,
    _build_source_urls,
    _is_alternate_source,
    _prepare_source_url,
    _should_skip_alternate_source,
    _url_for_page,
    _with_only_new_condition_param,
    _with_sort_param,
)

# --- proxy pool ----------------------------------------------------------------
from .proxy import (
    _is_avito_limit_error,
    _is_transient_proxy_error,
    _load_proxy_pool,
    _load_proxy_pool_from,
    _load_working_proxy_pool,
    _mark_runtime_proxy_bad,
    _pick_proxy,
    _proxy_key,
    _proxy_pool_count,
    _proxy_public_label,
    _proxy_quarantine_count,
    _proxy_quarantine_ttl,
    _quarantine_proxy,
    _record_runtime_proxy_result,
    _refresh_working_proxy_pool,
    _release_proxy_quarantine,
    _release_runtime_proxy,
    _runtime_proxy_snapshot,
    _runtime_proxy_state,
    _save_proxy_audit_cursor,
    _select_proxy_audit_batch,
    _working_proxy_pool_count,
    configure_article_source,
)

# --- checkpoint / resume ---------------------------------------------------------
from .checkpoint import (
    _checkpoint_path,
    _checkpoint_rows,
    _checkpoint_signature,
    _checkpoint_status,
    _group_sources,
    _load_resume_checkpoint,
    _partition_sources,
    _save_parser_checkpoint,
    _source_group_progress,
)

# --- settings / worker profiles / status ------------------------------------------
from .settings import (
    _auth_status,
    _load_account_secrets,
    _normalize_read_settings,
    _normalize_settings,
    _normalize_worker_profiles,
    _public_settings,
    _runtime_worker_settings,
    _save_account_secrets,
    _set_runtime_status,
    _set_status,
    _worker_paths,
    _worker_profile_statuses,
    get_avito_market_status,
    load_avito_market_settings,
    save_avito_market_settings,
)

# --- HTTP fetch / pacing --------------------------------------------------------------
from .http_client import _fetch, _sleep_between_avito_requests

# --- outputs -----------------------------------------------------------------------
from .outputs import (
    _prepare_output_rows,
    _write_outputs,
    _write_runtime_outputs,
    avito_market_download_path,
    write_avito_market_outputs_to_paths,
)

# --- top-level orchestration ---------------------------------------------------------
from .worker import (
    _active_worker_settings,
    _run_worker,
    _runner,
    run_avito_market_parser,
    run_avito_market_parser_for_articles,
    start_avito_market_parser,
    stop_avito_market_parser,
)
