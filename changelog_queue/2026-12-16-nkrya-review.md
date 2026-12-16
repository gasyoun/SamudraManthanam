- **2026-12-16 — parallel corpus review export and out-of-scope handling**

  Added a manifest-based, private preflight for parallel blocks and a separate
  integrity check. The optional annotation preserves competing Russian parses,
  Sanskrit surface offsets and strictly matched DCS lines. Legacy preview XML
  now labels blocks instead of claiming sentence-level 1:1 alignment. The
  preview skips raw intermediates, handles non-pilot books with `--conllu`
  and records the actual Russian tagger verdict. No corpus data shipped.
