"""Build the list of Avito search-result URLs a run needs to fetch: one (or
more, for alt-spelling variants) URL per effective article, plus any
explicit extra URLs from settings, each with the sort/condition query
params applied and de-duplicated."""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qsl, quote_plus, urlencode, urlparse, urlunparse

from . import constants
from .articles import _effective_articles
from .extraction import _normalize_article_match_text


def _article_query_variants(raw: str) -> list[str]:
    text = str(raw or '').strip()
    variants: list[str] = []
    for value in (text,):
        if value and value not in variants:
            variants.append(value)
    compact = _normalize_article_match_text(text)
    if '-' in text and compact and compact not in variants:
        variants.append(compact)
    elif len(compact) in {10, 11}:
        hyphenated = f'{compact[:5]}-{compact[5:]}'
        if hyphenated not in variants:
            variants.append(hyphenated)
    return variants


def _is_alternate_source(sources: list[tuple[str, str]], source_index: int) -> bool:
    if source_index <= 0 or source_index >= len(sources):
        return False
    source_article = sources[source_index][0]
    return bool(source_article and sources[source_index - 1][0] == source_article)


def _should_skip_alternate_source(
    sources: list[tuple[str, str]],
    source_index: int,
    start_page: int,
    per_source_counts: dict[str, int],
) -> bool:
    if start_page != 1 or not _is_alternate_source(sources, source_index):
        return False
    source_article = sources[source_index][0]
    return int(per_source_counts.get(source_article, 0)) >= constants.ALTERNATE_ARTICLE_MIN_RESULTS


def _alternate_search_status(settings: dict[str, Any]) -> dict[str, int]:
    return {
        'min_results': constants.ALTERNATE_ARTICLE_MIN_RESULTS,
        'performed': int(settings.get('_runtime_alternate_queries') or 0),
        'skipped': int(settings.get('_runtime_alternate_skipped') or 0),
    }


def _with_sort_param(url: str, settings: dict[str, Any]) -> str:
    if str(settings.get('sort_order') or 'default') != 'price_asc':
        return url
    try:
        parsed = urlparse(url)
        query = [(key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True) if key != 's']
        query.append(('s', '1'))
        return urlunparse(parsed._replace(query=urlencode(query)))
    except Exception:
        sep = '&' if '?' in url else '?'
        return f'{url}{sep}s=1'


def _with_only_new_condition_param(url: str, settings: dict[str, Any]) -> str:
    if not settings.get('only_new_condition', True):
        return url
    try:
        parsed = urlparse(url)
        query = parse_qsl(parsed.query, keep_blank_values=True)
        if not any(key == 'f' for key, _value in query):
            query.append(('f', constants.AVITO_NEW_CONDITION_FILTER))
        if not any(key == 'cd' for key, _value in query):
            query.append(('cd', '1'))
        return urlunparse(parsed._replace(query=urlencode(query)))
    except Exception:
        sep = '&' if '?' in url else '?'
        return f'{url}{sep}f={constants.AVITO_NEW_CONDITION_FILTER}&cd=1'


def _prepare_source_url(url: str, settings: dict[str, Any]) -> str:
    return _with_only_new_condition_param(_with_sort_param(url, settings), settings)


def _build_source_urls(settings: dict[str, Any]) -> list[tuple[str, str]]:
    sources: list[tuple[str, str]] = []
    template = str(settings.get('search_url_template') or constants.DEFAULT_SETTINGS['search_url_template'])
    for article in _effective_articles(settings):
        raw = str(article or '').strip()
        if not raw:
            continue
        for query_article in _article_query_variants(raw):
            query_text = f"{query_article} {settings.get('search_query') or ''}".strip()
            query = quote_plus(query_text)
            try:
                url = template.format(query=query, article=quote_plus(query_article), raw_article=query_article, region=settings.get('region') or 'all', category=settings.get('category') or 'zapchasti_i_aksessuary')
                url = _prepare_source_url(url, settings)
            except Exception:
                url = constants.DEFAULT_SETTINGS['search_url_template'].format(query=query, article=quote_plus(query_article), raw_article=query_article, region=settings.get('region') or 'all', category=settings.get('category') or 'zapchasti_i_aksessuary')
                url = _prepare_source_url(url, settings)
            sources.append((raw, url))
    for url in settings.get('urls') or []:
        sources.append(('', _prepare_source_url(str(url).strip(), settings)))
    unique: list[tuple[str, str]] = []
    seen: set[str] = set()
    for article, url in sources:
        if url and url not in seen:
            unique.append((article, url))
            seen.add(url)
    return unique


def _url_for_page(url: str, page: int) -> str:
    if page <= 1:
        return url
    sep = '&' if '?' in url else '?'
    if re.search(r'([?&])p=\d+', url):
        return re.sub(r'([?&])p=\d+', rf'\g<1>p={page}', url)
    return f'{url}{sep}p={page}'
