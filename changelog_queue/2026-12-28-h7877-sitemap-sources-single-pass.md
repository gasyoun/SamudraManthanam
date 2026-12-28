- **2026-12-28 — H7877 follow-up: `/sitemap-sources.xml` answered after minutes; one memoised pass over `corpus_lines`**

  `corpus_lines` is an FTS5 table whose `source_id` and `line_html` columns
  are both UNINDEXED, so no predicate on them can seek. The hreflang helper
  ran a correlated `EXISTS (… line_html LIKE '%chapter_block iast%')` per
  source: one full table pass for every source that has no marker line. That
  was cheap on the ~120k-line, mostly-parallel corpus it was written for
  (05-08-2026). After the 16-12-2026 re-ingest — 744,151 rows, 235 sources,
  4 of them parallel — each request cost 231 passes, and nginx has logged
  `499`, 0 bytes for the route since 17-12-2026 21:51Z (GPTBot). That predates
  the H7877 deploy of 27-12-2026 05:03Z by ten days and the helper's SQL was
  not changed by it, so this was not a regression of that deploy.

  One pass now classifies every source (`source_id IN (SELECT … LIKE …)`):
  0.53 s over 236 MB of `line_html`, measured on a read-only copy of the
  production corpus. The result is memoised per process while
  `corpus_meta.generated_at` is unchanged (10 minutes; a failed pass is not
  retried for 60 seconds), and the route waits for the pass for at most 15
  seconds — past that it serves a valid sitemap without hreflang alternates
  rather than hang.

  `web/scripts/seo_live_probe.sh` is the live SEO probe, committed so a
  verifier re-runs one copy instead of a `/tmp` file. It now fetches every
  child the sitemap index advertises, discovered from the index, inside a hard
  timeout, and fails on a timeout or malformed XML: its predecessor skipped 2
  of 8 children and printed ALL PASS while this route hung.

  Not fixed here: `/sitemap-compare.xml` runs one pass per work
  (`enumerate_verses`), the same linear class, about three passes on the live
  corpus — slow, not a hang. Tracked as a GTD row.
