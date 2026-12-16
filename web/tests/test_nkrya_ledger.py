"""Text-free recovery ledger: small, invented fixtures only."""

import gzip
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "corpus_builder"))

import nkrya_ledger as wl
import nkrya_stage as st


def fixture(root, slug, records, unit="verse"):
    data = []
    for group, sa, ru in records:
        for lang, value in (("sa", sa), ("ru", ru)):
            data.append(
                st.encode(
                    {
                        "id": group + "#" + lang,
                        "group": group,
                        "work": group.split(":")[0],
                        "lang": lang,
                        "seg": lang,
                        "structure": unit,
                        "text": value,
                    }
                )
            )
    path = root / (slug + ".jsonl")
    path.write_bytes(("\n".join(data) + "\n").encode())
    return {
        "slug": slug,
        "canonical": {
            "path": "corpus_builder/jsonl/" + path.name,
            "sha256": st.digest(path.read_bytes()),
            "record_count": len(data),
        },
    }


def test_all_witnesses_and_replay(tmp_path):
    pairs = [("w:1", "asti", "Есть."), ("w:2", "iti", "…")]
    a = fixture(tmp_path, "a", [*pairs, ("w:3", "a", "да")])
    b = fixture(tmp_path, "b", [*pairs, ("w:3", "a", "нет")])
    out = tmp_path / "private"
    report = wl.ledger([b, a], tmp_path, out)
    assert report["occurrences"] == 6
    assert not report["approved_for_transfer"]
    assert report["routes"] == {
        "candidate": 1,
        "alias": 2,
        "gap": 1,
        "unresolved_id": 2,
    }
    assert report == wl.ledger([a, b], tmp_path, out, verify=True)
    f = out / "occurrences.jsonl.gz"
    wire = gzip.decompress(f.read_bytes())
    assert "Есть." not in wire.decode()
    records = list(map(json.loads, wire.splitlines()))
    assert [x["alias_of"] for x in records if "alias_of" in x] == [
        ["a", "w:1"],
        ["a", "w:2"],
    ]
    assert len({tuple(x["ids"]) for x in records}) == 3
    assert len({(x["source"], x["group"]) for x in records}) == 6
    assert report["issues_by_route"]["alias"] == {"ru_single_ellipsis": 1}
    with pytest.raises(FileExistsError):
        wl.ledger([a, b], tmp_path, out)
    for corrupt in (
        wire.split(b"\n", 1)[1],
        wire + b"{}\n",
        wire.replace(b"alias", b"wrong"),
    ):
        f.write_bytes(gzip.compress(corrupt))
        with pytest.raises(ValueError, match="ledger record"):
            wl.ledger([a, b], tmp_path, out, verify=True)
    f.write_bytes(gzip.compress(wire))
    (out / "ledger.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="summary"):
        wl.ledger([a, b], tmp_path, out, verify=True)
    (tmp_path / "a.jsonl").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="manifest"):
        wl.ledger([a, b], tmp_path, out, verify=True)


def test_distinct_coordinates_no_guessing(tmp_path):
    name = wl.KSS
    g = name + ":1."
    a = fixture(
        tmp_path,
        name,
        [
            (g + "1.1", "a b.", "Да."),
            (g + "1.2", "x.", "Есть."),
            (g + "1.3", "i.", "Да."),
            (g + "1.4", "i.", "Да."),
            (g + "2.1", "o.", "Так."),
        ],
        "prose",
    )
    b = fixture(
        tmp_path,
        name + "-1",
        [
            (g + "1.1", "a / b", "Да."),
            (g + "1.2", "o", "Так."),
            (g + "1.5", "x", "Есть."),
            (g + "1.6", "i", "Да."),
        ],
    )
    found = {(x["source"], x["group"]): x for x in wl.stream([a, b], tmp_path)}
    assert len(found) == 9
    assert found[name, g + "1.1"]["route"] == "presentation_match"
    assert found[name, g + "1.2"]["route"] == "different_coordinates"
    assert found[name, g + "1.2"]["match_hint"] == (name + "-1", g + "1.5")
    assert found[name + "-1", g + "1.5"]["match_hint"] == (name, g + "1.2")
    assert "match_hint" not in found[name + "-1", g + "1.2"]  # different wave
    assert "match_hint" not in found[name + "-1", g + "1.6"]  # not unique


@pytest.mark.parametrize(
    "sa,ru,issue",
    [
        ("a", "…", "ru_single_ellipsis"),
        ("a", "!", "ru_no_letters"),
        ("a", "abc", "ru_latin_no_cyrillic"),
        ("_", "А", "sa_underscore"),
        ("... ॥3॥", "А", "sa_marks_or_number"),
        ("a", "… Имя сказал", "ru_cue_review"),
        ("a", "Имя сказал:", None),
        ("a", "… Он сказал, что это там.", None),
        ("a", "т\ufffd", "replacement_char"),
        ("{no sanskrit data}", "т\ufffd", "sa_placeholder"),
    ],
)
def test_routes(sa, ru, issue):
    assert wl.surface_issue(sa, ru) == issue
