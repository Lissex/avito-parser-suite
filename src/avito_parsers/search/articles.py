"""Resolve the effective article list a run should search for: articles the
user typed explicitly in settings, plus (optionally) articles auto-loaded
from the sellable spare-parts catalog via ``state.article_source_loader``.
"""
from __future__ import annotations

from typing import Any

from . import state
from .extraction import _normalize_article_match_text


def _load_auto_avito_article_buckets() -> dict[str, list[str]]:
    if state.article_source_loader is None:
        return {"spare_parts": [], "engine_groups": []}

    articles: list[str] = []
    seen: set[str] = set()
    for source in state.article_source_loader():
        article = str(source or "").strip()
        normalized = _normalize_article_match_text(article)
        if not article or not normalized or normalized in seen:
            continue
        articles.append(article)
        seen.add(normalized)
    return {"spare_parts": sorted(articles), "engine_groups": []}


def _load_auto_avito_articles() -> list[str]:
    """Load Avito parser articles from sellable spare parts only.

    DVS group names such as CFN, G4NA or 1ZZ-FE are intentionally excluded: they
    are not part numbers and Avito returns noisy unrelated parts for them.
    """
    buckets = _load_auto_avito_article_buckets()
    articles: list[str] = []
    seen: set[str] = set()
    for source in buckets.get("spare_parts", []):
        if source and source not in seen:
            articles.append(source)
            seen.add(source)
    return sorted(articles)


def _all_effective_articles(settings: dict[str, Any]) -> list[str]:
    articles: list[str] = []
    seen: set[str] = set()
    for source in (settings.get('articles') or []):
        article = str(source or '').strip()
        if article and article not in seen:
            articles.append(article)
            seen.add(article)
    if settings.get('auto_load_articles', True):
        for article in _load_auto_avito_articles():
            if article not in seen:
                articles.append(article)
                seen.add(article)
    return articles


def _effective_articles(settings: dict[str, Any]) -> list[str]:
    articles = _all_effective_articles(settings)
    limit = int(settings.get('max_articles_per_run') or 0)
    if limit > 0:
        return articles[:limit]
    return articles


def _avito_volume_plan(settings: dict[str, Any]) -> dict[str, int]:
    article_count = len(_effective_articles(settings))
    pages = int(settings.get('pages') or 1)
    per_article_limit = int(settings.get('max_ads_per_article') or 0)
    overall_limit = int(settings.get('max_ads') or 0)
    by_articles = article_count * per_article_limit if per_article_limit > 0 else 0
    if by_articles and overall_limit:
        planned_ads = min(by_articles, overall_limit)
    else:
        planned_ads = by_articles or overall_limit
    return {
        'planned_articles_count': article_count,
        'planned_request_count': article_count * pages,
        'planned_ads_by_articles': by_articles,
        'planned_ads_limit': planned_ads,
    }


def _avito_article_count_status(settings: dict[str, Any]) -> dict[str, int]:
    buckets = _load_auto_avito_article_buckets() if settings.get('auto_load_articles', True) else {"spare_parts": [], "engine_groups": []}
    all_effective = _all_effective_articles(settings)
    effective = _effective_articles(settings)
    return {
        'auto_spare_parts_count': len(buckets.get("spare_parts", [])),
        'auto_engine_groups_count': 0,
        'excluded_engine_groups_count': len(buckets.get("engine_groups", [])),
        'auto_articles_count': len(_load_auto_avito_articles()) if settings.get('auto_load_articles', True) else 0,
        'available_articles_count': len(all_effective),
        'effective_articles_count': len(effective),
        **_avito_volume_plan(settings),
    }
