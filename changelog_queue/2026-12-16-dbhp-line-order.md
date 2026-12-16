- **2026-12-16 — devibhagavata-purana ordinals renumbered; ingest refuses duplicate ordinals**

  `web/corpus_builder/jsonl/devibhagavata-purana.jsonl` is the concatenation of
  the 12 per-skandha parses, each of which restarts its own `seq` counter, so
  the combined source carried 11 restarts and 30 769 duplicated `line_num`
  values (5 837 distinct values repeated, range 0.5–3609). `line_num` is the
  reader anchor (`id="L{line_num}"`), the legacy ordinal half of a canonical
  reference and the display-order key, so the reader page for that work
  interleaved its skandhas and the anchors collided. Renumbered by continuing
  each block half a step after the previous block's maximum: 35 194 records
  shifted, 2 790 unchanged, every other field byte-identical (ids and record
  order untouched), and the sequence is now strictly increasing with steps of
  0.5–1.0.

  `web/ingest/ingest.py` `_validate_jsonl_ingest` now refuses a corpus that has
  duplicate `(source_id, line_num)` rows, naming the offenders, so a future
  concatenation cannot ship a scrambled work silently. Covered by
  `web/tests/test_ingest_line_order.py`.

  End-to-end proof: a full local ingest of the 231-source corpus from the
  checked-in JSONL produced 715 564 rows, and
  `web/scripts/verify_display_order.py` reports `OK — rowid order is display
  order` (0 violations), where the production corpus of 744 151 rows has 11.

  The pinned manifest `web/corpus_builder/manifest/corpus-manifest.json`
  (content_hash `sha256:8cf41b…`) was regenerated with
  `corpus_manifest.py build --bundle-version 2026.11` and self-verifies
  (rebuild → identical), keeping the corpus-gate pin honest.

  Still to do on production: the OPS corpus-publish ladder, then
  `verify_display_order.py --db /opt/samudra/db/corpus.db --write` to record
  the verdict and enable the `/api/search` rowid fast path.
