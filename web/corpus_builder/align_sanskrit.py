#!/usr/bin/env python3
"""Attach GRETIL-style Sanskrit onto Ignatjev Russian on SKANDHA.CHAPTER.VERSE.

H534 Phase 2. Source-agnostic verse aligner: it joins a Sanskrit canonical
JSONL (keyed by ``skandha,chapter.verse`` — e.g. produced from GRETIL's
``DbhP_1,6.6`` markers or any edition converted to that key) onto the Russian
JSONL from ``ignatjev_pdf_to_canonical.py``, under the shared ``group`` key,
and emits an aligned JSONL plus an alignment report.

Per ALIGNMENT_SPEC, the alignable unit is the verse group. This joiner is a
**markup/key join, not a statistical aligner**: it pairs ``#sa`` and ``#ru``
only when their ``SKANDHA.CHAPTER.VERSE`` passage ids match. Where the Russian
verse boundaries or numbering diverge from the Sanskrit edition (the known
DBhP risk — the Devigita `dg_1.1 = dbhp_7,31.1` offset), the verse stays
**Russian-only** (cardinality ``0:1``, the sanctioned fallback) and the
mismatch is itemised in the report for human review — never silently dropped
or fabricated. Exact matching passage keys may still join semantically unrelated
verses. The additive semantic_review report keeps all such pairs unverified and
records pinned known mismatch HOLDs without modifying alignment rows.

Reality note (H534): as of ingestion the **full DBhP Sanskrit does not exist
on GRETIL** — only the Devigita fragment (skandha 7, adhy. 31–40,
``dbhp_dgu.htm``). With no Sanskrit input for a skandha, every verse is emitted
Russian-only and the report records 100% ``ru_only`` — which is correct, not a
failure. See the handoff's "GRETIL edition vs Ignatjev's source" open question.

Usage:
    python web/corpus_builder/align_sanskrit.py \
        --ru web/corpus_builder/jsonl/devibhagavata-purana_s1.raw.jsonl \
        [--sa web/corpus_builder/jsonl/dbhp_sanskrit.jsonl] \
        --out web/corpus_builder/jsonl/devibhagavata-purana_s1.aligned.jsonl \
        --report web/corpus_builder/jsonl/devibhagavata-purana_s1.alignment.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path

import sys
SEMANTIC_HOLDS = Path(__file__).with_name("alignment_semantic_holds.json")


def load_jsonl(path: Path) -> list[dict]:
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def _passage_key(rec: dict) -> str:
    """Normalise a passage id to a comparable SKANDHA.CHAPTER.VERSE key.

    Zero-padding is stripped so a Sanskrit ``1.6.6`` matches a Russian
    ``1.006.006``. Ranges collapse to their first verse for the join.
    """
    p = rec.get("passage", "")
    parts = re.split(r"[.,]", p)
    norm = []
    for tok in parts[:3]:
        first = re.split(r"[-–]", tok)[0]
        norm.append(str(int(first)) if first.isdigit() else first)
    return ".".join(norm)


def _text_sha256(rec: dict) -> str:
    return hashlib.sha256(rec["text"].encode("utf-8")).hexdigest()


def _valid_digest(value, length: int) -> bool:
    """Reject absent, malformed and degenerate single-character hex digests."""
    return (isinstance(value, str) and len(value) == length
            and re.fullmatch(r"[0-9a-f]+", value) is not None
            and len(set(value)) > 1)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate review-register key")
        result[key] = value
    return result


def _load_semantic_holds(path: Path) -> tuple[list[dict], str]:
    """A missing/malformed negative-review register is HOLD, never clearance."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
        if (type(data) is not dict or set(data) != {"schema_version", "holds"}
                or type(data.get("schema_version")) is not int or data["schema_version"] != 1):
            return [], "HOLD_INVALID"
        rows = data.get("holds")
        if type(rows) is not list:
            return [], "HOLD_INVALID"
        seen = set()
        for row in rows:
            required = {"work", "group", "sa_id", "ru_id", "sa_text_sha256",
                        "ru_text_sha256", "sa_source_key", "review_source_pin", "reason"}
            if type(row) is not dict or set(row) != required:
                return [], "HOLD_INVALID"
            if not all(isinstance(v, str) and v for v in row.values()):
                return [], "HOLD_INVALID"
            if not row["group"].startswith(row["work"] + ":"):
                return [], "HOLD_INVALID"
            if not (row["sa_id"].startswith(row["work"] + ":")
                    and row["sa_id"].endswith("#sa")
                    and row["ru_id"].startswith(row["work"] + ":")
                    and row["ru_id"].endswith("#ru")):
                return [], "HOLD_INVALID"
            if any(not _valid_digest(row[k], 64)
                   for k in ("sa_text_sha256", "ru_text_sha256")):
                return [], "HOLD_INVALID"
            if not _valid_digest(row["review_source_pin"], 40):
                return [], "HOLD_INVALID"
            if row["reason"] != "semantic_mismatch" or row["group"] in seen:
                return [], "HOLD_INVALID"
            seen.add(row["group"])
        return rows, "LOADED"
    except OSError:
        return [], "HOLD_UNAVAILABLE"
    except (ValueError, TypeError):
        return [], "HOLD_INVALID"


def semantic_review(aligned: list[dict], holds: list[dict], register_status: str,
                    *, ru_rows: int, sa_rows: int, sa_keys: int,
                    matched_ru_rows: int, matched_sa_keys: int,
                    works: set[str], verified_source_pin: str | None = None) -> dict:
    """Separate key candidates from semantic proof; no re-pairing or text output.

    The register consists only of independently identified *negative* reviews.
    Changed/absent entries remain HOLD until reviewed, not implicitly fixed.
    The remainder are unverified, even with exact equal passage keys.

    The historical review pin is not a current input receipt. Only a caller
    with independently checked input provenance may supply verified_source_pin;
    this offline join cannot establish a Git revision by inspecting passage
    bytes. No default or register value can supply it. The CLI leaves it unset.
    """
    if verified_source_pin is None:
        provenance = "HOLD_UNVERIFIED_SOURCE_PIN"
    elif not _valid_digest(verified_source_pin, 40):
        provenance = "HOLD_INVALID_VERIFIED_PIN"
    else:
        provenance = "CALLER_VERIFIED_PIN"
    current_pin = verified_source_pin if provenance == "CALLER_VERIFIED_PIN" else None
    by_group = defaultdict(list)
    for rec in aligned:
        if rec.get("seg") in ("sa", "ru"):
            by_group[rec["group"]].append(rec)
    candidates = {
        g for g, records in by_group.items()
        if {r["seg"] for r in records} == {"sa", "ru"}
    }
    reviews = []
    for h in holds:
        if h["work"] not in works:
            continue
        recs = by_group.get(h["group"], [])
        sa = [r for r in recs if r["seg"] == "sa"]
        ru = [r for r in recs if r["seg"] == "ru"]
        exact = (len(sa) == len(ru) == 1
                 and sa[0].get("id") == h["sa_id"] and ru[0].get("id") == h["ru_id"]
                 and sa[0].get("sa_source_key") == h["sa_source_key"]
                 and isinstance(sa[0].get("text"), str)
                 and isinstance(ru[0].get("text"), str)
                 and _text_sha256(sa[0]) == h["sa_text_sha256"]
                 and _text_sha256(ru[0]) == h["ru_text_sha256"])
        pin_comparison = provenance
        if current_pin is not None:
            pin_comparison = ("MATCHED_REVIEW_PIN" if current_pin == h["review_source_pin"]
                              else "HOLD_SOURCE_PIN_MISMATCH")
        current_negative = exact and pin_comparison == "MATCHED_REVIEW_PIN"
        reviews.append({
            "group": h["group"],
            "status": "HOLD_KNOWN_MISMATCH" if current_negative else "HOLD_STALE_OR_MISSING",
            "historical_target_matches": exact,
            "review_source_pin": h["review_source_pin"],
            "review_pin_comparison": pin_comparison,
            "reason": h["reason"],
        })
    return {
        "register_status": register_status,
        "current_verified_source_pin": current_pin,
        "current_source_pin_status": provenance,
        "alignment_kind": "key_candidates_not_semantic_proof",
        "ru_input_rows": ru_rows,
        "sa_input_rows": sa_rows,
        "sa_unique_passage_keys": sa_keys,
        "key_matched_ru_rows": matched_ru_rows,
        "key_matched_sa_keys": matched_sa_keys,
        "key_candidate_groups": len(candidates),
        "known_mismatch_groups": sum(r["status"] == "HOLD_KNOWN_MISMATCH"
                                     for r in reviews),
        "stale_or_missing_hold_entries": sum(r["status"] == "HOLD_STALE_OR_MISSING"
                                            for r in reviews),
        "unverified_key_candidate_groups": len(candidates),
        "semantic_verified_groups_by_this_join": 0,
        "holds": reviews,
    }


def align(ru_recs: list[dict], sa_recs: list[dict], *,
          semantic_holds_path: Path = SEMANTIC_HOLDS,
          verified_source_pin: str | None = None):
    """Return (aligned_records, report).

    aligned_records preserves the RU records verbatim and inserts any matched
    SA record into the same group (its ``group`` rewritten to the RU group so
    the emitter renders them together).
    """
    sa_by_key: dict[str, dict] = {}
    for r in sa_recs:
        if r.get("seg") in (None, "sa"):
            sa_by_key.setdefault(_passage_key(r), r)

    ru_groups: dict[str, list[dict]] = defaultdict(list)
    for r in ru_recs:
        ru_groups[r["group"]].append(r)

    report = {
        "ru_verses": sum(1 for r in ru_recs if r.get("seg") == "ru"),
        "sa_verses": len(sa_by_key),
        "matched": 0, "ru_only": 0, "sa_orphan": 0,
        "by_chapter": defaultdict(lambda: {"matched": 0, "ru_only": 0}),
        "sa_orphans": [],
    }

    aligned: list[dict] = []
    matched_keys: set[str] = set()
    for r in ru_recs:
        aligned.append(r)
        if r.get("seg") != "ru":
            continue
        key = _passage_key(r)
        ch = f"{r.get('skandha','?')}.{r.get('chapter','?')}"
        sa = sa_by_key.get(key)
        if sa:
            matched_keys.add(key)
            sa_rec = dict(sa)
            sa_rec["group"] = r["group"]
            sa_rec["passage"] = r["passage"]
            sa_rec["seg"] = "sa"
            sa_rec["seq"] = r.get("seq", 0) - 0.5  # sort before the ru pane
            aligned.append(sa_rec)
            report["matched"] += 1
            report["by_chapter"][ch]["matched"] += 1
        else:
            report["ru_only"] += 1
            report["by_chapter"][ch]["ru_only"] += 1

    for key, sa in sa_by_key.items():
        if key not in matched_keys:
            report["sa_orphan"] += 1
            if len(report["sa_orphans"]) < 50:
                report["sa_orphans"].append(key)

    aligned.sort(key=lambda r: (r.get("seq", 0)))
    report["by_chapter"] = dict(report["by_chapter"])
    holds, register_status = _load_semantic_holds(semantic_holds_path)
    report["semantic_review"] = semantic_review(
        aligned, holds, register_status,
        ru_rows=report["ru_verses"],
        sa_rows=sum(1 for r in sa_recs if r.get("seg") in (None, "sa")),
        sa_keys=report["sa_verses"], matched_ru_rows=report["matched"],
        matched_sa_keys=len(matched_keys),
        works={r["work"] for r in ru_recs + sa_recs if "work" in r},
        verified_source_pin=verified_source_pin,
    )
    return aligned, report


def main() -> None:
    # Configure terminal encoding only when invoked, not on library import.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--ru", required=True)
    ap.add_argument("--sa", help="optional Sanskrit JSONL keyed skandha,ch.verse")
    ap.add_argument("--out", required=True)
    ap.add_argument("--report", required=True)
    args = ap.parse_args()

    ru = load_jsonl(Path(args.ru))
    sa = load_jsonl(Path(args.sa)) if args.sa else []
    aligned, report = align(ru, sa)

    with open(args.out, "w", encoding="utf-8") as f:
        for rec in aligned:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    with open(args.report, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    pct = (100 * report["matched"] / report["ru_verses"]
           if report["ru_verses"] else 0)
    print(f"aligned: {report['matched']} matched, {report['ru_only']} ru-only, "
          f"{report['sa_orphan']} sa-orphan  ({pct:.1f}% RU key coverage; semantic verification separate)")
    if not sa:
        print("  (no Sanskrit input — all verses Russian-only, the sanctioned "
              "fallback; see align_sanskrit.py docstring)")


if __name__ == "__main__":
    main()
