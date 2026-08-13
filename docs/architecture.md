# Architecture

```mermaid
flowchart LR
    A[Article list] --> S[Search parser]
    F[Free article list] --> S
    U[Seller URL] --> M[Seller parser]
    S --> W[Worker partitioner]
    M --> W
    W --> H[HTTP client and session]
    H --> P[Isolated proxy pool]
    H --> Q[Audit and quarantine]
    W --> C[Checkpoint]
    W --> R[Filters and deduplication]
    R --> O[CSV / XLSX / JSON]
```

## Components

- `avito_parsers.search` — the common search engine used by the main and free-search modes.
- `avito_parsers.seller` — discovers a seller profile, enumerates its listings and can enrich each listing from the detail page.
- `avito_parsers.cli` — a standalone entry point without a web panel or inventory database.
- `avito_parsers._pacing` — the "is a periodic anti-rate-limit pause due right now" arithmetic shared by both parsers, so it's implemented and tested once instead of three times.
- Runtime state is kept under `data/` and excluded from version control.

The package accepts article lists explicitly. A host application may register its own article provider through `configure_article_source()` without coupling the parser to a particular inventory system.

## Internal module layout

Both `search` and `seller` used to be single files (2500+ and 800+ lines respectively). They are now packages, split by responsibility into small, independently readable modules with a strictly layered, cycle-free dependency graph — lower layers never import from higher ones:

```
avito_parsers/
├── _pacing.py            # shared pause-timing arithmetic
├── cli.py
├── search/
│   ├── constants.py       # paths, defaults, regexes — the bottom layer
│   ├── _coerce.py         # generic value coercion (to_bool/to_int/to_float)
│   ├── _io.py             # generic JSON/file helpers
│   ├── state.py            # mutable runtime flags (running task, stop flag)
│   ├── raw_http.py         # lowest-level HTTP transport primitive
│   ├── extraction.py       # pure HTML/JSON → row-dict parsing
│   ├── filters.py          # region/condition/price/word filters
│   ├── articles.py         # effective article list resolution
│   ├── urls.py              # search URL construction
│   ├── proxy.py             # proxy pool, quarantine, rotation, audit
│   ├── checkpoint.py        # resume/checkpoint persistence
│   ├── settings.py          # settings load/save/normalize, worker profiles, status
│   ├── http_client.py       # fetch + retry + pacing, built on raw_http + proxy
│   ├── outputs.py           # CSV/XLSX/JSON writers
│   └── worker.py            # top-level orchestration (run/start/stop entry points)
└── seller/
    ├── constants.py
    ├── state.py
    ├── _io.py
    ├── checkpoint.py
    ├── outputs.py
    ├── extraction.py         # profile/listing/detail-page parsing
    ├── settings.py            # reuses search._coerce for numeric bounds
    ├── status.py
    └── worker.py               # top-level orchestration
```

Each package's `__init__.py` re-exports the names external code needs (`cli.py`, `seller.py`'s use of `search`'s HTTP/extraction helpers, the test suite), so callers still do `from avito_parsers import search` / `from .search import _fetch` exactly as before the split — the module boundary is an internal implementation detail, not a public API change.

Why this shape, specifically: a few modules (`constants`, `state`, `raw_http`) hold values that tests and runtime code monkeypatch or mutate at runtime (proxy list paths, the `stop_requested` flag, the `http_requests` client). Python's `unittest.mock.patch.object` only affects code that resolves a name through *that exact module's* globals — so every module that reads one of these values does it via `module.NAME` attribute access (`constants.PROXY_LIST_PATH`, `state.stop_requested`), never a destructured `from .constants import PROXY_LIST_PATH`. That single rule is what keeps the split transparent to both the test suite and to `stop_avito_market_parser()` correctly signalling a running worker loop.
