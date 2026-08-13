"""Static configuration for the Avito seller-profile scraper: paths,
defaults and output columns. Mirrors ``search/constants.py``'s role — the
bottom layer every other module in this package can depend on safely, read
via ``constants.NAME`` (never destructured) so tests can monkeypatch paths.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

MSK_TZ = ZoneInfo("Europe/Moscow")
DATA_DIR = Path("data/free_parsing/avito_seller")
SETTINGS_PATH = DATA_DIR / "settings.json"
STATUS_PATH = DATA_DIR / "status.json"
CHECKPOINT_PATH = DATA_DIR / "checkpoint.json"
CSV_PATH = DATA_DIR / "output.csv"
XLSX_PATH = DATA_DIR / "output.xlsx"
JSON_PATH = DATA_DIR / "output.json"

DEFAULT_SETTINGS: dict[str, Any] = {
    "seller_urls": [],
    "max_pages": 120,
    "max_ads": 3000,
    "parse_details": True,
    "resume_from_checkpoint": True,
    "min_delay_sec": 40.0,
    "max_delay_sec": 60.0,
    "pause_after_requests": 50,
    "pause_after_sec": 300.0,
    "long_pause_after_requests": 200,
    "long_pause_after_sec": 600.0,
    "timeout_sec": 35.0,
    "retries": 2,
    "use_proxy_pool": True,
}

OUTPUT_COLUMNS = [
    "seller_url",
    "seller_id",
    "seller_name",
    "seller_rating",
    "seller_reviews",
    "seller_items_count",
    "avito_id",
    "article",
    "title",
    "price",
    "quantity",
    "views",
    "brand",
    "condition",
    "location",
    "published_at",
    "description",
    "image_url",
    "url",
    "list_page",
    "parsed_at",
    "detail_error",
]
