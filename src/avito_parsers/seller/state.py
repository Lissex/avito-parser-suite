"""Mutable process-wide runtime state for the seller-parser's background
task manager (``start_avito_seller_parser`` / ``stop_avito_seller_parser``).

Same rationale as ``search/state.py``: read/write via ``state.NAME``
attribute access everywhere, never ``from .state import NAME``, so a write
from one function (e.g. ``stop_avito_seller_parser`` setting
``state.stop_requested = True``) is visible to the run loop checking it.
"""
from __future__ import annotations

import asyncio

task: asyncio.Task | None = None
stop_requested = False
