"""H754 acceptance gates for the НКРЯ triple export (nkrya_export.py).

Two layers, following this repo's convention (hermetic by default, real-corpus
behind `-m corpus`):

  * hermetic  -- a tiny fixture JSONL built in-test; runs everywhere, no data dep.
  * corpus    -- the four real pilot sources; needs web/corpus_builder/jsonl/*,
                 run with ``pytest -m corpus``.

Gates (H754 deliverable 2):
  (a) per-source pair count == both-sides-present group count (== conversion_report seg_counts.sa)
  (b) every emitted XML/TMX file is well-formed (xml.etree parses it)
  (c) TMX carries the required 1.4b elements
  (d) two runs are byte-identical
  (e) zero pairs with an empty side
  (f) monolingual-RU is counted, not silently dropped
"""
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_CB = _REPO / "web" / "corpus_builder"
_JSONL = _CB / "jsonl"

sys.path.insert(0, str(_CB))

import nkrya_export as nx  # noqa: E402

PILOT_EXPECTED = {
    "03_mahabharata-aranyakaparva": 2033,
    "01_ramayana-balakanda": 2268,
    "02_ramayana-ayodhyakanda": 4307,
    "03_ramayana-aranyakanda": 2447,
}


# --------------------------------------------------------------------------- #
# fixture: a hermetic JSONL exercising pair / mono_ru / mono_sa / comm / empty  #
# --------------------------------------------------------------------------- #
def _rec(group, seg, lang, text, **extra):
    r = {"group": group, "seg": seg, "lang": lang, "text": text, "deleted": False}
    r.update(extra)
    return r


@pytest.fixture()
def fixture_jsonl(tmp_path):
    rows = [
        # g1: a clean pair (+ range flag via passage) with a commentary note
        _rec("w:1.1-2", "sa", "sa", "rāmaḥ vanam gacchati", slp1="rAmaH vanam gacCati",
             passage="1.1-2"),
        _rec("w:1.1-2", "ru", "ru", "Рама идёт в лес", passage="1.1-2"),
        _rec("w:1.1-2", "comm1", "ru", "1. Комментарий к стиху.", annotates="1.1-2"),
        # g2: a clean pair, no range, no comm
        _rec("w:1.3", "sa", "sa", "sītā tiṣṭhati", slp1="sItA tizWati", passage="1.3"),
        _rec("w:1.3", "ru", "ru", "Сита стоит", passage="1.3"),
        # g3: monolingual RU (no sa) -> counted, never exported
        _rec("w:1.4", "ru", "ru", "Только русский, без санскрита", passage="1.4"),
        # g4: untranslated sa (no ru) -> counted, never exported
        _rec("w:1.5", "sa", "sa", "anuvāko na anūditaḥ", slp1="anuvAko na anUditaH",
             passage="1.5"),
        # g5: declared ru side but empty text -> empty_side, never exported
        _rec("w:1.6", "sa", "sa", "kaścit ślokaḥ", slp1="kaScit SlokaH", passage="1.6"),
        _rec("w:1.6", "ru", "ru", "   ", passage="1.6"),
        # g6: a deleted row must be ignored entirely
        _rec("w:1.7", "sa", "sa", "should be skipped", passage="1.7", deleted=True),
        _rec("w:1.7", "ru", "ru", "должно быть пропущено", passage="1.7", deleted=True),
    ]
    p = tmp_path / "w.jsonl"
    with open(p, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return p


def test_fixture_classification(fixture_jsonl):
    pairs, stats = nx.classify(str(fixture_jsonl))
    assert stats["pairs"] == 2          # g1, g2
    assert stats["mono_ru"] == 1        # g3 (f: counted, not dropped)
    assert stats["mono_sa"] == 1        # g4
    assert stats["commentary"] == 1     # g1 comm1 (excluded from pairs)
    assert stats["empty_side"] == 1     # g6
    groups = {p["group"] for p in pairs}
    assert groups == {"w:1.1-2", "w:1.3"}
    # (e) no exported pair has an empty side
    for p in pairs:
        assert p["sa_iast"].strip() and p["ru"].strip()
    # flags: range+comm on g1, none on g2
    g1 = next(p for p in pairs if p["group"] == "w:1.1-2")
    assert set(g1["flags"]) == {"range", "comm"}
    g2 = next(p for p in pairs if p["group"] == "w:1.3")
    assert g2["flags"] == []


def test_fixture_natural_sort():
    # 1.2 must sort before 1.10 (natural, not lexicographic)
    keys = ["w:1.10", "w:1.2", "w:1.1"]
    assert sorted(keys, key=nx.natural_key) == ["w:1.1", "w:1.2", "w:1.10"]


def _emit(fixture_jsonl, tmp_path, jsonl_dir=None):
    slug = "w"
    out = tmp_path / "out"
    return nx.export_source(
        slug, str(out),
        jsonl_dir=str(fixture_jsonl.parent),
        meta_dir=str(tmp_path),  # no meta.json -> graceful default
        write=True,
    ), out


def test_fixture_xml_wellformed(fixture_jsonl, tmp_path):
    report, out = _emit(fixture_jsonl, tmp_path)
    # (b) XML + TMX parse
    xml_path = out / "w" / "w.nkrya.xml"
    tmx_path = out / "w" / "w.tmx"
    xroot = ET.parse(xml_path).getroot()
    assert xroot.tag == "document"
    paras = xroot.findall("./body/para")
    assert len(paras) == report["pairs"] == 2
    for para in paras:
        assert para.get("unit") == "block" and "align" not in para.attrib
        ses = para.findall("se")
        assert len(ses) == 2
        assert ses[0].get("lang") == nx.LANG_SA_XML
        assert ses[0].get("slp1")            # SLP1 rides as an attribute
        assert ses[1].get("lang") == nx.LANG_RU_XML
        assert ses[0].text.strip() and ses[1].text.strip()  # zero empty side
    # (c) TMX 1.4b required elements
    troot = ET.parse(tmx_path).getroot()
    assert troot.tag == "tmx"
    assert troot.get("version") == "1.4"
    header = troot.find("header")
    assert header is not None
    assert header.get("srclang") == nx.LANG_SA_TMX
    assert header.get("segtype")
    tus = troot.findall("./body/tu")
    assert len(tus) == 2
    for tu in tus:
        langs = [tuv.get("{http://www.w3.org/XML/1998/namespace}lang")
                 for tuv in tu.findall("tuv")]
        assert langs == [nx.LANG_SA_TMX, nx.LANG_RU_TMX]
        for tuv in tu.findall("tuv"):
            assert tuv.find("seg").text.strip()


def test_fixture_tsv_shape(fixture_jsonl, tmp_path):
    report, out = _emit(fixture_jsonl, tmp_path)
    lines = (out / "w" / "w.tsv").read_text(encoding="utf-8").splitlines()
    assert lines[0].split("\t") == ["group_id", "sa_iast", "sa_slp1", "ru", "flags"]
    assert len(lines) == 1 + report["pairs"]
    for row in lines[1:]:
        cols = row.split("\t")
        assert len(cols) == 5
        assert cols[1].strip() and cols[3].strip()   # no empty side leaks into TSV


def test_fixture_deterministic(fixture_jsonl, tmp_path):
    # (d) two runs byte-identical
    r1 = nx.export_source("w", str(tmp_path / "a"),
                          jsonl_dir=str(fixture_jsonl.parent),
                          meta_dir=str(tmp_path), write=True)
    r2 = nx.export_source("w", str(tmp_path / "b"),
                          jsonl_dir=str(fixture_jsonl.parent),
                          meta_dir=str(tmp_path), write=True)
    for name in ("w.nkrya.xml", "w.tmx", "w.tsv"):
        a = (tmp_path / "a" / "w" / name).read_bytes()
        b = (tmp_path / "b" / "w" / name).read_bytes()
        assert a == b, name
    # and no BOM
    for name in ("w.nkrya.xml", "w.tmx", "w.tsv"):
        assert not (tmp_path / "a" / "w" / name).read_bytes().startswith(b"\xef\xbb\xbf")


def test_sanskritisms_canonical_order_independent():
    """H821 Wave-4 determinism gate: the singular/plural canonical merge must
    NOT depend on input lemma order (upstream candidate sets iterate in hash
    order, which flipped the sanskritisms index lemma/display across runs).
    Data-free unit test of the fix in sanskritisms/disambiguate.py."""
    import random
    from sanskritisms.disambiguate import merge_plural_singular_duplicates
    lemmas = ["апсара", "апсары", "васу", "рудра", "рудры", "марут", "маруты", "дэва"]
    ref = merge_plural_singular_duplicates(lemmas)
    for _ in range(8):
        shuffled = lemmas[:]
        random.shuffle(shuffled)
        assert merge_plural_singular_duplicates(shuffled) == ref, \
            "canonical merge is order-dependent — sanskritisms index would be non-deterministic"


# --------------------------------------------------------------------------- #
# H905: RU per-token morphology + the Кали→кал rus_words filter               #
# (need pymorphy3 — skipped where the OpenCorpora dict isn't installed)        #
# --------------------------------------------------------------------------- #
def test_ru_morph_shape_and_determinism():
    pytest.importorskip("pymorphy3")
    import ru_morph
    toks = ru_morph.analyze("Богиня Кали собрала кала во тьме.")
    assert [t["surface"] for t in toks] == \
        ["Богиня", "Кали", "собрала", "кала", "во", "тьме"]
    for t in toks:
        assert set(t) == {"surface", "lemma", "pos", "case", "number"}
    # "кала" (common word, genitive of кал) lemmatizes to кал — the very
    # collision the sanskritism filter drops.
    kala = next(t for t in toks if t["surface"] == "кала")
    assert kala["lemma"] == "кал" and kala["pos"] == "NOUN"
    # deterministic: identical output on a second pass
    assert ru_morph.analyze("Рама шёл к рекам великих гандхарвов") == \
        ru_morph.analyze("Рама шёл к рекам великих гандхарвов")


def test_ru_word_filter_kali_kal():
    """The named regression (H905): a lowercase common Russian word that
    collides with a Sanskritism surface form is dropped, while the capitalized
    proper name is kept — Rubanova's opcorpora rus_words filter, via pymorphy3."""
    pytest.importorskip("pymorphy3")
    import json as _json
    import tempfile
    from sanskritisms.extract import ExtractionContext, extract_source
    ctx = ExtractionContext()

    def _lemmas(text):
        d = tempfile.mkdtemp()
        p = Path(d) / "x.jsonl"
        p.write_text(_json.dumps(
            {"group": "g", "seg": "ru", "lang": "ru", "text": text,
             "deleted": False}, ensure_ascii=False) + "\n", encoding="utf-8")
        return set(extract_source(str(p), ctx=ctx)["lexicon"])

    # capitalized proper name mid-sentence → kept
    assert "кали" in _lemmas("Богиня Кали танцевала во тьме.")
    # lowercase common word (кал family) → filtered, no Sanskritism captured
    assert _lemmas("Он не нашёл кала в поле.") == set()
    # a genuine Sanskritism whose form is NOT a known Russian word survives
    assert filters_is_russian("ракшасов") is False


def filters_is_russian(w):
    from sanskritisms import filters
    return filters.is_russian_word(w)


def test_export_ru_morph_sidecar(fixture_jsonl, tmp_path):
    pytest.importorskip("pymorphy3")
    r1 = nx.export_source("w", str(tmp_path / "a"),
                          jsonl_dir=str(fixture_jsonl.parent),
                          meta_dir=str(tmp_path), write=True, with_ru_morph=True)
    side = tmp_path / "a" / "w" / "w.ru_morph.tsv"
    assert side.exists()
    lines = side.read_text(encoding="utf-8").splitlines()
    assert lines[0].split("\t") == \
        ["group_id", "tok_index", "surface", "lemma", "pos", "case", "number"]
    assert len(lines) > 1 and all(len(l.split("\t")) == 7 for l in lines[1:])
    # byte-identical on a second run
    nx.export_source("w", str(tmp_path / "b"), jsonl_dir=str(fixture_jsonl.parent),
                     meta_dir=str(tmp_path), write=True, with_ru_morph=True)
    assert (tmp_path / "a" / "w" / "w.ru_morph.tsv").read_bytes() == \
           (tmp_path / "b" / "w" / "w.ru_morph.tsv").read_bytes()


# --------------------------------------------------------------------------- #
# H906: DCS-anchored SA morphology                                            #
# --------------------------------------------------------------------------- #
def test_dcs_target_mapping():
    """Data-free: slug+passage → DCS text/chapter/verse-range mapping."""
    import dcs_align
    assert dcs_align.dcs_target("03_mahabharata-aranyakaparva", "3.1.1-7") == \
        ("Mahābhārata", "MBh, 3, 1", 1, 7)
    assert dcs_align.dcs_target("05_mahabharata-udyogaparva", "5.12.3") == \
        ("Mahābhārata", "MBh, 5, 12", 3, 3)
    assert dcs_align.dcs_target("03_ramayana-aranyakanda", "1.1") == \
        ("Rāmāyaṇa", "Rām, Ār, 1", 1, 1)
    # the GRETIL-ingested kāṇḍas map too — their "0% coverage" was never a
    # passage-convention/parser problem (H906 verse-map reconciliation)
    assert dcs_align.dcs_target("06_ramayana-yuddhakanda", "1.1") == \
        ("Rāmāyaṇa", "Rām, Yu, 1", 1, 1)
    assert dcs_align.dcs_target("07_ramayana-uttarakanda", "100.26") == \
        ("Rāmāyaṇa", "Rām, Utt, 100", 26, 26)
    assert dcs_align.dcs_target("01_atharvaveda", "1.1.1") is None  # not epic-mapped


def _dcs_or_skip():
    import os
    import dcs_align
    if not os.path.exists(dcs_align.DCS_SQLITE):
        pytest.skip("DCS sqlite not present (local-only, see dcs_align.py)")
    g = dcs_align.DcsGold()
    if not g.available:
        pytest.skip("DCS sqlite not available")
    return g


def test_dcs_gold_tokens_and_determinism():
    g = _dcs_or_skip()
    toks = g.gold_tokens("03_mahabharata-aranyakaparva", "3.1.1-7")
    assert toks, "expected DCS gold tokens for a covered MBh verse"
    jana = next(t for t in toks if t["form"] == "janamejaya")
    assert jana["lemma"] == "janamejaya" and jana["upos"] == "NOUN" \
        and jana["case"] == "Nom" and jana["number"] == "Sing"
    # deterministic
    import dcs_align
    g2 = dcs_align.DcsGold()
    assert g2.gold_tokens("03_mahabharata-aranyakaparva", "3.1.1-7") == toks


def test_dcs_gold_covers_gretil_kandas():
    """The two kāṇḍas previously reported at 0% DCS coverage do have gold —
    the miss was the bilingual-pairs binding, not the ref mapper."""
    g = _dcs_or_skip()
    assert g.gold_tokens("06_ramayana-yuddhakanda", "1.1"), \
        "DCS holds Rām, Yu, 1 — a 0% reading here means the join broke"
    assert g.gold_tokens("07_ramayana-uttarakanda", "1.1"), \
        "DCS holds Rām, Utt, 1"


def test_export_sa_morph_sidecar(fixture_jsonl, tmp_path):
    _dcs_or_skip()
    # the hermetic fixture slug "w" is not DCS-mappable → header-only, but the
    # sidecar must still be well-formed and byte-identical across runs.
    for d in ("a", "b"):
        nx.export_source("w", str(tmp_path / d), jsonl_dir=str(fixture_jsonl.parent),
                         meta_dir=str(tmp_path), write=True, with_sa_morph=True)
    side = tmp_path / "a" / "w" / "w.sa_morph.tsv"
    assert side.read_text(encoding="utf-8").splitlines()[0].split("\t") == \
        ["group_id", "verse", "tok_index", "form", "lemma", "upos", "case",
         "gender", "number"]
    assert side.read_bytes() == (tmp_path / "b" / "w" / "w.sa_morph.tsv").read_bytes()


# --------------------------------------------------------------------------- #
# H906: SA units are NOT bilingual pairs (the yuddha/uttarakāṇḍa 0% bug)       #
# --------------------------------------------------------------------------- #
def test_sa_units_include_untranslated_sanskrit(fixture_jsonl):
    """The regression that cost 7,123 verses of gold: the SA morphology layer
    used to key off classify()'s bilingual `pairs`, so a Sanskrit-only source
    produced zero rows. sa_units() must see every Sanskrit-bearing group —
    including the untranslated one (g4) and the one whose RU side is empty
    (g5) — while `pairs` still sees only the two real bilingual units."""
    pairs, _stats = nx.classify(str(fixture_jsonl))
    units = nx.sa_units(str(fixture_jsonl))
    assert {p["group"] for p in pairs} == {"w:1.1-2", "w:1.3"}
    assert {u["group"] for u in units} == {"w:1.1-2", "w:1.3", "w:1.5", "w:1.6"}
    # units carry the SLP1 the DCS/vidyut layers join on
    g5 = next(u for u in units if u["group"] == "w:1.5")
    assert g5["sa_slp1"] == "anuvAko na anUditaH"
    # deleted rows stay excluded, and natural order is preserved
    assert [u["group"] for u in units] == \
        ["w:1.1-2", "w:1.3", "w:1.5", "w:1.6"]


def test_sa_units_sanskrit_only_source(tmp_path):
    """A source with NO Russian side at all (the GRETIL yuddha/uttarakāṇḍa
    shape) yields zero pairs but a full unit list — previously it silently
    exported an empty morphology layer and was written up as a coverage gap."""
    rows = [
        _rec("y:1.1", "sa", "sa", "śrutvā hanumato vākyam",
             slp1="SrutvA hanumato vAkyam", passage="1.1"),
        _rec("y:1.2", "sa", "sa", "rāmaḥ prītisamāyuktaḥ",
             slp1="rAmaH prItisamAyuktaH", passage="1.2"),
    ]
    p = tmp_path / "y.jsonl"
    with open(p, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    pairs, stats = nx.classify(str(p))
    assert pairs == [] and stats["mono_sa"] == 2
    units = nx.sa_units(str(p))
    assert [u["group"] for u in units] == ["y:1.1", "y:1.2"]


# --------------------------------------------------------------------------- #
# H906: vidyut second-opinion diff against DCS gold                           #
# --------------------------------------------------------------------------- #
def test_vidyut_mapping_and_clean():
    """Data-free: SLP1 cleaning, sandhi-fold join key, feature mapping."""
    import vidyut_diff as vd
    # dandas / verse markers / digits → spaces; SLP1 + avagraha kept
    assert vd.clean_slp1("evaM dyUtajitAH । pArTAH ॥1॥") == "evaM dyUtajitAH pArTAH"
    # anusvara/visarga folded so DCS surface pairs with vidyut's pada form
    assert vd._join_key("evaM") == "evam"
    assert vd._join_key("pArTAH") == "pArTAs"
    # DCS vocabulary tables are complete
    assert set(vd._VIBHAKTI_TO_CASE.values()) == \
        {"Nom", "Acc", "Ins", "Dat", "Abl", "Gen", "Loc", "Voc"}
    assert vd._LINGA_TO_GENDER == {"Pum": "Masc", "Stri": "Fem", "Napumsaka": "Neut"}
    assert vd._coarse_pos("PROPN") == vd._coarse_pos("NOUN") == "nominal"
    assert vd._coarse_pos("VERB") == "verbal"
    assert vd._coarse_pos("ADV") == "indecl"


class _FakeToken:
    def __init__(self, text, lemma, data=None):
        self.text, self.lemma, self.data = text, lemma, data


class _FakeAnalyzer:
    """Injects a fixed vidyut analysis so diff_group's join/scoring is tested
    without the (local-only) vidyut data pack."""
    available = True

    def __init__(self, tokens):
        self._tokens = tokens

    def analyze_slp1(self, slp1_text):
        return list(self._tokens)


def test_diff_group_join_and_scoring():
    """diff_group pairs on the folded form and scores per-feature agreement only
    where both sides carry the value; unmatched tokens are reported, not scored."""
    import vidyut_diff as vd
    dcs = [
        {"form": "pārthāḥ", "lemma": "pārtha", "upos": "NOUN",
         "case": "Nom", "gender": "Masc", "number": "Plur"},   # matches, case differs
        {"form": "gacchati", "lemma": "gam", "upos": "VERB",
         "case": "", "gender": "", "number": "Sing"},          # matches, all agree
        {"form": "vanam", "lemma": "vana", "upos": "NOUN",
         "case": "Acc", "gender": "Neut", "number": "Sing"},   # dcs_only (no vidyut)
    ]
    vid = [
        {"form": "pArTAs", "lemma": "pArTa", "upos": "NOUN",
         "case": "Acc", "gender": "Masc", "number": "Plur"},   # case disagrees
        {"form": "gacCati", "lemma": "gam", "upos": "VERB",
         "case": "", "gender": "", "number": "Sing"},
        {"form": "extra", "lemma": "x", "upos": "NOUN",
         "case": "Nom", "gender": "Masc", "number": "Sing"},   # vidyut_only
    ]
    rows, c = vd.diff_group(dcs, "ignored (fake analyzer)", _FakeAnalyzer(vid))
    assert c["dcs_tokens"] == 3 and c["vidyut_tokens"] == 3
    assert c["matched"] == 2 and c["dcs_only"] == 1 and c["vidyut_only"] == 1
    # gender/number agree on both matched nominal+verb; case compared once (the
    # verb has no case on either side → not comparable) and disagrees there
    assert c["case_cmp"] == 1 and c["case_ok"] == 0
    assert c["gender_cmp"] == 1 and c["gender_ok"] == 1
    assert c["number_cmp"] == 2 and c["number_ok"] == 2
    agg = vd.aggregate([c])
    assert agg["form_match_rate"] == 2 / 3
    assert agg["case_agree_rate"] == 0.0 and agg["number_agree_rate"] == 1.0


def _vidyut_or_skip():
    import vidyut_diff
    a = vidyut_diff.VidyutAnalyzer()
    if not a.available:
        pytest.skip("vidyut data pack not present (local-only, set $VIDYUT_DATA)")
    # a smoke run also guards against a present-but-unloadable pack
    try:
        toks = a.analyze_slp1("rAmaH vanaM gacCati")
    except Exception as exc:  # pragma: no cover
        pytest.skip("vidyut pack unloadable: %s" % exc)
    if not toks:
        pytest.skip("vidyut produced no tokens")
    return a


def test_vidyut_analyzer_maps_real_tokens():
    """With the real pack: a finite verb → VERB, a declined noun → NOUN with a
    DCS-vocabulary case/gender/number."""
    a = _vidyut_or_skip()
    toks = a.analyze_slp1("nalaH")
    nala = next((t for t in toks if t["form"].startswith("nal")), None)
    assert nala and nala["upos"] == "NOUN"
    assert nala["case"] == "Nom" and nala["gender"] == "Masc"


def test_export_vidyut_diff_sidecar(fixture_jsonl, tmp_path):
    """The vidyut_diff sidecar is well-formed and byte-identical across runs."""
    _dcs_or_skip()
    _vidyut_or_skip()
    for d in ("a", "b"):
        nx.export_source("w", str(tmp_path / d), jsonl_dir=str(fixture_jsonl.parent),
                         meta_dir=str(tmp_path), write=True, with_vidyut_diff=True)
    side = tmp_path / "a" / "w" / "w.vidyut_diff.tsv"
    header = side.read_text(encoding="utf-8").splitlines()[0].split("\t")
    assert header[:5] == ["group_id", "status", "form", "dcs_lemma", "vid_lemma"]
    assert side.read_bytes() == (tmp_path / "b" / "w" / "w.vidyut_diff.tsv").read_bytes()


# --------------------------------------------------------------------------- #
# H906: the shared inline <w><ana/> scheme (H905 RU + H906 SA)                 #
# --------------------------------------------------------------------------- #
def test_inline_ana_splitters_are_lossless():
    """Both splitters cover the input exactly — the `<se>` text is never
    rewritten, so re-joining the chunks reproduces the segment byte-for-byte."""
    import inline_ana as ia
    for text in ("Рама идёт в лес, и Сита — с ним.", "  двойные   пробелы  "):
        assert "".join(c for _, c in ia.split_ru(text)) == text
    for text in ("rāmaḥ vanam gacchati ॥1॥",
                 "tapaḥsvādhyāyanirataṃ tapasvī । vāgvidāṃ varam ॥2॥"):
        assert "".join(c for _, c in ia.split_sa(text)) == text


def test_inline_ana_sandhi_fold():
    """The fold collapses exactly the seam alternations, so a sandhi'd surface
    word and its underlying DCS tokens share a skeleton."""
    import inline_ana as ia
    assert ia.fold("samāyukto") == ia.fold("samāyuktaḥ")   # -aḥ written -o
    assert ia.fold("vāg") == ia.fold("vāc")                # stop neutralization
    assert ia.fold("sumahad") == ia.fold("su") + ia.fold("mahat")
    assert ia._seam(ia.fold("manasā") + ia.fold("api")) == \
        ia._seam(ia.fold("manasāpi"))                      # vowel coalescence


def test_inline_ana_sa_alignment_all_or_nothing():
    """A verse aligns end-to-end or not at all — a partial cover would attach a
    word's morphology to its neighbour."""
    import inline_ana as ia
    gold = [{"form": "prīti", "lemma": "prīti", "upos": "NOUN"},
            {"form": "samāyuktaḥ", "lemma": "samāyuj", "upos": "NOUN"}]
    assert ia.align_gold_to_words(["prītisamāyukto"], gold) == [[0, 1]]
    # leftover gold (the DCS speaker-tag / verse-range case) fails the verse
    assert ia.align_gold_to_words(["prīti"], gold) is None
    # a word the gold cannot account for fails the verse
    assert ia.align_gold_to_words(["prītisamāyukto", "extra"], gold) is None
    # failure is signalled by None, so the caller falls back to plain text
    assert ia.annotate_sa("prīti", gold) is None


def test_inline_ana_sa_markup_shape():
    """A sandhi-split compound carries one <ana> per DCS token inside one <w>
    wrapping the untouched surface word."""
    import inline_ana as ia
    gold = [{"form": "prīti", "lemma": "prīti", "upos": "NOUN"},
            {"form": "samāyuktaḥ", "lemma": "samāyuj", "upos": "NOUN",
             "case": "Nom", "gender": "Masc", "number": "Sing"}]
    xml = ia.annotate_sa("prītisamāyukto ॥1॥", gold)
    assert xml.count("<w>") == 1 and xml.count("<ana ") == 2
    assert 'lex="prīti"' in xml and 'lex="samāyuj"' in xml
    assert 'gr="NOUN,Nom,Masc,Sing"' in xml and 'gramset="dcs-ud"' in xml
    assert "prītisamāyukto" in xml and xml.endswith(" ॥1॥")


def test_inline_ana_ru_markup_shape():
    """RU is 1-to-1 by construction; every Cyrillic token gets exactly one
    <ana> in the shared shape, punctuation stays outside the <w>."""
    import inline_ana as ia
    import ru_morph
    if not ru_morph.available():
        pytest.skip("pymorphy3 unavailable")
    text = "Рама идёт в лес."
    xml = ia.annotate_ru(text, ru_morph.analyze(text))
    assert xml.count("<w>") == 4 and 'gramset="opencorpora"' in xml
    assert xml.endswith(".")


def test_export_inline_ana_wellformed_and_deterministic(fixture_jsonl, tmp_path):
    """The annotated para-XML parses, keeps its text content, and two runs are
    byte-identical."""
    import xml.etree.ElementTree as ET
    for d in ("a", "b"):
        nx.export_source("w", str(tmp_path / d), jsonl_dir=str(fixture_jsonl.parent),
                         meta_dir=str(tmp_path), write=True, with_inline_ana=True)
    xml_path = tmp_path / "a" / "w" / "w.nkrya.xml"
    root = ET.parse(str(xml_path)).getroot()
    ses = root.findall(".//se")
    assert ses, "expected <se> elements"
    for ana in root.findall(".//ana"):
        assert list(ana) == [] and not (ana.text or "").strip()
        assert {"lex", "gr", "gramset"} <= set(ana.attrib)
    ru = [s for s in ses if s.get("lang") == nx.LANG_RU_XML]
    assert any("Рама идёт в лес" in "".join(s.itertext()) for s in ru)
    assert xml_path.read_bytes() == (tmp_path / "b" / "w" / "w.nkrya.xml").read_bytes()


# --------------------------------------------------------------------------- #
# H6402 (W9.2): RU-side per-text annotation sidecar — pymorphy stack +        #
# санскритизм overrides + normalized name-index lemmas                        #
# --------------------------------------------------------------------------- #
def _annotator():
    from ru_annotate import RuAnnotator
    return RuAnnotator()


def test_ru_annotate_stack_fallback(tmp_path):
    """No 9.1 verdict JSON in reports/ → the pymorphy deterministic default,
    with the provenance recorded (never a silent stack pick)."""
    from ru_annotate import RuAnnotator
    ann = RuAnnotator(reports_dir=str(tmp_path))
    assert ann.stack == 'pymorphy3'
    assert 'H6402' in ann.stack_src


def test_ru_annotate_overrides_and_trust_filter():
    """The three rows the layer exists for: a capitalized Sanskritism gets the
    lexicon lemma (not pymorphy's), a lowercase common word colliding with a
    Sanskritism form does NOT, and a mis-tagged unknown Sanskritism is forced
    to a nominal lexicon lemma instead of pymorphy's junk parse."""
    pytest.importorskip("pymorphy3")
    ann = _annotator()
    toks = ann.annotate("Богиня Кали танцевала во тьме.")
    kali = next(t for t in toks if t["surface"] == "Кали")
    assert kali["lemma_src"] == "sanskritizm"
    assert kali["lemma"] in ("кали", "кала") and kali["pos"] == "NOUN"
    tma = next(t for t in toks if t["surface"] == "тьме")
    assert tma["lemma_src"] == "pymorphy" and tma["lemma"] == "тьма"
    # the Кали→кал class: lowercase common word → NO override (pymorphy's кал)
    toks = ann.annotate("Он не нашёл кала в поле.")
    kala = next(t for t in toks if t["surface"] == "кала")
    assert kala["lemma_src"] == "pymorphy" and kala["lemma"] == "кал"
    # the ВКР mis-tag class: a lexicon surface the tagger parses as a verb /
    # participle is forced to the nominal lexicon lemma
    toks = ann.annotate("Подвижник адхармахан увидел ракшаса.")
    adh = next(t for t in toks if t["surface"] == "адхармахан")
    assert adh["lemma_src"] == "sanskritizm" and adh["lemma"] == "адхармахан"
    assert adh["pos"] == "NOUN"


def test_ru_annotate_capitalized_conjunction_not_overridden():
    """H6402 regression (642 tokens in the Aranyakāṇḍa alone): poetic
    enjambment capitalizes «И» mid-sentence, and stage 5's blanket
    capitalization exemption trusted it as the pool lemma «и»/NOUN. The
    closed-function-POS guard now drops it, while a capitalized genuine
    Sanskritism (Кали — itself on the loanword list, so only the stage-5
    exemption rescues it) still overrides."""
    pytest.importorskip("pymorphy3")
    ann = _annotator()
    toks = ann.annotate("Совершил дела, И вот он шёл. Богиня Кали танцевала.")
    conj = next(t for t in toks if t["surface"] == "И")
    assert conj["lemma_src"] == "pymorphy" and conj["pos"] == "CONJ"
    kali = next(t for t in toks if t["surface"] == "Кали")
    assert kali["lemma_src"] == "sanskritizm"


def test_ru_annotate_deterministic():
    pytest.importorskip("pymorphy3")
    ann = _annotator()
    text = "Рама идёт в лес, и Сита — с ним. Велик ракшаса род."
    assert ann.annotate(text) == ann.annotate(text)


def test_ru_units_cover_monolingual_russian(fixture_jsonl):
    """The H906 lesson on the Russian side: the annotation layer keys off
    every Russian-bearing group — including monolingual-RU g3 — never the
    bilingual pairs; the declared-but-empty g5 stays out."""
    pairs, _ = nx.classify(str(fixture_jsonl))
    units = nx.ru_units(str(fixture_jsonl))
    assert {u["group"] for u in units} == {"w:1.1-2", "w:1.3", "w:1.4"}
    assert [u["group"] for u in units] == ["w:1.1-2", "w:1.3", "w:1.4"]


def test_ru_units_skip_no_rus_sentinel(tmp_path):
    """The upstream ingest sentinel '{no rus data}' declares the Russian side
    absent (54 records corpus-wide, e.g. Rām 1:27.28) — it is not text to
    annotate, and it must not surface as a phantom empty side."""
    rows = [
        _rec("s:1.1", "sa", "sa", "ślokaḥ", slp1="SlokaH", passage="1.1"),
        _rec("s:1.1", "ru", "ru", nx.NO_RUS_SENTINEL, passage="1.1"),
        _rec("s:1.2", "ru", "ru", "Настоящий русский текст", passage="1.2"),
    ]
    p = tmp_path / "s.jsonl"
    with open(p, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    assert [u["group"] for u in nx.ru_units(str(p))] == ["s:1.2"]


def test_export_ru_anno_sidecar(fixture_jsonl, tmp_path):
    """W9.2 gates on the hermetic fixture: emitted TSV shape, coverage of
    every Russian-bearing group (zero empty sides), stats + provenance in the
    report, and byte-identical output across two independent runs."""
    pytest.importorskip("pymorphy3")
    for d in ("a", "b"):
        nx.export_source("w", str(tmp_path / d),
                         jsonl_dir=str(fixture_jsonl.parent),
                         meta_dir=str(tmp_path), write=True,
                         with_ru_annotate=True)
    side = tmp_path / "a" / "w" / "w.ru_anno.tsv"
    text = side.read_text(encoding="utf-8")
    lines = text.splitlines()
    assert lines[0].split("\t") == ["group_id", "tok_index", "surface",
                                    "lemma", "pos", "case", "number", "lemma_src"]
    assert len(lines) > 1
    groups_seen = set()
    for row in lines[1:]:
        cols = row.split("\t")
        assert len(cols) == 8
        assert cols[1].isdigit() and cols[3] and cols[7]
        assert cols[7] in ("pymorphy", "sanskritizm", "sanskritizm-amb", "unknown")
        groups_seen.add(cols[0])
    # zero empty sides: every Russian-bearing group of the fixture emits rows
    assert groups_seen == {"w:1.1-2", "w:1.3", "w:1.4"}
    # round-trip byte-stability across runs (and no BOM)
    assert side.read_bytes() == \
        (tmp_path / "b" / "w" / "w.ru_anno.tsv").read_bytes()
    assert not side.read_bytes().startswith(b"\xef\xbb\xbf")


def test_export_ru_anno_report_stats(fixture_jsonl, tmp_path):
    pytest.importorskip("pymorphy3")
    report = nx.export_source("w", str(tmp_path),
                              jsonl_dir=str(fixture_jsonl.parent),
                              meta_dir=str(tmp_path), write=True,
                              with_ru_annotate=True)
    s = report
    from ru_annotate import resolve_stack
    assert (s["ru_anno_stack"], s["ru_anno_stack_src"]) == resolve_stack()
    assert s["ru_anno_pymorphy_available"] is True
    assert s["ru_anno_groups"] == 3 and s["ru_anno_groups_annotated"] == 3
    assert s["ru_anno_empty_side_groups"] == 0
    assert s["ru_anno_tokens"] > 0
    assert "w.ru_anno.tsv" in s["files"]


# --------------------------------------------------------------------------- #
# corpus gates: the real four pilots                                          #
# --------------------------------------------------------------------------- #
@pytest.mark.corpus
@pytest.mark.parametrize("slug,expected", sorted(PILOT_EXPECTED.items()))
def test_pilot_pair_count(slug, expected):
    jsonl = _JSONL / f"{slug}.jsonl"
    if not jsonl.exists():
        pytest.skip(f"{jsonl} not present")
    pairs, stats = nx.classify(str(jsonl))
    # (a) parity: exported pairs == both-sides group count == expected sa seg_count
    assert stats["pairs"] == expected
    assert stats["empty_side"] == 0     # (e)
    # (f) mono_ru is a real integer count in the stats, reported not dropped
    assert isinstance(stats["mono_ru"], int)


@pytest.mark.corpus
def test_pilot_parity_matches_conversion_report():
    report = json.load(open(_CB / "conversion_report.json", encoding="utf-8"))
    by_slug = {s["slug"]: s for s in report["sources"]}
    for slug, expected in PILOT_EXPECTED.items():
        jsonl = _JSONL / f"{slug}.jsonl"
        if not jsonl.exists():
            pytest.skip(f"{jsonl} not present")
        _, stats = nx.classify(str(jsonl))
        assert stats["pairs"] == by_slug[slug]["seg_counts"]["sa"] == expected


@pytest.mark.corpus
@pytest.mark.parametrize("slug", sorted(PILOT_EXPECTED))
def test_pilot_export_wellformed_and_deterministic(slug, tmp_path):
    jsonl = _JSONL / f"{slug}.jsonl"
    if not jsonl.exists():
        pytest.skip(f"{jsonl} not present")
    r1 = nx.export_source(slug, str(tmp_path / "a"), write=True)
    r2 = nx.export_source(slug, str(tmp_path / "b"), write=True)
    for name in (f"{slug}.nkrya.xml", f"{slug}.tmx"):
        # well-formed
        ET.parse(tmp_path / "a" / slug / name)
        # byte-identical across runs
        assert (tmp_path / "a" / slug / name).read_bytes() == \
               (tmp_path / "b" / slug / name).read_bytes()
    assert (tmp_path / "a" / slug / f"{slug}.tsv").read_bytes() == \
           (tmp_path / "b" / slug / f"{slug}.tsv").read_bytes()
    assert r1["pairs"] == r2["pairs"] == PILOT_EXPECTED[slug]


@pytest.mark.corpus
@pytest.mark.parametrize("slug", sorted(PILOT_EXPECTED))
def test_pilot_ru_anno_sidecar(slug, tmp_path):
    """W9.2 (H6402) on the real pilots: byte-stable sidecar, zero empty
    sides, real override volume, and the emitted rows' group set equals
    ru_units (every Russian-bearing group, not just bilingual pairs)."""
    pytest.importorskip("pymorphy3")
    jsonl = _JSONL / f"{slug}.jsonl"
    if not jsonl.exists():
        pytest.skip(f"{jsonl} not present")
    from ru_annotate import RuAnnotator
    ann = RuAnnotator()
    r1 = nx.export_source(slug, str(tmp_path / "a"), write=True,
                          with_ru_annotate=True, ru_annotator=ann)
    nx.export_source(slug, str(tmp_path / "b"), write=True,
                     with_ru_annotate=True, ru_annotator=ann)
    side = tmp_path / "a" / slug / f"{slug}.ru_anno.tsv"
    other = tmp_path / "b" / slug / f"{slug}.ru_anno.tsv"
    assert side.read_bytes() == other.read_bytes()      # round-trip byte-stability
    assert r1["ru_anno_empty_side_groups"] == 0         # zero empty sides
    assert r1["ru_anno_tokens"] > 0
    assert r1["ru_anno_sanskritizm_overrides"] > 0      # the layer's reason to exist
    # NB: ru_anno_groups can sit BELOW classify()'s pair count — a "pair"
    # whose ru text is the '{no rus data}' sentinel (15 in the ayodhyakāṇḍa)
    # is not Russian text; the frozen H754 pair semantics keep it a pair,
    # the annotation layer rightly refuses to annotate it.
    units = nx.ru_units(str(jsonl))
    seen = {row.split("\t", 1)[0] for row in
            side.read_text(encoding="utf-8").splitlines()[1:]}
    assert seen == {u["group"] for u in units}


# --------------------------------------------------------------------------- #
# H5281: НКРЯ real meta field names + three-layer meta + showcase bibliography #
# --------------------------------------------------------------------------- #
def test_header_uses_only_nkrya_field_names(fixture_jsonl, tmp_path):
    (tmp_path / "w.meta.json").write_text(json.dumps({
        "slug": "w", "title_ru": "Тест", "credit": "И. И. Иванов", "year": 2000,
        "publisher": "Наука", "series": "ЛП", "rights": "x", "author_orig": "Вьяса",
        "composition_date_ce": 100}, ensure_ascii=False), encoding="utf-8")
    report, out = _emit(fixture_jsonl, tmp_path)
    header = ET.parse(out / "w" / "w.nkrya.xml").getroot().find("header")
    tags = [c.tag for c in header]
    assert tags and set(tags) <= set(nx.NKRYA_HEADER_FIELDS)
    assert header.findtext("translator") == "И. И. Иванов"
    assert header.findtext("date_trans") == "2000"
    assert header.findtext("headers_all") == "Тест"
    assert int(header.findtext("words")) > 0
    tmx_props = {p.get("type") for p in
                 ET.parse(out / "w" / "w.tmx").getroot().findall("./header/prop")}
    for old in ("title", "author", "year", "lang_source", "date_source_ce"):
        assert old not in tmx_props


def test_load_meta_layers(tmp_path):
    idx, side = tmp_path / "idx", tmp_path / "side"
    idx.mkdir(), side.mkdir()
    (idx / "s.html.meta.json").write_text(json.dumps(
        {"slug": "s", "credit": "Base", "publisher": "P", "year": 1990}), encoding="utf-8")
    (side / "s.meta.json").write_text(json.dumps(
        {"slug": "s", "credit": "Curated", "publisher": ""}), encoding="utf-8")
    m = nx.load_meta("s", meta_dir=str(side), index_meta_dir=str(idx), bib_path=None)
    assert m["credit"] == "Curated"          # sidecar wins
    assert m["publisher"] == "P"             # empty sidecar value never blanks base
    assert m["year"] == 1990
    assert nx.load_meta("zz", meta_dir=str(side), index_meta_dir=str(idx),
                        bib_path=None)["needs_review"] is True


def test_showcase_bib_complete():
    bib = nx.load_showcase_bib()
    assert set(nx.SHOWCASE_SOURCES) <= set(bib)
    spheres = {"художественная", "нехудожественная: церковно-богословская"}
    for slug in nx.SHOWCASE_SOURCES:
        b = bib[slug]
        assert b["translator"] and b["date_trans"].isdigit() and b["created"].lstrip("-").isdigit()
        assert b["lang_orig"] == "san" and b["sphere"] in spheres
        assert b["rights_class"] in ("public-domain", "in-copyright")
