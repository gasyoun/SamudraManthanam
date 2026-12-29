- **2026-12-29 — H9426: 2,349 dictionary sitemap locs differed from the canonical of the page they point to; the dictionary canonical now quotes the path the way the sitemap does**

  `/sitemap-dict/{code}.xml` percent-encodes every path (`quote(slug,
  safe="")`, so a space is `%20`) while the dictionary layer built its
  canonical and `og:url` from `request.url.path`, which uvicorn hands over
  decoded — a raw space. On production 2,349 shard locs (1,418 of them in
  Frish, whose headwords carry spaces and dots: `A abl.`, `AGawwya
  hfdayam`) pointed at a page whose canonical read `/slovari/frish/a abl.`.
  Crawlers normalise the difference, but a sitemap loc must equal the page
  canonical. `_ctx` in `web/app/routers/dict.py` now quotes the path with
  the sitemap's rule (`quote(path, safe="/")`), and the one-entry lookup
  redirect quotes the slug the same way. The sitemap side is unchanged.

  `web/scripts/sitemap_canonical_check.py` (new, stdlib, read-only) reads
  every shard loc from `/sitemap.xml`, fetches each page and compares the
  `<link rel="canonical">` with the loc: always every percent-encoded loc,
  plus a seeded sample of the plain ones with `--limit N`; exit 0 only on
  zero mismatches. Before the deploy it reports the 2,349 mismatches on
  production. A regression test in `web/tests/test_seo_baseline.py` builds
  a shard for an entry with a space, asks for the loc exactly and asserts
  the canonical equals it; it fails pre-fix with `/slovari/frish/a abl.`.
  The templates still spell letter links raw in `href`; that alignment is
  not part of this pass. No `web/corpus_builder/jsonl` file and no
  `corpus_db` was changed.
