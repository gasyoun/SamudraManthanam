# Parallel corpus review export

_Created: 16-12-2026 · Last updated: 16-12-2026_

This is a **local preflight**, not the Russian National Corpus (RNC) importer.
The [official parallel corpus description](https://ruscorpora.ru/corpus/para-hin)
describes sentence alignment, alternative translations, searchable morphology
and metadata. It does not specify the interchange schema for Sanskrit.
[Search filters](https://github.com/ruscorpora/public-api/blob/main/docs/about-api/search/subcorpus.md)
are not a submission API. Public acceptance is not inferred from successful checks.

## Run from the repository root

Use the project Python environment (`web/requirements.txt`) and a private,
new output directory **outside the checkout**. Never commit the generated
text, dictionaries, annotations, review queue or reports.

```sh
# Private block-level inventory. Omit --showcase for the full pinned manifest.
python web/corpus_builder/nkrya_stage.py --showcase --out ../private-inventory
python web/corpus_builder/nkrya_check_stage.py ../private-inventory

# Add reversible bilingual analysis. Without DCS, omit --dcs-conllu-dir:
# preserve Sanskrit tokens and explicitly report the missing morphology.
python web/corpus_builder/nkrya_stage.py --annotate \
  --dcs-conllu-dir ../dcs-conllu/files --out ../private-analysis
python web/corpus_builder/nkrya_check_stage.py ../private-analysis
```

See [dcs_conllu.py](dcs_conllu.py) for the sparse clone pattern.
The DCS snapshot used in development was
[460f683](https://github.com/gasyoun/dcs-conllu/tree/460f6830f6c4da16c2d57dddb0006bb06751c318)
(Oliver Hellwig, Digital Corpus of Sanskrit, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)).
The audit stores per-chapter hashes and the actual Russian model stack.
Annotating also requires the existing W3 resources under
`nkrya-parallel/diplom-rubanova/`. No outbound requests are made by the staging scripts.

## Files and invariants

- `audit.json` is written last. It records inventory, metadata and review
  counters, not accuracy. A run without it is incomplete. The stage never
  sets `approved_for_transfer` or `rights_verified_for_transfer` to true.
  Edition year and translation date are distinct; zero and negative dates
  remain hints, not calendar decisions.
- `review.jsonl` records held occurrences or review signals by source and
  canonical group ID. Missing sides and explicitly empty sides are separate
  counters in the audit. One-sided material is not destroyed. Only nonempty
  active SA/RU pairs enter the balance: raw = candidates + held occurrences.
- `blocks.jsonl.gz` contains private **candidates**, not cleared data.
  A block may span multiple verses and sentences. `verse_end_hints` and
  `sentence_end_hints` are punctuation offsets only, not parallel links.
  Keep the source work, both IDs, group ID, passage and source digest. IDs
  based on offsets are stable only for that exact revision. All offsets use
  Unicode code points, zero-based, end-exclusive; do not index UTF-8 bytes or
  normalize before slicing. A citation label is not a speaker or author name.
- The manifest and source hashes are checked before staging. An unmaterialized
  `dic_mw` LFS pointer can be skipped only if it names the declared dictionary
  object and size. Duplicate IDs inside a source fail closed. Across sources,
  repeated pairs with the same group, side IDs and text retain one witness by
  sorted slug; incompatible pairs sharing a group are all held. This does
  **not** catch different group IDs describing overlapping passages. Compare
  editions, translation rights and sequence manually before selecting a witness.
- Textless stand-ins, wrong-script-only strings and replacement characters are
  held; mixed scripts, multiple stops and range markers prompt review. Signals
  overlap. Even a block without signals can have wrong boundaries or a wrong
  translation. A missing IAST-side Latin letter is a hold in this profile, not
  a rejection of Devanagari in general.

## Annotation limits

**Sanskrit:** surface tokens are not claimed to be words after sandhi.
The optional DCS attachment is line-level, only in the four pilot books.
It requires a unique exact W2 key, equality after NFC and whitespace removal,
reconstructible DCS text and usable lemmas and tags. Retain original ten-column
rows, multiword ranges, DCS-specific features, identifiers and chapter path.
This does not certify the readings, the dependency tree, or even the edition.
Approximate or ambiguous matches remain proposals only. `slp1_generated` is
a separate lookup key where the original is missing. Cross-reference spans
are labeled, never deleted.

**Russian:** preserve surface, punctuation, old spelling and competing
OpenCorpora parses. A separate historical lookup key applies limited substitutions;
it is not a modernization of the edition. W3 candidates never overwrite ordinary
analyses. Mixed scripts prompt review. Scores are not calibrated probabilities
of contextual correctness. A literal-translation marker separates alternatives;
for three known editions with interlinear material, only a uniquely witnessed
substring is proposed as translation. `null` means unresolved. Do not concatenate
the apparatus with the translation in the search layer. No automatic semantic
tags or RNC tag conversions are asserted.

The existing `nkrya_export.py` remains a **legacy preview** of XML, TMX, TSV
and optional morphology, not a projection of the review queue. It can include
placeholders and duplicates. XML now identifies a block instead of asserting
one sentence on each side; `--all-ru` ignores raw intermediates. Out-of-scope
DCS books generate zero linked sentences instead of crashing. The legacy
Russian TSV still reports a single best parse. Use staging for alternatives.

## Review before handoff

1. Select an edition and document both text rights, annotation attribution,
   any intermediary translation and permission for the intended access mode.
2. Inspect split/merge, omissions, speaker lines and commentary against the
   edition. Approve explicit links between arrays of SA and RU spans; never
   infer 1:1 from equal counts.
3. Review rare names and homographs independently of the automatic dictionary.
   For Sanskrit compare surface, compound members, unsandhied forms and lemmas.
4. Agree script, tag sets, metadata, date intervals, and a sample import with
   the curators. Only then implement and revalidate the requested adapter.

## Account for every source occurrence

```sh
python web/corpus_builder/nkrya_ledger.py ../private-ledger
python web/corpus_builder/nkrya_ledger.py --verify ../private-ledger
```

This is a **separate** full-manifest index, not a second candidate export.
`occurrences.jsonl.gz` has one record per active, nonempty source pair, even
when the pair is unsuitable for export. It contains no text. Keep the index
private with its immutable source files. The complete key is (source slug,
group), checked against the source digest. Both original side IDs and text
digests are recorded. To recover a witness, use its own source and IDs;
do not copy metadata from an alias target. `ledger.json` contains counters.
Verification replays the manifest and checks every record and the summary.

- Add the mutually exclusive `routes`, not every count in the report.
  `alias_of` points to an identical pair of IDs and texts, which **can itself
  be a gap**. `issue` is a surface check regardless of route; replacement
  character counts also survive overlapping issues. A short speaker cue
  after an ellipsis is flagged for review, not treated as a full translation.
- A repeated key with different witnesses keeps all versions. Unknown
  conflicts stay unresolved. In Somadeva books 1–10 the [sentence
  index](somadeva_lingtrain_to_canonical.py) and the [verse
  index](somadeva_gretil_to_canonical.py) use different units. Do not join
  by the printed numbers. Distinct layer names require both the expected
  filename and consistent structures on the two sides.
- A presentation match permits only a final full stop, slash separators
  and spacing differences in Sanskrit; Russian must be identical. A
  reciprocal `match_hint` is set only for a single witness per layer in
  the same book and wave. It can point to a **different** group number.
  These hints overlap the routes. They are not automatically coalesced,
  counted as independent translations or promoted to reviewed alignments.
- Neither command changes the source files or grants transfer rights.
