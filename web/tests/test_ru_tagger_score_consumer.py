"""The W9.2 stack selector must see one committed W9.1 generation."""

import json

from corpus_builder import ru_annotate, score_outputs


def legacy(root, name="pymorphy3"):
    run = root / "ru_tagger_benchmark_2026"
    run.mkdir()
    (run / "verdict.json").write_text(json.dumps({"stack_for_9_2": name}), encoding="utf-8")
    return run


def test_selected_generation_wins_and_names_its_source(tmp_path):
    run = legacy(tmp_path, "deeppavlov")
    result = score_outputs.publish_score_outputs(run, {"stack_for_9_2": "pymorphy3", "numbers": {"n": 1}})
    assert ru_annotate.resolve_stack(tmp_path) == (
        "pymorphy3", f"9.1 verdict {result.relative_to(tmp_path).as_posix()}/verdict.json",
    )
    assert "deeppavlov" in (run / "verdict.json").read_text(encoding="utf-8")


def test_historical_file_and_legacy_name_still_work_without_pointer(tmp_path):
    run = legacy(tmp_path)
    assert ru_annotate.resolve_stack(tmp_path) == (
        "pymorphy3", "9.1 verdict ru_tagger_benchmark_2026/verdict.json",
    )
    old = tmp_path / "RU_SIDE_TAGGER_BENCHMARK_verdict_old.json"
    (run / "verdict.json").rename(old)
    assert ru_annotate.resolve_stack(tmp_path) == ("pymorphy3", "9.1 verdict " + old.name)


def test_unselected_directory_does_not_override_historical_receipt(tmp_path):
    run = legacy(tmp_path)
    unselected = run / "score-results" / ("gen-" + "f" * 32)
    unselected.mkdir(parents=True)
    (unselected / "verdict.json").write_text('{"stack":"deeppavlov"}', encoding="utf-8")
    assert ru_annotate.resolve_stack(tmp_path)[1] == "9.1 verdict ru_tagger_benchmark_2026/verdict.json"


def test_unreadable_marker_does_not_fall_back_to_old_verdict(tmp_path):
    run = legacy(tmp_path)
    store = run / "score-results"
    store.mkdir()
    (store / "CURRENT").write_text("broken\n", encoding="ascii")
    assert ru_annotate.resolve_stack(tmp_path) == ("pymorphy3", "H6402 default: unreadable current score generation")


def test_missing_published_verdict_reports_the_selected_generation(tmp_path):
    run = legacy(tmp_path)
    store = run / "score-results"
    store.mkdir()
    name = "gen-" + "a" * 32
    (store / "CURRENT").write_text(name + "\n", encoding="ascii")
    assert ru_annotate.resolve_stack(tmp_path) == (
        "pymorphy3", f"H6402 default: missing published verdict ru_tagger_benchmark_2026/score-results/{name}/verdict.json",
    )


def test_invalid_published_document_reports_the_selected_generation(tmp_path):
    run = legacy(tmp_path)
    result = score_outputs.publish_score_outputs(run, {"stack_for_9_2": "pymorphy3", "numbers": {"n": 1}})
    (result / "verdict.json").write_text("[]", encoding="utf-8")  # synthetic damage, never real artifacts
    assert ru_annotate.resolve_stack(tmp_path)[1] == (
        f"H6402 default: invalid published verdict {result.relative_to(tmp_path).as_posix()}/verdict.json"
    )
