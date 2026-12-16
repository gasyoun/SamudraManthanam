"""Synthetic fixtures only: no source verses or published translations."""

import gzip
import json
import sys
from collections import Counter
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "corpus_builder"))

import dcs_conllu as dc
import nkrya_stage as stage
from ru_annotate import resolve_stack


def source(root, slug, pairs):
    data = ""
    for group, sa, ru in pairs:
        for lang, text in (("sa", sa), ("ru", ru)):
            if text is None:
                continue
            data += (
                stage.encode(
                    {
                        "work": "u",
                        "group": group,
                        "seg": lang,
                        "passage": group.split(":")[1],
                        "lang": lang,
                        "id": group + "#" + lang,
                        "text": text,
                    }
                )
                + "\n"
            )
    p = root / (slug + ".jsonl")
    p.write_bytes(data.encode())
    return {
        "slug": slug,
        "canonical": {
            "path": f"corpus_builder/jsonl/{slug}.jsonl",
            "sha256": stage.digest(p.read_bytes()),
            "record_count": data.count("\n"),
        },
    }


def test_staging_balance_symmetric_conflicts_and_determinism(tmp_path):
    a = source(
        tmp_path,
        "x",
        [
            ("u:1-2", "iti", "Вот. И все!"),
            ("u:2", "i", "да"),
            ("u:3", "asti", "…"),
            ("u:4", "", "да"),
            ("u:5", "sa", None),
            ("u:6", None, "да"),
        ],
    )
    b = source(tmp_path, "y", [("u:1-2", "iti", "Вот. И все!"), ("u:2", "i", "нет")])
    out = tmp_path / "one"
    result = stage.build([a, b], tmp_path, out)
    from nkrya_check_stage import check

    assert check(out, tmp_path) == {"blocks": 1, "sides": 2}
    assert result["approved_for_transfer"] is False
    assert result["conflicting_group_ids"] == 1
    c = result["counts"]
    assert (
        c["raw_pairs"],
        c["candidates"],
        c["hold_repeat"],
        c["hold_id_conflict"],
    ) == (5, 1, 1, 2)
    assert c["empty_side"] == c["mono_ru"] == c["mono_sa"] == 1
    assert c["hold_ru_no_cyrillic"] == 1
    with gzip.open(out / "blocks.jsonl.gz", "rt", encoding="utf-8") as f:
        (block,) = map(json.loads, f)
    assert block["unit"] == "block" and "range" in block["review"]
    assert block["ru"]["text"] == "Вот. И все!"
    assert "multiple_ru_stops" in block["review"]
    assert "Вот." not in (out / "review.jsonl").read_text(encoding="utf-8")
    stage.build([b, a], tmp_path, tmp_path / "two")
    for p in out.iterdir():
        assert p.read_bytes() == (tmp_path / "two" / p.name).read_bytes()
    with pytest.raises(FileExistsError):
        stage.build([a], tmp_path, out)


@pytest.mark.parametrize(
    "s,r,reason",
    [
        ("{no sanskrit data}", "да", "sa_placeholder"),
        ("eka", "{без перевода}", "ru_placeholder"),
        ("eka", "{no rus data}", "ru_placeholder"),
        ("eka", "123", "ru_no_cyrillic"),
        ("॥ 2 ॥", "да", "sa_no_latin"),
        ("eka", "т\ufffd", "replacement_char"),
    ],
)
def test_holds(s, r, reason):
    assert stage.quarantine(s, r) == reason


def test_tampering_duplicates_and_malformed_input_are_not_silent(tmp_path):
    a = source(tmp_path, "x", [("u:1", "i", "да"), ("u:1", "i", "нет")])
    with pytest.raises(ValueError, match="duplicate"):
        stage.index_sources([a], tmp_path)
    path = tmp_path / "x.jsonl"
    path.write_bytes(b"not JSON\n")
    with pytest.raises(ValueError, match="manifest"):
        stage.index_sources([a], tmp_path)
    with pytest.raises(json.JSONDecodeError):
        list(stage.groups(path, Counter()))


def test_real_dcs_adapter_outside_pilot(tmp_path):
    dcs = dc.DcsConllu(str(tmp_path))
    assert not dcs.available_for("other")
    side = {"id": "u:1#sa", "text": "kā ।", "slp1": "kA"}
    stage.annotate_sa(side, "other", dcs, Counter())
    assert side["morphology"] == "outside_loaded_dcs"
    assert "lines" not in side


@pytest.mark.parametrize(
    "tier,ambiguous,recon,attach",
    [
        ("exact", False, "kā", True),
        ("exact", True, "kā", False),
        ("fuzzy", False, "kā", False),
        ("sandhi", False, "kā", False),
        ("exact", False, "ka", False),
    ],
)
def test_only_reconstructed_unambiguous_candidates(tier, ambiguous, recon, attach):
    pytest.importorskip("indic_transliteration")
    rows = [["1", recon, "kim", "PRON", "_", "Case=Nom", "_", "_", "_", "_"]]

    class Fake:
        def available_for(self, slug):
            return True

        def match(self, slug, line):
            return tier, dc.Sentence("s", "1", "1", "chapter", "kā", rows), ambiguous

    side = {"id": "u:1#sa", "text": " kā ।"}
    stage.annotate_sa(side, "x", Fake(), Counter())
    first = side["lines"][0]
    assert first["span"] == [1, 3]
    assert ("dcs_rows" in first) == attach
    assert side["text"] == " kā ।" and side["slp1_generated"].strip().startswith("kA")


def test_unresolved_russian_analyses_offsets_and_old_letters():
    pytest.importorskip("pymorphy3")
    text = "Текстъ, мѣсто, міръ; стали. Кали."
    side = {"id": "u:1#ru", "text": text}
    stage.Russian().annotate(side, True, Counter())
    tok = {t["surface"]: t for t in side["tokens"]}
    assert tok["мѣсто"]["lookup"] == "место" and tok["міръ"]["lookup"] == "мир"
    assert stage.historic_key("объектъ", True) == "объект"
    assert len({p["lemma"] for p in tok["стали"]["opencorpora"]}) > 1
    assert tok["Кали"]["w3_candidates"] and "lemma" not in tok["Кали"]
    for t in side["tokens"]:
        i, j = t["span"]
        assert text[i:j] == t["surface"]
    assert len({t["id"] for t in side["tokens"]}) == len(side["tokens"])


def test_verdict_paths(tmp_path):
    path = tmp_path / "ru_tagger_benchmark_2026" / "verdict.json"
    path.parent.mkdir()
    path.write_text('{"stack_for_9_2": "pymorphy3"}')
    assert resolve_stack(str(tmp_path)) == (
        "pymorphy3",
        "9.1 verdict ru_tagger_benchmark_2026/verdict.json",
    )
    path.write_text('{"stack_for_9_2": "deeppavlov"}')
    assert "unsupported" in resolve_stack(str(tmp_path))[1]


def test_layer_hints_do_not_fold_variants_or_mislabel_repeated_witnesses():
    s = {"id": "s", "text": "iti ॥1॥ БхГ 1.1"}
    r = {"id": "r", "text": "Есть. Буквальный перевод: Да."}
    stage.boundaries("x", {}, {"sa": s, "ru": r}, Counter())
    assert s["verse_end_hints"] == [7]
    assert {x["surface"]: x.get("role") for x in stage.spans(s)}["БхГ"] == "reference"
    assert {x["surface"]: x.get("role") for x in stage.spans(r)}[
        "Да"
    ] == "literal_candidate"
    assert len(r["sentence_end_hints"]) == 2
    r = {"id": "r", "text": "iti — так. Вот так."}
    stage.layer_hints("bhagavadgita-burba", {"html": "<br><b>Вот так.</b>"}, r)
    assert r["translation_candidate"] == [11, 19]
    stage.layer_hints("bhagavadgita-burba", {"html": "<br><b>так.</b>"}, r)
    assert r["translation_candidate"] is None


def test_verifier_rejects_shifted_offsets_and_forced_lemmas():
    from nkrya_check_stage import verify_side

    s = {"id": "u#ru", "lang": "ru", "text": "к"}
    s["tokens"] = list(stage.spans(s))
    t = s["tokens"][0]
    t["opencorpora"] = []
    verify_side(s, Counter())
    t["lemma"] = "к"
    with pytest.raises(ValueError, match="forced"):
        verify_side(s, Counter())
    t["span"] = [1, 2]
    with pytest.raises(ValueError, match="offset"):
        verify_side(s, Counter())


@pytest.mark.parametrize("marker", ["", "*", "**"])
def test_gloss_and_commentary_are_not_translation(marker):
    r = {"text": "eka — один. Пример. САРАРТХА"}
    source = {"html": marker + "<br>eka — один.<br>Пример.<br><u><br>САРАРТХА"}
    stage.layer_hints("bhagavadgita-radha", source, r)
    start, end = r["translation_candidate"]
    assert r["text"][start:end] == "Пример."
    source["html"] = source["html"].replace("САРАРТХА", "other")
    stage.layer_hints("bhagavadgita-radha", source, r)
    assert r["translation_candidate"] is None
