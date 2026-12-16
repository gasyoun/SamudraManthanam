- **2026-12-16 — search runtime: display-order fast path + regex scan de-sort**

  `corpus_lines` is an FTS5 table, so every column but `line_text` is
  UNINDEXED: ordering by `(sources.sort_order, line_num)` made SQLite read,
  join and sort the whole match set in a temp B-tree before `LIMIT` could take
  50 rows. Two fixes, both in `web/app/services/`:

  * `display_order.py` (new) + `search_plain`: when a corpus is verified to be
    in display order by rowid (`corpus_meta.display_order_rowid=1`),
    `/api/search` orders by `cl.rowid` and stops at the limit. The property is
    never assumed: `ingest` verifies each corpus it builds and writes or clears
    the flag (`corpus_meta` is rewritten wholesale per publish), and
    `web/scripts/verify_display_order.py` does the same for an existing
    corpus.db (`--write` / `--clear`). Unverified corpora keep the exact sorted
    query. OPS.md documents the one-time prod step.
  * `search_regex`: the global `ORDER BY` was removed from the scan (it sorted
    every row before the first was yielded to the H1926 deadline loop); rows
    stream in FTS rowid order and the capped result list is sorted into
    display order afterwards.

  Measured on a 1.5M-line synthetic corpus (same box, in-process ASGI):
  plain search 1 450–1 774 ms → 48–57 ms (26–37×), regex 8 482 ms → 29 ms
  (292×); result lists proven identical to the sorted query on ten
  query/filter shapes. `web/tests/test_display_order.py` (13 tests) covers the
  checker, flag lifecycle, stale-flag clearing and slow-vs-fast equivalence;
  the full suite stays green.
