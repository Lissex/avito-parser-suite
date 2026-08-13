from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import shutil
from pathlib import Path
from typing import Any

from . import search, seller


ARTICLE_COLUMNS = ("article", "source_article", "артикул", "sku")


def _articles_from_file(path: Path) -> list[str]:
    if not path.exists():
        raise FileNotFoundError(f"Файл артикулов не найден: {path}")
    if path.suffix.lower() not in {".csv", ".tsv"}:
        return [line.strip() for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]

    delimiter = "\t" if path.suffix.lower() == ".tsv" else ","
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, delimiter=delimiter)
        fields = {str(name or "").strip().lower(): name for name in (reader.fieldnames or [])}
        selected = next((fields[name] for name in ARTICLE_COLUMNS if name in fields), None)
        if selected is None:
            raise ValueError(f"В {path} нужна колонка article, source_article, артикул или sku")
        return [str(row.get(selected) or "").strip() for row in reader if str(row.get(selected) or "").strip()]


def _collect_articles(args: argparse.Namespace) -> list[str]:
    values = list(args.article or [])
    if args.articles_file:
        values.extend(_articles_from_file(Path(args.articles_file)))
    return list(dict.fromkeys(value.strip() for value in values if value.strip()))


def _install_proxy_file(path_value: str | None) -> None:
    if not path_value:
        return
    source = Path(path_value).expanduser().resolve()
    if not source.exists():
        raise FileNotFoundError(f"Файл прокси не найден: {source}")
    search.PROXY_LIST_PATH.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, search.PROXY_LIST_PATH)
    search.PROXY_LIST_PATH.chmod(0o600)


def _single_worker_payload(args: argparse.Namespace) -> dict[str, Any]:
    target = getattr(args, "target", "avito")
    cookie = str(os.environ.get("AVITO_COOKIE") or "").strip()
    if not cookie and target == "mock":
        # The local mock server does not check auth at all; a real Avito
        # cookie is only needed for --target avito.
        cookie = "mock-session=1"
    profile: dict[str, Any] = {
        "id": "account_1",
        "name": "Avito account 1",
        "enabled": True,
        "proxy_pool_id": "avito_account_1",
    }
    if cookie:
        profile["cookies"] = cookie
    payload: dict[str, Any] = {
        "worker_profiles": [profile],
        "use_proxy_pool": not args.direct,
        "min_delay_sec": args.min_delay,
        "max_delay_sec": args.max_delay,
        "pages": args.pages,
        "max_ads_per_article": args.max_ads_per_article,
        "auto_load_articles": False,
        "resume_from_checkpoint": args.resume,
        "concurrency": getattr(args, "concurrency", 1),
    }
    if getattr(args, "max_ads", 0):
        payload["max_ads"] = args.max_ads
    if target == "mock":
        base = str(getattr(args, "mock_base_url", "") or "http://127.0.0.1:8756").rstrip("/")
        payload["search_url_template"] = f"{base}/{{region}}/{{category}}?q={{query}}"
    return payload


async def _run_search(args: argparse.Namespace) -> dict[str, Any]:
    articles = _collect_articles(args)
    if not articles:
        raise ValueError("Передайте хотя бы один артикул")
    _install_proxy_file(args.proxy_file)
    payload = {**_single_worker_payload(args), "articles": articles, "urls": []}
    return await search.run_avito_market_parser(payload)


async def _run_free(args: argparse.Namespace) -> dict[str, Any]:
    articles = _collect_articles(args)
    if not articles:
        raise ValueError("Передайте хотя бы один артикул")
    _install_proxy_file(args.proxy_file)
    search.save_avito_market_settings(_single_worker_payload(args))
    output = Path(args.output).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    return await search.run_avito_market_parser_for_articles(articles, output_csv_path=output)


async def _run_seller(args: argparse.Namespace) -> dict[str, Any]:
    _install_proxy_file(args.proxy_file)
    common = _single_worker_payload(args)
    search.save_avito_market_settings(common)
    return await seller.run_avito_seller_parser({
        "seller_urls": args.seller_url,
        "max_pages": args.max_pages,
        "max_ads": args.max_ads,
        "parse_details": not args.no_details,
        "resume_from_checkpoint": args.resume,
        "min_delay_sec": args.min_delay,
        "max_delay_sec": args.max_delay,
        "use_proxy_pool": not args.direct,
    })


def _add_network_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--proxy-file", help="Путь к приватному proxy-файлу")
    parser.add_argument("--direct", action="store_true", help="Не использовать proxy-пул")
    parser.add_argument("--min-delay", type=float, default=40.0, help="Минимальная задержка, секунд")
    parser.add_argument("--max-delay", type=float, default=50.0, help="Максимальная задержка, секунд")
    parser.add_argument("--resume", action=argparse.BooleanOptionalAction, default=True, help="Продолжать с checkpoint")


def _add_throughput_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--target",
        choices=("avito", "mock"),
        default="avito",
        help="avito — реальный avito.ru (по умолчанию); mock — локальный bench/mock_avito_server.py для замера скорости пайплайна без реальных запросов",
    )
    parser.add_argument(
        "--mock-base-url",
        default="http://127.0.0.1:8756",
        help="Адрес локального mock-сервера (используется только с --target mock)",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=1,
        help="Сколько артикулов опрашивать одновременно на один воркер (по умолчанию 1 — прежнее последовательное поведение)",
    )


def _add_article_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--article", action="append", help="Артикул; параметр можно повторять")
    parser.add_argument("--articles-file", help="TXT, CSV или TSV со списком артикулов")
    parser.add_argument("--pages", type=int, default=1)
    parser.add_argument("--max-ads-per-article", type=int, default=5)
    parser.add_argument("--max-ads", type=int, default=0, help="Общий лимит объявлений в выдаче (0 = значение по умолчанию, 1500)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="avito-parsers", description="Avito search and seller parser suite")
    subparsers = parser.add_subparsers(dest="command", required=True)

    search_parser = subparsers.add_parser("search", help="Основной поиск по артикулам")
    _add_article_arguments(search_parser)
    _add_network_arguments(search_parser)
    _add_throughput_arguments(search_parser)

    free_parser = subparsers.add_parser("free-search", help="Изолированный свободный поиск")
    _add_article_arguments(free_parser)
    _add_network_arguments(free_parser)
    _add_throughput_arguments(free_parser)
    free_parser.add_argument("--output", default="output/free_avito.csv")

    seller_parser = subparsers.add_parser("seller", help="Сбор объявлений магазина")
    seller_parser.add_argument("--seller-url", action="append", required=True)
    seller_parser.add_argument("--max-pages", type=int, default=120)
    seller_parser.add_argument("--max-ads", type=int, default=3000)
    seller_parser.add_argument("--no-details", action="store_true")
    seller_parser.set_defaults(pages=1, max_ads_per_article=5)
    _add_network_arguments(seller_parser)
    return parser


def main() -> None:
    args = build_parser().parse_args()
    runners = {"search": _run_search, "free-search": _run_free, "seller": _run_seller}
    result = asyncio.run(runners[args.command](args))
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
