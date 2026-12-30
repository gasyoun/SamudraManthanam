"""Semantic-negative regression alongside markup alignment gold tests.

All cases use invented passage identifiers and synthetic text. No corpus records,
reviewed source digests or actual negative-review register entries are included.
"""
import copy
import hashlib
import json
from pathlib import Path

import pytest

from corpus_builder import align_sanskrit as aligner


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


FIXTURE_PIN = hashlib.sha1(b"synthetic independently verified source").hexdigest()
OTHER_PIN = hashlib.sha1(b"synthetic different source revision").hexdigest()


def _fixture():
    work = "fixture"
    sa = {"id": f"{work}:9.10#sa", "work": work, "seg": "sa",
          "group": f"{work}:9.10", "passage": "9.10", "seq": 1,
          "sa_source_key": "SYNTHETIC_SRC_10", "text": "SYNTHETIC_QUERY"}
    bad = {"id": f"{work}:9.10-12#ru", "work": work, "seg": "ru",
           "group": f"{work}:9.10-12", "passage": "9.10-12", "seq": 1,
           "text": "SYNTHETIC_UNRELATED"}
    other = {"id": f"{work}:9.99#ru", "work": work, "seg": "ru",
             "group": f"{work}:9.99", "passage": "9.99", "seq": 2,
             "text": "SYNTHETIC_POSSIBLE_MATCH"}
    hold = {"work": work, "group": bad["group"], "sa_id": sa["id"],
            "ru_id": bad["id"], "sa_source_key": sa["sa_source_key"],
            "sa_text_sha256": _sha(sa["text"]), "ru_text_sha256": _sha(bad["text"]),
            "review_source_pin": FIXTURE_PIN, "reason": "semantic_mismatch"}
    return [bad, other], [sa], hold


def _run_fixture(tmp_path, change=None, missing=False, source_pin=FIXTURE_PIN):
    ru, sa, hold = _fixture()
    if change == "bytes":
        ru[0]["text"] += "!"
    if change == "source":
        sa[0]["sa_source_key"] = "SYNTHETIC_OTHER_SRC"
    if change == "absent":
        ru.pop(0)
    if change == "missing_sa_id":
        sa[0].pop("id")
    if change == "missing_ru_id":
        ru[0].pop("id")
    if change == "review_pin":
        hold["review_source_pin"] = OTHER_PIN
    manifest = tmp_path / "holds.json"
    if not missing:
        manifest.write_text(json.dumps({"schema_version": 1, "holds": [hold]}),
                            encoding="utf-8")
    before = copy.deepcopy((ru, sa))
    aligned, report = aligner.align(ru, sa, semantic_holds_path=manifest,
                                    verified_source_pin=source_pin)
    assert (ru, sa) == before
    return aligned, report, hold


def test_equal_key_is_not_semantic_success(tmp_path):
    aligned, report, hold = _run_fixture(tmp_path)
    q = report["semantic_review"]
    assert report["matched"] == 1 and report["ru_only"] == 1
    assert q["ru_input_rows"] == 2 and q["sa_input_rows"] == 1
    assert q["key_matched_ru_rows"] == q["key_matched_sa_keys"] == 1
    assert q["key_candidate_groups"] == q["unverified_key_candidate_groups"] == 1
    assert q["semantic_verified_groups_by_this_join"] == 0
    assert q["known_mismatch_groups"] == 1
    assert q["holds"][0]["status"] == "HOLD_KNOWN_MISMATCH"
    assert q["holds"][0]["review_source_pin"] == FIXTURE_PIN
    assert q["holds"][0]["review_pin_comparison"] == "MATCHED_REVIEW_PIN"
    assert q["current_verified_source_pin"] == FIXTURE_PIN
    assert q["holds"][0]["historical_target_matches"] is True
    # No auto-shift to a different ID, despite the contextual candidate.
    assert [r["group"] for r in aligned if r["seg"] == "sa"] == [hold["group"]]
    assert not any(r["seg"] == "sa" and r["group"].endswith("9.99") for r in aligned)
    assert "SYNTHETIC_UNRELATED" not in json.dumps(q)


@pytest.mark.parametrize("change", ["bytes", "source", "absent", "missing_sa_id",
                                    "missing_ru_id"])
def test_changed_or_missing_review_target_stays_hold(tmp_path, change):
    _, report, _ = _run_fixture(tmp_path, change=change)
    q = report["semantic_review"]
    assert q["known_mismatch_groups"] == 0
    assert q["stale_or_missing_hold_entries"] == 1
    assert q["holds"][0]["status"] == "HOLD_STALE_OR_MISSING"
    assert q["holds"][0]["historical_target_matches"] is False
    assert q["semantic_verified_groups_by_this_join"] == 0


@pytest.mark.parametrize("source_pin, expected", [
    (None, "HOLD_UNVERIFIED_SOURCE_PIN"),
    ("0" * 40, "HOLD_INVALID_VERIFIED_PIN"),
    ("a" * 40, "HOLD_INVALID_VERIFIED_PIN"),
    ("malformed", "HOLD_INVALID_VERIFIED_PIN"),
    (OTHER_PIN, "HOLD_SOURCE_PIN_MISMATCH"),
])
def test_exact_target_without_matched_current_pin_is_stale(tmp_path, source_pin, expected):
    _, report, _ = _run_fixture(tmp_path, source_pin=source_pin)
    q = report["semantic_review"]
    assert q["holds"][0]["historical_target_matches"] is True
    assert q["holds"][0]["review_pin_comparison"] == expected
    assert q["holds"][0]["status"] == "HOLD_STALE_OR_MISSING"
    assert q["known_mismatch_groups"] == q["semantic_verified_groups_by_this_join"] == 0
    assert q["current_verified_source_pin"] == (OTHER_PIN if source_pin == OTHER_PIN else None)


def test_arbitrary_changed_review_pin_cannot_verify_current_bytes(tmp_path):
    _, report, _ = _run_fixture(tmp_path, change="review_pin")
    q = report["semantic_review"]
    assert q["holds"][0]["historical_target_matches"] is True
    assert q["holds"][0]["review_source_pin"] == OTHER_PIN
    assert q["current_verified_source_pin"] == FIXTURE_PIN
    assert q["holds"][0]["review_pin_comparison"] == "HOLD_SOURCE_PIN_MISMATCH"
    assert q["holds"][0]["status"] == "HOLD_STALE_OR_MISSING"


@pytest.mark.parametrize("field, degenerate", [
    ("review_source_pin", "0" * 40),
    ("sa_text_sha256", "0" * 64),
    ("ru_text_sha256", "f" * 64),
])
def test_degenerate_register_pin_or_hash_rejected(tmp_path, field, degenerate):
    ru, sa, hold = _fixture()
    hold[field] = degenerate
    manifest = tmp_path / "holds.json"
    manifest.write_text(json.dumps({"schema_version": 1, "holds": [hold]}), encoding="utf-8")
    _, report = aligner.align(ru, sa, semantic_holds_path=manifest,
                              verified_source_pin=FIXTURE_PIN)
    q = report["semantic_review"]
    assert q["register_status"] == "HOLD_INVALID"
    assert not q["holds"]
    assert q["unverified_key_candidate_groups"] == 1
    assert q["semantic_verified_groups_by_this_join"] == 0


def test_missing_register_is_hold_not_clearance(tmp_path):
    _, report, _ = _run_fixture(tmp_path, missing=True)
    q = report["semantic_review"]
    assert q["register_status"] == "HOLD_UNAVAILABLE"
    assert q["unverified_key_candidate_groups"] == 1
    assert q["semantic_verified_groups_by_this_join"] == 0


@pytest.mark.parametrize("invalid", [True, False])
def test_invalid_or_duplicate_register_is_hold(tmp_path, invalid):
    ru, sa, hold = _fixture()
    manifest = tmp_path / "holds.json"
    doc = {"schema_version": True if invalid else 1,
           "holds": [hold] if invalid else [hold, hold]}
    manifest.write_text(json.dumps(doc), encoding="utf-8")
    _, report = aligner.align(ru, sa, semantic_holds_path=manifest)
    q = report["semantic_review"]
    assert q["register_status"] == "HOLD_INVALID"
    assert q["unverified_key_candidate_groups"] == 1
    assert q["semantic_verified_groups_by_this_join"] == 0


def test_empty_default_template_is_not_semantic_clearance():
    ru, sa, _ = _fixture()
    _, report = aligner.align(ru, sa)
    q = report["semantic_review"]
    assert q["register_status"] == "LOADED"
    assert q["current_source_pin_status"] == "HOLD_UNVERIFIED_SOURCE_PIN"
    assert q["key_candidate_groups"] == q["unverified_key_candidate_groups"] == 1
    assert q["known_mismatch_groups"] == q["semantic_verified_groups_by_this_join"] == 0
    assert q["holds"] == []


def test_legacy_rows_and_counts_preserved(tmp_path):
    ru, sa, hold = _fixture()
    # Literal legacy report for this synthetic fixture, including orphan list.
    expected = {
        "ru_verses": 2, "sa_verses": 1, "matched": 1, "ru_only": 1,
        "sa_orphan": 0, "by_chapter": {"?.?": {"matched": 1, "ru_only": 1}},
        "sa_orphans": [],
    }
    aligned, report, _ = _run_fixture(tmp_path)
    legacy = {k: v for k, v in report.items() if k != "semantic_review"}
    expected_sa = dict(sa[0], group=hold["group"], passage=ru[0]["passage"], seq=0.5)
    assert legacy == expected
    assert aligned == [expected_sa, ru[0], ru[1]]
    assert json.dumps(aligned, ensure_ascii=False) == json.dumps(
        [expected_sa, ru[0], ru[1]], ensure_ascii=False
    )


def test_even_identical_text_does_not_prove_semantic_alignment(tmp_path):
    ru, sa, _ = _fixture()
    sa[0]["text"] = ru[0]["text"]
    manifest = tmp_path / "empty.json"
    manifest.write_text(json.dumps({"schema_version": 1, "holds": []}), encoding="utf-8")
    _, report = aligner.align(ru, sa, semantic_holds_path=manifest,
                              verified_source_pin=FIXTURE_PIN)
    q = report["semantic_review"]
    assert q["key_candidate_groups"] == q["unverified_key_candidate_groups"] == 1
    assert q["known_mismatch_groups"] == q["semantic_verified_groups_by_this_join"] == 0
