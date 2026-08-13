"""Shared "is a periodic pause due right now" decision, used by every
request loop that paces itself against Avito's rate limits (the main search
worker, the free-search worker, and the seller-profile scraper).

Pure and side-effect free on purpose: each call site paces a different
resource (one concurrency lane's request count, a whole worker's, or a
seller-parser run's) and needs its own status-callback wiring and its own
``await asyncio.sleep(...)`` — only the "which bucket applies, and for how
long" arithmetic was actually identical between them, so that's the only
part pulled out here.
"""
from __future__ import annotations


def periodic_pause_seconds(
    request_count: int,
    *,
    long_every: int,
    long_pause: float,
    short_every: int,
    short_pause: float,
) -> tuple[float, bool]:
    """Return ``(pause_seconds, is_long_pause)`` for this ``request_count``,
    or ``(0.0, False)`` if no periodic pause is due. The long-pause
    threshold is checked first, so it wins if both land on the same
    ``request_count``."""
    if long_every > 0 and long_pause > 0 and request_count > 0 and request_count % long_every == 0:
        return long_pause, True
    if short_every > 0 and short_pause > 0 and request_count > 0 and request_count % short_every == 0:
        return short_pause, False
    return 0.0, False
