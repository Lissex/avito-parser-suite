"""Mutable process-wide runtime state for the background task manager
(``start_avito_market_parser`` / ``stop_avito_market_parser``).

Kept in its own module so every other module that needs to read or flip
these flags does it through ``state.NAME`` attribute access — never
``from .state import NAME``, which would copy the value and silently stop
seeing updates made elsewhere (e.g. ``stop_avito_market_parser`` setting
``state.stop_requested = True`` while a worker loop is checking it).
"""
from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Iterable

task: asyncio.Task | None = None
stop_requested = False
proxy_quarantine_lock = threading.RLock()
status_lock = threading.RLock()
article_source_loader: Callable[[], Iterable[str]] | None = None
