- **2026-12-29 — H9428: `/s/svasti` was a 5.7 MB page; it is paginated and byte-bounded now, and a cold dictionary sitemap shard no longer stacks builds**

  Measured before changing anything. `/s/svasti` returned 560 rows, not
  the 5,000 the code allowed: the query costs 0.02 s on the live corpus and
  carries 1.1 MB of source HTML, yet the page was 5,771,270 B — the result
  template emits ~10 KB per hit (the line's HTML once more inside
  `data-text`, a KWIC excerpt, share links) and the page rendered every
  hit. Rows alone cannot bound that: the largest single `line_html` in the
  corpus is 615,106 B (376 lines exceed 20 KB), so one hit outgrows any row
  cap. The page is therefore bounded twice: `SEARCH_PAGE_SIZE` (30) with
  `?page=N` — plain mode pages in SQLite (`LIMIT ? OFFSET ?`), regex,
  morphological and case/whole-word searches keep their row ceiling and cut
  the window from the top — and `_FRAGMENT_BUDGET_BYTES` (330,000) on the
  rendered block. A page over budget keeps every row listed: the heaviest
  lines become 1,500-character plain-text excerpts, largest first, so
  `?page=N` never skips a hit; the citation block still links to the full
  line. The total stays a real count (one FTS5 `COUNT(*)`, 0.003 s for 560
  hits) wherever it is cheap; the other modes show the range they have. A
  page past the last one hands over to the last page rather than showing
  «Страница 4 из 3».

  The shards were NOT rebuilt on every request, contrary to the finding
  that opened this: warm, they answer from the memo with a 70–120 ms TTFB.
  The 12.7 s was the cold worker. `corpus_lines` has no index on
  `source_id`, so loading a dictionary is a full pass over 744,151 rows;
  one cold shard is 0.7–1.25 s (scan + fetch ≈ 0.5 s, parse ≈ 0.15 s,
  render ≈ 0.6 s for kochergina's 29,180 entries), run on the event loop,
  once per shard per worker — two workers — with no coalescing: every
  request arriving mid-build started a pass of its own and waited behind
  the others, right after the 28-12-2026 deploy. Now at most one build per
  shard runs at a time (per-code lock, memo re-checked inside), the render
  runs on a worker thread, and a build exceeding 20 s answers 503 +
  `Retry-After` and is not retried for 60 s — never an empty 200, which
  this route's fail-soft would otherwise turn into a de-listed dictionary.

  Pinned in `web/tests/test_response_size_bounds.py` (14 tests): 105 hits
  page 30/30/15 without overlap or gap, one 615,106-B line stays under
  500 KB, thirty 40 KB lines all stay listed within the budget, the
  fragment budget plus the chrome measured on a real page is under the
  500 KB figure, eight concurrent cold requests build a shard once, a warm
  shard never rebuilds, a timed-out build answers 503 and is not retried.
  `web/scripts/seo_live_probe.sh` now fails on `/s/svasti` over 500 KB or
  2 s and on any shard over 2 s, on two consecutive passes. Not yet
  measured on production: this repository is PR-only, so the live figures
  above are the pre-fix ones. No `web/corpus_builder/jsonl` file and no
  `corpus_db` was changed; an index on `corpus_lines(source_id)` would
  remove the remaining ~0.5 s cold scan and belongs to the corpus build.
