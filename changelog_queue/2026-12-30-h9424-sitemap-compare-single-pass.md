- **2026-12-30 — H9424: `/sitemap-compare.xml` took 2.5–7.2 s; one memoised pass over `corpus_lines` for every work**

  Measured before changing anything (`web/scripts/seo_live_probe.sh`,
  30-12-2026 00:58Z): `child /sitemap-compare.xml -> 200 in 2.528978s`, and
  eight direct requests answered in 2.52–7.16 s — on every request, 162,142
  B, 1,238 URLs. `enumerate_verses` in `web/app/services/compare_service.py`
  ran one `SELECT DISTINCT … JOIN sources … WHERE s.filename IN (…)` per work
  plus one per bridge, and `/sitemap-compare.xml` called it once per work:
  four linear FTS5 passes per request, none memoised. `corpus_lines` is an
  FTS5 table whose `source_id` and `link_id` are UNINDEXED, and both are
  stored after `line_text` and `line_html` in each record, so each pass walks
  the pages of the 236 MB of `line_html` — the class `/sitemap-sources.xml`
  had in H7877. The query plan agrees: per work `SCAN cl VIRTUAL TABLE
  INDEX 0:` plus a primary-key lookup per corpus row plus `USE TEMP B-TREE FOR
  DISTINCT`, and the bridge query is another full scan.

  One pass now reads `(source_id, link_id)` for every work — one `SCAN cl
  VIRTUAL TABLE INDEX 0:` and a source list read once — and the per-work
  grouping, the range expansion and the bridge chapter offsets happen in
  Python. The result is memoised per process while `corpus_meta.generated_at`
  is unchanged (10 minutes; a failed pass is not retried for 60 seconds), and
  a caller waits for the pass for at most 15 seconds. The `/compare/{work}`
  index pages read the same memo, so they stop paying the pass too.

  One deliberate difference from the degraded path H7877 chose. That route
  serves without hreflang when its pass is late; here an empty `<urlset>`
  behind a 200 would tell a crawler the verse URLs are gone, so
  `/sitemap-compare.xml` answers `503` with `Retry-After: 120` when the pass
  fails or exceeds its budget.

  The route moved to its own module, `web/app/routers/seo_compare.py`, the
  way the dictionary shards live in `seo_dict.py` and for the same reason:
  `seo.py` had 96 bytes left under the repository's 5,000-token file gate, so
  the fix could not land in it. Route path, XML shape and priority are
  unchanged.

  `web/tests/test_compare_scan.py` pins it: exactly one un-correlated scan in
  the query plan; the same answer as the per-work queries it replaced (the
  old SQL stays in the test as the oracle — bridge offsets, inverted ranges,
  out-of-range chapters, and verse-shaped `link_id`s on unrelated and orphan
  lines that must not leak); one pass shared by three works, the index pages
  and the sitemap, invalidated by a re-ingest; the 503 path and its retry
  gate; and a real pass cancelled at its budget still closing its connection.

  Not measured here: the live "after". At 00:58Z production still served the
  build before #511–#513 (the same probe reported `/s/svasti` at 5,771,270 B
  and two dictionary shards with 0 letter pages), so the route can be re-timed
  only after this deploys. The body before the change hashes to
  `27556a82b200ae3515b5bb4248a42b86125437ae7349e1badd798c7367d5a895`
  (162,142 B, `lastmod` 2026-12-16). The new route emits the same URLs in the
  same order, so the body must hash the same after the deploy for as long as
  the corpus is unchanged — a faster route that hashes differently lost URLs.

  What a read-only session on the live corpus did establish (648 MB
  `corpus.db`, 744,151 rows, 01:12–01:18Z): the four legacy passes cost
  2.605 s of SQL (Bhagavadgītā 1.341 s, Yogasūtra 0.633 s, Śatakatrayam
  0.631 s), the plans are the ones above, and the single pass returns the
  same 734, 195 and 309 verses — the 1,238 URLs of the live sitemap.

  One pass over the whole table still took 1.00–1.10 s, because every row of
  the live corpus carries a non-empty `link_id` and all 744,151 of them
  crossed into Python. The pass is therefore restricted to the configured
  compare sources, through an un-correlated `IN (SELECT …)` on `sources`: it
  is still exactly one scan, 30,366 rows cross instead, and the pass takes
  0.56 s — the first request after a start or a re-ingest, every later one
  for ten minutes is served from the memo.
