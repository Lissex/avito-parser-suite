#!/usr/bin/env python3
"""Local mock Avito HTTP server used to benchmark avito_parsers throughput.

It serves synthetic search-result pages that match EXACTLY the markup
contract that ``avito_parsers.search._extract_from_item_blocks`` /
``_extract_from_html`` look for (``data-marker="item"``, ``data-item-id``,
``data-marker="item-title"``, ``itemProp="price"``,
``data-marker="seller-info/name"``, ``data-marker="item-sp-params"`` with a
bullet-separated declared part number, plus "Состояние: Новое" text for the
condition filter). The production parsing/filtering code in ``search.py``
runs completely unmodified against these pages.

This lets us measure the real throughput of the parser pipeline (fetch loop,
concurrency, filters, checkpointing, output writing) without touching the
real avito.ru — no account, no cookies, no proxies needed, and no risk of
getting the tester's own IP rate-limited or banned.

Usage:
    python bench/mock_avito_server.py --port 8756

Tunables let you approximate real-world network conditions:
    --min-latency-ms / --max-latency-ms   per-request simulated latency
    --error-rate                          probability of a simulated 429
"""
from __future__ import annotations

import argparse
import random
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

ITEM_TEMPLATE = """
<div data-marker="item" data-item-id="{item_id}">
  <a data-marker="item-title" href="/moskva/zapchasti_i_aksessuary/detal_{article_slug}_{item_id}" title="{title}">{title}</a>
  <meta itemProp="price" content="{price}">
  <div data-marker="seller-info/name">{seller}</div>
  <p data-marker="item-sp-params">Артикул &bull; {article}</p>
  <div class="item-description">Состояние: Новое. Оригинальная деталь, артикул {article}, в наличии, отправка по РФ.</div>
</div>
"""

PAGE_TEMPLATE = """<!doctype html>
<html><head><title>Avito mock search</title></head>
<body>
<div data-marker="catalog-serp">
{items}
</div>
</body></html>
"""

SELLERS = ["ООО АвтоЗапчасть", "ИП Иванов", "Магазин Деталь24", "СТО Прогресс", "АвтоМир"]


class MockAvitoHandler(BaseHTTPRequestHandler):
    server_version = "MockAvito/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):  # noqa: A002 - keep benchmark output quiet
        pass

    def do_GET(self):
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        q = (query.get("q", [""])[0] or "").strip()
        article = q.split(" ", 1)[0] if q else "UNKNOWN"

        latency = random.uniform(self.server.min_latency, self.server.max_latency)  # type: ignore[attr-defined]
        if latency > 0:
            time.sleep(latency)

        if self.server.error_rate and random.random() < self.server.error_rate:  # type: ignore[attr-defined]
            body = "Доступ ограничен".encode("utf-8")
            self.send_response(429)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        items_count = random.randint(2, 5)
        items_html = []
        for i in range(items_count):
            item_id = str(abs(hash((article, i, self.server.seed))) % 900_000_000 + 100_000_000)  # type: ignore[attr-defined]
            price = random.randint(800, 15000)
            slug = re.sub(r"[^0-9a-zA-Z]+", "-", article).strip("-").lower() or "detal"
            items_html.append(
                ITEM_TEMPLATE.format(
                    item_id=item_id,
                    article_slug=slug,
                    article=article,
                    title=f"Деталь {article}, оригинал, новая",
                    price=price,
                    seller=random.choice(SELLERS),
                )
            )
        body = PAGE_TEMPLATE.format(items="\n".join(items_html)).encode("utf-8")

        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main() -> None:
    parser = argparse.ArgumentParser(description="Local mock Avito server for benchmarking avito_parsers")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8756)
    parser.add_argument("--min-latency-ms", type=float, default=40.0)
    parser.add_argument("--max-latency-ms", type=float, default=160.0)
    parser.add_argument("--error-rate", type=float, default=0.0, help="Probability [0-1] of a simulated 429 response")
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()

    server = ThreadingHTTPServer((args.host, args.port), MockAvitoHandler)
    server.min_latency = args.min_latency_ms / 1000.0
    server.max_latency = max(server.min_latency, args.max_latency_ms / 1000.0)
    server.error_rate = args.error_rate
    server.seed = args.seed
    server.daemon_threads = True
    print(f"Mock Avito server listening on http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
