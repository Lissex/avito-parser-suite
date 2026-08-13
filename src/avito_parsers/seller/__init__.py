"""Public surface of the Avito seller-profile scraper package.

Split by responsibility, mirroring ``avito_parsers.search``'s layering:
``constants``/``state``/``_io`` -> ``checkpoint``/``outputs``/``extraction``
-> ``settings``/``status`` -> ``worker``.

Everything commonly used externally (by ``cli.py`` and the test suite) is
re-exported here so ``from avito_parsers import seller`` / ``from .seller
import X`` keeps working exactly as it did when this was one file.
"""
from __future__ import annotations

from . import checkpoint, constants, extraction, outputs, settings, state, status, worker

from .constants import CSV_PATH, DATA_DIR, DEFAULT_SETTINGS, JSON_PATH, OUTPUT_COLUMNS, XLSX_PATH

from .checkpoint import _checkpoint_signature, _save_checkpoint

from .extraction import (
    _detail_text_value,
    _extract_article_number,
    _extract_detail,
    _find_all_items_url,
    _item_id_from_url,
    _itemprop_integer,
    _json_number,
    _meta_content,
    _seller_id,
    _seller_profile,
    _validated_listing_rows,
    _with_page,
)

from .outputs import _file_info, _write_outputs

from .settings import (
    _normalize_settings,
    _split_urls,
    load_avito_seller_settings,
    save_avito_seller_settings,
)

from .status import _set_status, get_avito_seller_status

from .worker import (
    _runner,
    _runtime_settings,
    _wait_between_requests,
    avito_seller_download_path,
    run_avito_seller_parser,
    start_avito_seller_parser,
    stop_avito_seller_parser,
)
