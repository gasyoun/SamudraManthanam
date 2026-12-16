"""Offline semantic smoke check for a local nkrya_stage.py review run."""

import argparse
import gzip
import json
from collections import Counter, defaultdict
from pathlib import Path

import nkrya_stage as st


def require(ok, message):
    if not ok:
        raise ValueError(message)


def verify_side(side, stats):
    text = side["text"]
    sid = side["id"]
    last = 0
    for t in side["tokens"]:
        i, j = t["span"]
        require(
            last <= i < j <= len(text) and text[i:j] == t["surface"], "bad token offset"
        )
        require(not text[last:i].strip(), "lost surface material")
        require(t["id"] == f"{sid}@{i}:{j}", "bad token identifier")
        if side["lang"] == "ru" and st.CYR.search(t["surface"]):
            require(
                "opencorpora" in t or t.get("status") == "mixed_script_review",
                "unclassified Cyrillic token",
            )
            require("lemma" not in t, "unscoped, forced Russian lemma")
        last = j
        stats[side["lang"] + "_spans"] += 1
    require(not text[last:].strip(), "truncated token stream")
    for line in side.get("lines", []):
        i, j = line["span"]
        linked = line["status"] == "linked_candidate"
        require(
            linked == ("dcs_rows" in line), "morphology leaked across review boundary"
        )
        if linked:
            require(
                line["match"] == "exact" and not line["ambiguous"],
                "unsafe DCS attachment",
            )
            require(
                st.tight(text[i:j]) == st.tight(line["dcs_text"]), "wrong line surface"
            )
            require(
                line["dcs_text"] == st.nx._surface_join(line["dcs_rows"]),
                "broken DCS surface",
            )
            stats["linked_lines"] += 1


def check(out, root):
    audit = json.loads((out / "audit.json").read_text(encoding="utf-8"))
    require(audit["approved_for_transfer"] is False, "review stage is not a release")
    counts = audit["counts"]
    review = Counter()
    with (out / "review.jsonl").open(encoding="utf-8") as f:
        for row in map(json.loads, f):
            review["hold_" + row["hold"] if "hold" in row else "flagged"] += 1
    require(
        review
        == {k: v for k, v in counts.items() if k.startswith("hold_") or k == "flagged"},
        "review queue totals differ",
    )
    seen, side_ids = set(), set()
    stats = Counter()
    by_slug = defaultdict(int)
    slug = None
    with gzip.open(out / "blocks.jsonl.gz", "rt", encoding="utf-8") as f:
        for block in map(json.loads, f):
            g = block["id"]
            require(
                g not in seen and block["unit"] == "block", "duplicate or non-block"
            )
            seen.add(g)
            if slug != block["source"]:
                slug = block["source"]
                require(
                    Path(slug).name == slug and slug in audit["metadata"],
                    "unexpected slug",
                )
                path = root / (slug + ".jsonl")
                require(
                    st.digest(path.read_bytes())
                    == audit["metadata"][slug]["source_sha256"],
                    "source hash mismatch",
                )
                source = {key: (s, r) for key, s, r in st.groups(path, Counter())}
            by_slug[slug] += 1
            require(
                not st.quarantine(block["sa"]["text"], block["ru"]["text"]),
                "held block",
            )
            for lang, original in zip(("sa", "ru"), source[g]):
                side = block[lang]
                require(
                    st.surface(original) == st.surface(side),
                    "canonical surface or ID changed",
                )
                require(side["id"] not in side_ids, "reused side id")
                side_ids.add(side["id"])
                if "ru_tagger" in audit:
                    verify_side(side, stats)
    require(len(seen) == counts.get("candidates", 0), "block count mismatch")
    require(
        stats["linked_lines"] == counts.get("sa_linked_lines", 0), "link count mismatch"
    )
    for name, c in audit["by_source"].items():
        require(by_slug[name] == c.get("candidates", 0), "per-source count mismatch")
    return dict(stats, blocks=len(seen), sides=len(side_ids))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("directory", type=Path)
    print(st.encode(check(ap.parse_args().directory, st.BASE / "jsonl")))
