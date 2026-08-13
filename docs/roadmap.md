# Roadmap

## Primary objective: throughput — done for the 3500/hour target

The original goal was to raise sustained throughput to 3500 article lookups/hour without losing checkpoints, result quality or rate-limit visibility. That goal is met and verified end-to-end (see [bench/results/REPORT.md](../bench/results/REPORT.md)): a full 3500-article run against a byte-for-byte-format-compatible mock server completed at **≈12 221 articles/hour**, a 3.5x margin over target, with 0 errors and no lost rows.

Completed:

1. ✅ **Reuse connections and sessions within each worker**, while keeping account and proxy state isolated — each concurrency lane now owns a persistent `Session` instead of a one-shot `http_requests.get()` per fetch.
2. ✅ **Bounded per-worker concurrency** (`--concurrency N`) with a group-based checkpoint model (`completed_group_keys`) that tolerates out-of-order completion, replacing the old single-cursor `next_source_index/next_page` resume that only worked for strictly sequential processing.
3. ✅ **Benchmark a realistic batch before increasing concurrency** — done at the full target scale (3500 articles), not just at 100–2000; two scale-only bugs (pacing-threshold and O(n²) partial-save) were caught and fixed at this stage specifically because the test was run at real volume instead of a small smoke batch.
4. ✅ **Split the codebase into reviewable modules** — `search.py` (2500+ lines) and `seller.py` (800+ lines) were both broken into small, single-responsibility packages (`search/`, `seller/`) with a strictly acyclic dependency graph, and the three periodic-pause implementations that had drifted apart across `search`, free-search and `seller` were consolidated into one shared, tested function (`avito_parsers/_pacing.py`). See [architecture.md](architecture.md#internal-module-layout) for the layout. This was not part of the original throughput ask — it was done afterward, on request, as a project health pass once the throughput target was already hit.
5. ✅ **Cross-platform correctness** — fixed two environment-specific breakages found while dogfooding the verification guide on a real Windows machine: an overly strict `requires-python` pin that silently broke the editable install, and a missing IANA tzdata source that made `zoneinfo.ZoneInfo('Europe/Moscow')` raise on Windows. Both are now covered by an explicit dependency/version fix rather than a workaround.

Still open (not required for the 3500/hour target, next-stage candidates):

6. Replace fixed/randomized delays with an adaptive per-worker scheduler driven by measured latency, success rate and recent limit responses, instead of static min/max delay bounds.
7. Split discovery and detail enrichment into separate queues so slow detail pages do not block article search.
8. Add a global request-budget coordinator across several workers and report effective requests per minute.
9. Persist request telemetry by phase: DNS/connect, first byte, parsing and wait time.
10. Benchmark intermediate scales (100/500/1000/2000) as regression checkpoints once the adaptive scheduler lands, to catch pacing regressions earlier than "only found at 3500."

## Data enrichment

- Collect the seller or shop name consistently in main search and both free-parser modes.
- Collect listing view counts consistently, including free search.
- Keep detail enrichment optional because opening every listing increases both duration and request volume.
- Expose enrichment coverage and detail-page errors in the final report.

## Quality

- Add captured, anonymized HTML fixtures for search, seller and detail layouts.
- Expand regression coverage for region, condition, original/analogue and declared part-number filters.
- Add structured metrics for proxy recovery, quarantine age and checkpoint resumes.
