"""Resume/progress bookkeeping for a parser run: persist the accumulated rows
and per-article progress to a JSON checkpoint file so an interrupted run can
pick up where it left off, plus the pure helpers that group/partition sources
by article for concurrent per-worker processing.

Depends only on ``constants`` (paths, the settings-signature key list) and
``._io`` (json/path helpers).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import constants
from ._io import _ensure_dir, _now, _runtime_path


def _checkpoint_signature(settings: dict[str, Any], sources: list[tuple[str, str]]) -> dict[str, Any]:
    return {
        'settings': {key: settings.get(key) for key in constants._CHECKPOINT_SETTING_KEYS},
        'sources': [[article, url] for article, url in sources],
    }


def _checkpoint_path(settings: dict[str, Any] | None = None) -> Path:
    return _runtime_path(settings, '_checkpoint_path', constants.CHECKPOINT_PATH)


def _read_checkpoint(settings: dict[str, Any] | None = None) -> dict[str, Any] | None:
    path = _checkpoint_path(settings)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _write_checkpoint(data: dict[str, Any], settings: dict[str, Any] | None = None) -> None:
    _ensure_dir()
    path = _checkpoint_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


def _checkpoint_status(settings: dict[str, Any] | None = None) -> dict[str, Any]:
    checkpoint = _read_checkpoint(settings)
    if not checkpoint:
        return {'exists': False}
    return {
        'exists': True,
        'completed': bool(checkpoint.get('completed')),
        'done_pages': int(checkpoint.get('done_pages') or 0),
        'done_article_groups': int(checkpoint.get('done_article_groups') or 0),
        'total_article_groups': int(checkpoint.get('total_article_groups') or 0),
        'rows': len(checkpoint.get('rows') or []),
        'updated_at': checkpoint.get('updated_at') or '',
    }


def _load_resume_checkpoint(settings: dict[str, Any], sources: list[tuple[str, str]]) -> dict[str, Any] | None:
    if not settings.get('resume_from_checkpoint', True):
        return None
    checkpoint = _read_checkpoint(settings)
    if not checkpoint or checkpoint.get('completed'):
        return None
    if checkpoint.get('signature') != _checkpoint_signature(settings, sources):
        return None
    return checkpoint


def _group_sources(sources: list[tuple[str, str]]) -> list[dict[str, Any]]:
    """Group (article, url) sources by article, preserving order. All variants
    of one article are contiguous in ``sources`` (``_build_source_urls`` emits
    them back to back), so each group also carries the index of its first
    entry in the original list — that lets concurrent per-group workers keep
    calling ``_is_alternate_source``/``_should_skip_alternate_source`` with the
    real global index, unchanged."""
    groups: list[dict[str, Any]] = []
    group_indexes: dict[str, int] = {}
    for index, source in enumerate(sources):
        article, url = source
        key = f'article:{article}' if article else f'url:{index}:{url}'
        if key not in group_indexes:
            group_indexes[key] = len(groups)
            groups.append({'key': key, 'start_index': index, 'items': []})
        groups[group_indexes[key]]['items'].append(source)
    return groups


def _save_parser_checkpoint(settings: dict[str, Any], sources: list[tuple[str, str]], rows: list[dict[str, Any]], per_source_counts: dict[str, int], completed_group_keys: set[str], done_pages: int, completed: bool = False) -> None:
    total_article_groups = len(_group_sources(sources))
    checkpoint = {
        'completed': completed,
        'signature': _checkpoint_signature(settings, sources),
        'rows': rows,
        'per_source_counts': per_source_counts,
        'completed_group_keys': sorted(completed_group_keys),
        'done_pages': done_pages,
        'done_article_groups': len(completed_group_keys),
        'total_article_groups': total_article_groups,
        'updated_at': _now(),
    }
    _write_checkpoint(checkpoint, settings)


def _source_group_progress(sources: list[tuple[str, str]], next_source_index: int) -> tuple[int, int]:
    completed_sources = max(0, min(int(next_source_index or 0), len(sources)))
    done_groups = 0
    total_groups = 0
    index = 0
    while index < len(sources):
        article, _url = sources[index]
        end = index + 1
        if article:
            while end < len(sources) and sources[end][0] == article:
                end += 1
        total_groups += 1
        if end <= completed_sources:
            done_groups += 1
        index = end
    return done_groups, total_groups


def _partition_sources(sources: list[tuple[str, str]], worker_count: int) -> list[list[tuple[str, str]]]:
    partitions: list[list[tuple[str, str]]] = [[] for _ in range(max(1, worker_count))]
    for group in _group_sources(sources):
        target = min(range(len(partitions)), key=lambda idx: len(partitions[idx]))
        partitions[target].extend(group['items'])
    return partitions


def _checkpoint_rows(settings: dict[str, Any]) -> list[dict[str, Any]]:
    checkpoint = _read_checkpoint(settings) or {}
    rows = checkpoint.get('rows') or []
    return rows if isinstance(rows, list) else []
