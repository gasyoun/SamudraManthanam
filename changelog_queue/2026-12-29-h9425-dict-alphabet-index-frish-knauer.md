- **2026-12-29 — H9425: the alphabet index of Frish and Knauer served 0 letter pages; `bucket_of` strips the slash-wrapping and matches the longest letter first**

  `web/scripts/seo_live_probe.sh` reported `letter_pages=0` for
  `/sitemap-dict/frish.xml` and `/sitemap-dict/knauer.xml` while Kochergina
  had 36, Kossovich 6 and Smirnov 45. Both dictionaries store every headword
  slash-wrapped (`/deva/`, `/a-/ /an-/`), and `bucket_of` keyed off the raw
  cell: all 8,156 Frish and 3,271 Knauer entries fell into one `/` bucket,
  which is not a letter, so no letter page was submitted and the dictionary
  page linked a `/a//` URL that resolves to nothing. Knauer's cause was
  unverified until this pass; it is the same one, measured on the tracked
  jsonl (3,271 of 3,271 cells start with `/`).

  The bucket key is now the cell with the slashes removed, in NFC and
  lower-case (`_sort_headword`): `Īdṛkṣa` buckets with `ī`, `/a-/ /an-/`
  with `a`. The same loop tried `k` before `kh` and `a` before `ai`, so none
  of the two-letter letters of the varṇamālā (`kh` … `bh`, `ai`, `au`) was
  ever reached in any dictionary — only `kṣ` and `jñ`, which it tried first —
  and every aspirate shared its page with the unaspirated stop. Buckets are
  now tried longest first (`kṣ`, `jñ`, `ai`, `au`, `kh`, … before the single
  letters), which is what the varṇamālā ordering in `ALPHABET_ORDER` already
  assumed.

  Letter pages per shard, computed on the tracked jsonl with the production
  parser: Frish 0 → 39, Knauer 0 → 40, Kochergina 36 → 48, Kossovich 6 →
  10, Smirnov 45 → 54. Every headword page stays submitted — a shard is
  `1 + letters + distinct slugs`, so Frish goes from 7,975 to 8,014 URLs
  and Knauer from 3,236 to 3,276, both far under the 50,000 cap that would
  de-list headword pages. Knauer's 24 hyphen-led suffix headwords (`-akṣa`)
  keep a bucket of their own that is not a letter and is not submitted; its
  headword pages are. Two Frish cells carry a Cyrillic `р` in the IAST
  column — mojibake the H7790 repair left flagged and this pass does not
  touch — so Frish has a two-entry `р` letter page.

  The live probe now fails on any shard with 0 letter pages and fetches
  every letter page the Frish and Knauer shards submit: each must answer
  200, declare a canonical and not be noindex. Before the deploy the probe
  reads `FAIL shard frish carries 0 letter pages` and the same for knauer.
  The letter-page order within a bucket is the plain code-point order of
  the normalised headword, not a varṇamālā collation of the whole word; the
  templates spell the letter raw in `href` where the sitemap percent-encodes
  it (H9426 owns that alignment). No `web/corpus_builder/jsonl` file and no
  `corpus_db` was changed.
