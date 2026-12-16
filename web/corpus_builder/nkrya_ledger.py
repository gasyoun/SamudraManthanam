"""Offline, text-free index of every nonempty SA/RU block occurrence.

Not an import file. IDs are preserved verbatim; fetch a witness by its source
digest and both side IDs, not by group ID alone. Cross-layer hints do not merge records.
"""

import argparse
import gzip
import json
import re
from collections import Counter, defaultdict
from itertools import zip_longest
from pathlib import Path

import nkrya_stage as st

VERSE_NUMBER = re.compile(r"[\s.…॥\d]+")
KSS = "kathasaritsagara"


def surface_issue(sa, ru):
    """A single routing reason, also evaluated on aliases and conflicts."""
    reason = st.quarantine(sa, ru)
    a, b = sa.strip(), ru.strip()
    if reason == "ru_no_cyrillic":
        if b == "…":
            return "ru_single_ellipsis"
        if not any(c.isalpha() for c in b):
            return "ru_no_letters"
        return "ru_latin_no_cyrillic" if st.LAT.search(b) else reason
    if reason == "sa_no_latin":
        if a == "_":
            return "sa_underscore"
        if VERSE_NUMBER.fullmatch(a):
            return "sa_marks_or_number"
    return reason


def _presentation_key(text):
    # The prose exporter drops verse separators and adds a final stop.
    # Do not erase internal punctuation, sandhi, casing or word boundaries.
    return " ".join(text.strip().removesuffix(".").replace("/", " ").split())


def _layer(slug, group, sa, ru):
    if not group.startswith(KSS + ":") or sa["work"] != KSS or ru["work"] != KSS:
        return None
    if not sa.get("structure") or sa["structure"] != ru.get("structure"):
        return None
    book = group.split(":", 1)[1].split(".", 1)[0]
    if book not in {str(i) for i in range(1, 11)}:
        return None
    if slug == KSS and sa["structure"] == "prose":
        return "sentence"
    if slug == KSS + "-" + book and sa["structure"] == "verse":
        return "verse"
    return None


def _collision(witnesses):
    """Document two index spaces, never infer a second independent translation."""
    if len(witnesses) != 2 or {w["layer"] for w in witnesses} != {"sentence", "verse"}:
        return "unresolved_id"
    a, b = witnesses
    if (
        not a["issue"]
        and not b["issue"]
        and a["ids"] == b["ids"]
        and a["ru_digest"] == b["ru_digest"]
        and a["presentation_digest"] == b["presentation_digest"]
    ):
        return "presentation_match"
    return "different_coordinates"


def _links(entries, root):
    """Unique presentation matches within a single book and wave, not a collation."""
    scoped = defaultdict(list)
    for entry in entries:
        slug = entry["slug"]
        if slug != KSS and not slug.startswith(KSS + "-"):
            continue
        path = root / (slug + ".jsonl")
        if st.digest(path.read_bytes()) != entry["canonical"]["sha256"]:
            raise ValueError("source changed before matching")
        for group, sa, ru in st.groups(path, Counter()):
            layer = _layer(slug, group, sa, ru)
            if layer is None or surface_issue(sa["text"], ru["text"]):
                continue
            coords = group.split(":", 1)[1].split(".")
            if len(coords) != 3 or not coords[1].isdigit():
                continue
            key = (*coords[:2], _presentation_key(sa["text"]), ru["text"])
            scoped[key].append((layer, slug, group))
    result = {}
    for members in scoped.values():
        if len(members) != 2 or {m[0] for m in members} != {"verse", "sentence"}:
            continue
        a, b = [tuple(m[1:]) for m in members]
        result[a], result[b] = b, a
    return result


def stream(entries, root):
    owners, conflicts, stats = st.index_sources(entries, root)
    links = _links(entries, root)
    versions = defaultdict(list)
    emitted = 0
    for entry in sorted(entries, key=lambda item: item["slug"]):
        slug = entry["slug"]
        if not stats[slug]["raw_pairs"]:
            continue
        path = root / (slug + ".jsonl")
        sha = entry["canonical"]["sha256"]
        if st.digest(path.read_bytes()) != sha:
            raise ValueError("source changed before indexing")
        for group, sa, ru in st.groups(path, Counter()):
            a, b = sa["text"], ru["text"]
            issue = surface_issue(a, b)
            emitted += 1
            row = {
                "source": slug,
                "source_sha256": sha,
                "group": group,
                "ids": [sa["id"], ru["id"]],
                "sa_digest": st.digest(a.encode()),
                "ru_digest": st.digest(b.encode()),
                "issue": issue,
                "replacement_counts": [a.count(st.BAD_CHAR), b.count(st.BAD_CHAR)],
                "layer": _layer(slug, group, sa, ru),
            }
            if (slug, group) in links:
                row["match_hint"] = links[(slug, group)]
            if group in conflicts:
                row["presentation_digest"] = st.digest(_presentation_key(a).encode())
                versions[group].append(row)
                continue
            if owners[group][0] != slug:
                row["route"] = "alias"
                row["alias_of"] = [owners[group][0], group]
            else:
                row["route"] = "gap" if issue else "candidate"
            yield row
        if st.digest(path.read_bytes()) != sha:
            raise ValueError("source changed while indexing")
    if emitted != sum(c["raw_pairs"] for c in stats.values()):
        raise ValueError("inventory size mismatch")
    for group, witnesses in sorted(versions.items()):
        route = _collision(witnesses)
        for row in witnesses:
            row["route"] = route
            row["other_sources"] = [
                w["source"] for w in witnesses if w["source"] != row["source"]
            ]
            yield row


def _run(entries, root, fp, verify):
    counts, hints = Counter(), Counter()
    issues = defaultdict(Counter)
    seen = set()
    total = 0
    lines = fp if verify else ()
    for row, stored in zip_longest(stream(entries, root), lines):
        if row is None:
            raise ValueError("extra ledger record")
        key = (row["source"], row["group"])
        if key in seen:
            raise ValueError("duplicate occurrence")
        seen.add(key)
        if "alias_of" in row and tuple(row["alias_of"]) not in seen:
            raise ValueError("missing alias target")
        wire = (st.encode(row) + "\n").encode()
        if verify:
            if wire != stored:
                raise ValueError("missing or changed ledger record")
        else:
            fp.write(wire)
        total += 1
        counts[row["route"]] += 1
        if row["layer"] == "verse" and "match_hint" in row:
            label = "same_id" if row["group"] == row["match_hint"][1] else "other_id"
            hints[label] += 1
        if row["issue"]:
            issues[row["route"]][row["issue"]] += 1
    return {
        "profile": "witness-ledger-v1",
        "approved_for_transfer": False,
        "occurrences": total,
        "routes": dict(counts),
        "two_layer_hints": dict(hints),
        "issues_by_route": dict(issues),
    }


def ledger(entries, root, out, verify=False):
    out = out.resolve()
    if not verify:
        if out.is_relative_to(st.BASE.parents[1]):
            raise ValueError("use a new private directory outside the repository")
        out.mkdir(mode=0o700, parents=True, exist_ok=False)
    records, summary = out / "occurrences.jsonl.gz", out / "ledger.json"
    with gzip.GzipFile(
        str(records), "rb" if verify else "wb", compresslevel=2, mtime=0
    ) as fp:
        report = _run(entries, root, fp, verify)
    wire = (st.encode(report) + "\n").encode()
    if verify:
        if summary.read_bytes() != wire:
            raise ValueError("ledger summary differs")
    else:
        summary.write_bytes(wire)
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("--verify", action="store_true", help="replay every key and digest")
    args = p.parse_args()
    manifest = json.loads(st.MANIFEST.read_text(encoding="utf-8"))
    body = (
        json.dumps(manifest["bundle"], sort_keys=True, indent=2, ensure_ascii=False)
        + "\n"
    )
    if "sha256:" + st.digest(body.encode()) != manifest["content_hash"]:
        p.error("manifest integrity check failed")
    report = ledger(
        manifest["bundle"]["sources"], st.BASE / "jsonl", args.directory, args.verify
    )
    print(st.encode(report))


if __name__ == "__main__":
    main()
