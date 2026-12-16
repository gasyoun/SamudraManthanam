"""Private, reversible SA/RU review export, NOT an RNC import contract.

Read-only on the source tree. Audit first, quarantine conflicting witnesses
on *both* sides of a collision, retain all offsets in the original Unicode.
Run with --help. No inferred rights, release state or sentence-level edges.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import unicodedata as ud
from collections import Counter
from functools import lru_cache
from importlib.metadata import version
from pathlib import Path

import regex

import nkrya_export as nx

BASE = Path(__file__).resolve().parent
MANIFEST = BASE / "manifest/corpus-manifest.json"
CYR = regex.compile(r"\p{Script=Cyrillic}")
LAT = regex.compile(r"\p{Script=Latin}")
WORD = regex.compile(r"[\p{L}][\p{L}\p{M}]*(?:[-‐‑][\p{L}][\p{L}\p{M}]*)*|\p{N}+|\S")
PLACEHOLDER = re.compile(
    r"^\s*\{\s*(?:no (?:rus|sanskrit) data|без перевода|n\.d\.?)\s*\}", re.IGNORECASE
)
HISTORIC = str.maketrans({"ѣ": "е", "і": "и", "ѳ": "ф", "ѵ": "и"})
OLD_ORTHOGRAPHY = re.compile(r"[ѣіѳѵ]", re.IGNORECASE)
DANDA = re.compile(r"[^।॥]+")
BAD_CHAR = "\ufffd"
CUE = re.compile(
    r"^(?:…|\.{3})\s*[^.!?:;]{1,40}\s+сказал[аои]?\s*[:.]?$", re.IGNORECASE
)


REFERENCE = re.compile(r"(?:БхГ|BhG)\s+\d+\.\d+(?:-\d+)?")
RU_END = re.compile(r'[.!?…]+[»"”’)\]]*(?=\s|$)')
SA_END = re.compile(r"॥(?:\s*\d+\s*॥)?|//(?:\s*[\d.]+\s*//)?|\|\|(?:\s*\d+\s*\|\|)?")
LITERAL = "Буквальный перевод:"
APPARATUS = {"bhagavadgita-burba", "bhagavadgita-prabhupada", "bhagavadgita-radha"}


def boundary_hints(text, pattern):
    """Punctuation candidates, never an asserted sentence or a parallel edge."""
    return [m.end() for m in pattern.finditer(text)]


def layer_hints(slug, source, side):
    """Anchor a layer only when print markup has one exact, unique witness."""
    text, raw = side["text"], source.get("html") or ""
    if text.count(LITERAL) == 1:
        start = text.index(LITERAL)
        side["literal_marker"] = [start, start + len(LITERAL)]
    if slug not in APPARATUS:
        return
    side["translation_candidate"] = None
    if slug == "bhagavadgita-radha":
        # Conservative: only witnessed optional stars / gloss / translation / commentary.
        parts = raw.split("<br>")
        if (
            len(parts) < 5
            or parts[0] not in ("", "*", "**")
            or not LAT.search(parts[1])
            or parts[3] != "<u>"
            or not parts[4].startswith("САРАРТХА")
        ):
            return
        candidate = parts[2]
    else:
        if raw.count("<b>") != 1 or not raw.rstrip().endswith("</b>"):
            return
        candidate = raw.rstrip().split("<b>")[1][:-4]
    candidate = candidate.strip()
    if (
        candidate
        and CYR.search(candidate)
        and "<" not in candidate
        and ">" not in candidate
        and text.count(candidate) == 1
    ):
        start = text.index(candidate)
        side["translation_candidate"] = [start, start + len(candidate)]


def boundaries(slug, source, block, counts):
    sa, ru = block["sa"], block["ru"]
    sa["reference_spans"] = [list(m.span()) for m in REFERENCE.finditer(sa["text"])]
    if sa["reference_spans"]:
        counts["sa_reference_blocks"] += 1
    sa["verse_end_hints"] = boundary_hints(sa["text"], SA_END)
    ru["sentence_end_hints"] = boundary_hints(ru["text"], RU_END)
    layer_hints(slug, source, ru)
    if "translation_candidate" in ru:
        counts["ru_apparatus_blocks"] += 1
        if ru["translation_candidate"]:
            counts["ru_apparatus_anchored"] += 1
    if "literal_marker" in ru:
        counts["ru_literal_variants"] += 1


def token_role(side, start, end):
    if any(a <= start and end <= b for a, b in side.get("reference_spans", ())):
        return "reference"
    if "literal_marker" in side:
        i, j = side["literal_marker"]
        return (
            "primary_candidate"
            if end <= i
            else "literal_candidate"
            if start >= j
            else "label"
        )
    if "translation_candidate" in side:
        witness = side["translation_candidate"]
        if not witness:
            return "unresolved_layer"
        return (
            "translation_candidate"
            if witness[0] <= start and end <= witness[1]
            else "apparatus_candidate"
        )
    return None


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(data):
    return hashlib.sha256(data).hexdigest()


def groups(path, counts):
    """Do not use a last-write-wins dict, including for non-adjacent rows."""
    by_group, ids = {}, set()
    with path.open(encoding="utf-8") as src:
        for line_no, line in enumerate(src, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            counts["records"] += 1
            if row.get("deleted"):
                counts["deleted"] += 1
                continue
            seg = row.get("seg") or ""
            if seg.startswith("comm"):
                counts["commentary"] += 1
            if seg not in ("sa", "ru"):
                continue
            g, sid = row.get("group"), row.get("id")
            if not g or not sid or not row.get("work") or row.get("lang") != seg:
                raise ValueError(
                    f"{path.name}:{line_no}: invalid record identity or language"
                )
            if sid in ids or seg in by_group.setdefault(g, {}):
                raise ValueError(f"{path.name}:{line_no}: duplicate id or (group,seg)")
            ids.add(sid)
            by_group[g][seg] = row
            counts["records_" + seg] += 1
    for g, sides in by_group.items():
        if any(not (x.get("text") or "").strip() for x in sides.values()):
            counts["empty_side"] += 1
        elif len(sides) == 1:
            counts["mono_" + next(iter(sides))] += 1
        else:
            sa, ru = sides["sa"], sides["ru"]
            if sa["work"] != ru["work"] or sa["id"] == ru["id"]:
                raise ValueError(f"{path.name}: inconsistent work or side IDs")
            counts["raw_pairs"] += 1
            yield g, sa, ru


def index_sources(entries, root):
    """Compare the original side IDs and texts, not normalized lookup forms."""
    owners, conflicts, stats = {}, set(), {}
    for entry in sorted(entries, key=lambda x: x["slug"]):
        slug = entry["slug"]
        if (
            slug in stats
            or Path(slug).name != slug
            or slug.endswith((".raw", ".sanskrit"))
        ):
            raise ValueError("duplicate or non-canonical slug: " + slug)
        spec = entry["canonical"]
        if spec["path"] != f"corpus_builder/jsonl/{slug}.jsonl":
            raise ValueError("unexpected source path: " + slug)
        path = root / (slug + ".jsonl")
        c = stats[slug] = Counter()
        actual = digest(path.read_bytes())
        if slug == "dic_mw" and path.stat().st_size < 256:
            # The optional dictionary may be an LFS pointer in a sparse clone.
            # Match both object ID and size, never skip a missing bitext file.
            pointer = (
                "version https://git-lfs.github.com/spec/v1\n"
                f"oid sha256:{spec['sha256']}\nsize {spec['bytes']}\n"
            )
            if path.read_text(encoding="utf-8") == pointer:
                c["dictionary_lfs_pointer_excluded"] += 1
                continue
        if spec["sha256"] != actual:
            raise ValueError("source differs from manifest: " + slug)
        for g, sa, ru in groups(path, c):
            key = digest(encode([[x["id"], x["text"]] for x in (sa, ru)]).encode())
            if g not in owners:
                owners[g] = (slug, key)
            elif owners[g][1] != key:
                conflicts.add(g)
        if c["records"] != spec["record_count"]:
            raise ValueError("record count differs from manifest: " + slug)
    return owners, conflicts, stats


def quarantine(sa, ru):
    """No translation is inferred from digits, ellipses or ingest sentinels."""
    if PLACEHOLDER.search(sa):
        return "sa_placeholder"
    if PLACEHOLDER.search(ru):
        return "ru_placeholder"
    if not LAT.search(sa):
        return "sa_no_latin"
    if not CYR.search(ru):
        return "ru_no_cyrillic"
    if BAD_CHAR in sa + ru:
        return "replacement_char"
    if CUE.fullmatch(ru.strip()):
        return "ru_cue_review"
    return None


def review_flags(sa, ru):
    s, r = sa["text"], ru["text"]
    if "-" in sa.get("passage", ""):
        yield "range"
    if len(re.findall(r"॥(?:\s*\d+\s*॥)?", s)) > 1:
        yield "multiple_verse_marks"
    if len(re.findall(r"[.!?…]+(?=\s|$)", r)) > 1:
        yield "multiple_ru_stops"
    if REFERENCE.search(s):
        yield "sa_cross_reference"
    if LITERAL in r:
        yield "ru_literal_variant"
    if CYR.search(s):
        yield "sa_cyrillic"
    if len(LAT.findall(r)) >= 10:
        yield "ru_latin_review"
    if not sa.get("slp1"):
        yield "sa_missing_slp1"
    for name, t in (("sa", s), ("ru", r)):
        if not ud.is_normalized("NFC", t):
            yield name + "_non_nfc"
        if "<" in t or ">" in t:
            yield name + "_angle_bracket"


def surface(row):
    # Keep the canonical side id verbatim: it need not equal group + '#' + seg.
    keys = (
        "id",
        "work",
        "passage",
        "lang",
        "script",
        "author",
        "seq",
        "chapter",
        "structure",
        "text",
        "slp1",
    )
    return {k: row[k] for k in keys if k in row}


def historic_key(surface_form, historical):
    key = ud.normalize("NFC", surface_form).lower().replace("‐", "-").replace("‑", "-")
    if historical or OLD_ORTHOGRAPHY.search(key):
        key = re.sub("ъ(?=-|$)", "", key.translate(HISTORIC))
    return key


def spans(side):
    """Offset units: zero-based half-open Python Unicode code points."""
    for m in WORD.finditer(side["text"]):
        t = {
            "id": f"{side['id']}@{m.start()}:{m.end()}",
            "span": list(m.span()),
            "surface": m.group(),
        }
        role = token_role(side, *m.span())
        if role:
            t["role"] = role
        yield t


class Russian:
    """Keep competing OpenCorpora analyses and W3 hypotheses in separate fields."""

    def __init__(self):
        from ru_annotate import RuAnnotator
        from ru_morph import _morph

        self.lex = RuAnnotator()
        self.stack_src = self.lex.stack_src
        self.morph = _morph()
        if not self.morph:
            raise RuntimeError("pymorphy3 is required for an annotated run")

        self.analyses = lru_cache(maxsize=32768)(self._analyses)

    def _analyses(self, key):
        parses = sorted(
            self.morph.parse(key), key=lambda p: (-p.score, p.normal_form, str(p.tag))
        )
        return [
            {
                "lemma": p.normal_form,
                "tag": str(p.tag),
                "score": p.score,
                "in_dictionary": p.is_known,
            }
            for p in parses
            if p.tag.POS
        ]

    def annotate(self, side, historical, counts):
        tokens = list(spans(side))
        for token in tokens:
            word = token["surface"]
            if not CYR.search(word):
                continue
            counts["ru_cyr_tokens"] += 1
            if LAT.search(word):
                counts["ru_mixed_script"] += 1
                token["status"] = "mixed_script_review"
                continue
            key = historic_key(word, historical)
            if key != word.lower():
                counts["ru_changed_lookup"] += 1
            token["lookup"] = key
            parses = token["opencorpora"] = self.analyses(key)
            if len(parses) > 1:
                counts["ru_multiple_analyses"] += 1
            if not parses:
                counts["ru_no_analysis"] += 1
            elif not any(p["in_dictionary"] for p in parses):
                counts["ru_predictions_only"] += 1
            # No forced NOUN and no borrowing case/number from another parse.
            # A dictionary hit is a candidate, not a resolved personal name.
            names = self.lex.ctx.reverse_index.get(key)
            if (
                names
                and len(key) > 1
                and (word[0].isupper() or not self.morph.word_is_known(key))
            ):
                token["w3_candidates"] = sorted(set(names))
                counts["ru_w3_candidates"] += 1
        side["tokens"] = tokens


def tight(s):
    return "".join(ud.normalize("NFC", s).split())


def annotate_sa(side, slug, dcs, counts):
    """Keep sandhied display tokens. DCS rows are linked at line, not word, scope."""
    import nkrya_annotate as na
    from dcs_conllu import map_upos

    side["tokens"] = list(spans(side))
    if not side.get("slp1"):
        # This is only a lookup key, never a corrected edition.
        side["slp1_generated"] = na.iast_to_slp1(ud.normalize("NFC", side["text"]))
    if not dcs or not dcs.available_for(slug):
        counts["sa_blocks_outside_dcs"] += 1
        side["morphology"] = "outside_loaded_dcs"
        return
    side["lines"] = []
    for chunk in DANDA.finditer(side["text"]):
        line = chunk.group().strip()
        if not na.norm_iast(line):
            continue
        start = chunk.start() + len(chunk.group()) - len(chunk.group().lstrip())
        end = start + len(line)
        ref = {"span": [start, end], "id": f"{side['id']}@line:{start}:{end}"}
        side["lines"].append(ref)
        counts["sa_lines"] += 1
        tier, sent, ambiguous = dcs.match(slug, line)
        ref["match"] = tier or "none"
        counts["sa_match_" + ref["match"]] += 1
        if sent is None:
            ref["status"] = "no_link"
            continue
        ref.update(dcs_id=sent.sent_id, chapter=sent.chapter, ambiguous=ambiguous)
        if ambiguous:
            counts["sa_ambiguous"] += 1
        if any(len(r) != 10 for r in sent.rows):
            ref["status"] = "review_only"
            continue
        reconstructed = nx._surface_join(sent.rows)
        if reconstructed != sent.text:
            counts["sa_dcs_reconstruction_mismatch"] += 1
        # 'exact' in W2 is a lossy, punctuation-stripping key. Require a
        # stricter independent equality before attaching a line as evidence.
        if (
            tier != "exact"
            or ambiguous
            or not sent.sent_id
            or reconstructed != sent.text
            or tight(sent.text) != tight(line)
        ):
            ref["status"] = "review_only"
            continue
        words = [r for r in sent.rows if r[0].isdigit()]
        if not words or any(
            not na.clean_dcs_lemma(r[2]) or r[3] in ("", "_") or map_upos(r[3])[1]
            for r in words
        ):
            ref["status"] = "review_only"
            continue
        ref["status"] = "linked_candidate"
        ref["dcs_text"] = sent.text
        # Keep original FEATS, MISC (incl. Unsandhied), DCS IDs and all
        # multiword-token ranges. No manufactured dependency tree.
        ref["dcs_rows"] = sent.rows
        counts["sa_linked_lines"] += 1
        counts["sa_linked_words"] += len(words)
    n = sum(x["status"] == "linked_candidate" for x in side["lines"])
    side["morphology"] = (
        "no_links"
        if not n
        else "full_candidate"
        if n == len(side["lines"])
        else "partial_candidate"
    )
    counts["sa_blocks_" + side["morphology"]] += 1


def metadata(slug):
    m = nx.load_meta(slug)
    b = m.get("nkrya") or {}
    sender = b.get("translator") or m.get("credit")
    if sender and sender.startswith("["):
        sender = None
    return {
        "title": b.get("headers_all") or m.get("title_ru"),
        "author": b.get("authors_all") or m.get("author_orig"),
        "translator_credit": sender,
        "created_hint": b.get("created") or m.get("composition_date_ce"),
        "translation_date": b.get("date_trans"),
        "printing_year": m.get("year"),
        "via": b.get("via_lang"),
        "sphere": b.get("sphere"),
        "edition": b.get("edition"),
        "rights_label": b.get("rights_class")
        or (m.get("rights") or "unknown").split()[0],
        "review_note": b.get("doubt"),
        "digital_source_pending": "TBD" in str(m.get("provenance", "")),
        "rights_verified_for_transfer": False,
    }


def build(entries, root, out, annotate=False, dcs=None):
    owners, conflicts, stats = index_sources(entries, root)
    total = Counter()
    lex = Russian() if annotate else None
    docs = {}
    ids = set()
    for e in entries:
        slug = e["slug"]
        if stats[slug]["raw_pairs"]:
            docs[slug] = dict(metadata(slug), source_sha256=e["canonical"]["sha256"])
    out = out.resolve()
    if out.is_relative_to(BASE.parents[1]):
        raise ValueError("Use a new private output directory outside the repository")
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    with (
        (out / "review.jsonl").open("w", encoding="utf-8", newline="\n") as review,
        gzip.GzipFile(
            str(out / "blocks.jsonl.gz"), "wb", compresslevel=2, mtime=0
        ) as records,
    ):
        for slug, doc in sorted(docs.items()):
            c = stats[slug]
            path = root / (slug + ".jsonl")
            if digest(path.read_bytes()) != doc["source_sha256"]:
                raise ValueError("source changed between passes: " + slug)
            year = str(doc["translation_date"] or doc["printing_year"])
            historical = bool(re.fullmatch(r"\d{4}", year)) and int(year) < 1918
            for g, sa, ru in groups(path, Counter()):
                if g in conflicts:
                    reason = "id_conflict"
                elif owners[g][0] != slug:
                    reason = "repeat"
                else:
                    reason = quarantine(sa["text"], ru["text"])
                if reason:
                    c["hold_" + reason] += 1
                    review.write(
                        encode({"source": slug, "group": g, "hold": reason}) + "\n"
                    )
                    continue
                for row in (sa, ru):
                    if row["id"] in ids:
                        raise ValueError("non-unique active side id: " + row["id"])
                    ids.add(row["id"])
                flags = list(review_flags(sa, ru))
                c.update("flag_" + f for f in flags)
                if flags:
                    c["flagged"] += 1
                    review.write(
                        encode({"source": slug, "group": g, "review": flags}) + "\n"
                    )
                block = {
                    "id": g,
                    "source": slug,
                    "unit": "block",
                    "review": flags,
                    "sa": surface(sa),
                    "ru": surface(ru),
                }
                boundaries(slug, ru, block, c)
                if annotate:
                    annotate_sa(block["sa"], slug, dcs, c)
                    lex.annotate(block["ru"], historical, c)
                records.write((encode(block) + "\n").encode())
                c["candidates"] += 1
    for c in stats.values():
        total.update(c)
    n_held = sum(v for k, v in total.items() if k.startswith("hold_"))
    if total["raw_pairs"] != n_held + total["candidates"]:
        raise ValueError("inventory does not balance")
    audit = {
        "profile": "local-review-v1",
        "approved_for_transfer": False,
        "scope": len(entries),
        "raw_sources": len(docs),
        "distinct_group_ids": len(owners),
        "conflicting_group_ids": len(conflicts),
        "candidate_sources": sum(c["candidates"] > 0 for c in stats.values()),
        "counts": dict(total),
        "by_source": stats,
        "metadata": docs,
    }
    if annotate:
        audit["ru_tagger"] = lex.stack_src
        audit["versions"] = {
            p: version(p)
            for p in (
                "pymorphy3",
                "pymorphy3-dicts-ru",
                "regex",
                "indic-transliteration",
            )
        }
        if dcs:
            audit["dcs_credit"] = (
                "O. Hellwig, Digital Corpus of Sanskrit, CC BY 4.0; "
                "https://github.com/gasyoun/dcs-conllu; selected lines, "
                "linked to our surfaces, original rows retained"
            )
            audit["dcs_chapter_hashes"] = {
                Path(path).name: digest(Path(path).read_bytes())
                for slug in docs
                for path in dcs._files_for(slug, dcs.dcs_dir)
            }
    # Completion marker is always written last. Partial runs have no report.
    (out / "audit.json").write_text(
        json.dumps(audit, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return audit


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--out", required=True, type=Path, help="NEW private directory outside checkout"
    )
    p.add_argument(
        "--showcase", action="store_true", help="restrict to the 24 showcase editions"
    )
    p.add_argument(
        "--annotate", action="store_true", help="add RU analyses and SA spans"
    )
    p.add_argument(
        "--dcs-conllu-dir",
        type=Path,
        help="DCS files/ directory for the four pilot books",
    )
    args = p.parse_args(argv)
    bundle = json.loads(MANIFEST.read_text(encoding="utf-8"))
    body = (
        json.dumps(bundle["bundle"], sort_keys=True, indent=2, ensure_ascii=False)
        + "\n"
    )
    if "sha256:" + digest(body.encode()) != bundle["content_hash"]:
        p.error("manifest integrity check failed")
    entries = bundle["bundle"]["sources"]
    if args.showcase:
        entries = [e for e in entries if e["slug"] in nx.SHOWCASE_SOURCES]
        if {e["slug"] for e in entries} != set(nx.SHOWCASE_SOURCES):
            p.error("showcase sources missing from manifest")
    dcs = None
    if args.dcs_conllu_dir:
        from dcs_conllu import DcsConllu

        dcs = DcsConllu(str(args.dcs_conllu_dir))
        if not args.annotate or not dcs.available:
            p.error(
                "DCS requires --annotate and a files/ directory with pilot chapters"
            )
    report = build(entries, BASE / "jsonl", args.out, args.annotate, dcs)
    print(
        encode(
            {
                k: report[k]
                for k in (
                    "raw_sources",
                    "candidate_sources",
                    "counts",
                    "distinct_group_ids",
                    "conflicting_group_ids",
                    "approved_for_transfer",
                )
            }
        )
    )


if __name__ == "__main__":
    main()
