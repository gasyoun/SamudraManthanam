"""Score synthetic receipts without touching corpus or historical metrics."""

import csv
import errno
import hashlib
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from corpus_builder import ru_tagger_benchmark as benchmark


RUN_DIR = "synthetic-run"
TOKENS = os.path.join(RUN_DIR, "tokens.csv")
DUMP = os.path.join(RUN_DIR, "adjudication_dump.csv")
VERDICTS = os.path.join(RUN_DIR, "verdicts.csv")
IDENTITY = os.path.join(RUN_DIR, "score_identity.json")
APPROVED = "<recorded identity SHA-256>"
NUMBERS = os.path.join(RUN_DIR, "numbers.json")
STACK = os.path.join(RUN_DIR, "verdict.json")

VERDICT_HEADER = "token_id,pym_ok,layer_ok\n"
COMPLETE_VERDICTS = VERDICT_HEADER + "s1,0,1\ns2,0,1\ns3,1,0\ns4,1,1\ng1,0,0\ng2,1,1\n"
SHARED = ("source", "token", "pym_lemma", "pym_pos", "layer_lemmas")


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def pin(files):
    manifest = {
        "schema": "ru_tagger_score_identity.v1",
        "files": {os.path.basename(path): sha(files[path]) for path in (TOKENS, DUMP)},
    }
    files[IDENTITY] = json.dumps(manifest, sort_keys=True, indent=2) + "\n"
    files[APPROVED] = sha(files[IDENTITY])


def replace_cell(text, token_id, key, value):
    reader = csv.DictReader(io.StringIO(text))
    out = io.StringIO()
    writer = csv.DictWriter(out, reader.fieldnames, lineterminator="\n")
    writer.writeheader()
    for row in reader:
        if row["token_id"] == token_id:
            row[key] = value
        writer.writerow(row)
    return out.getvalue()


def sample_rows():
    source = benchmark.SOURCES[0][0]
    return [
        {
            "token_id": tid,
            "source": source,
            "token": f"synthetic-{tid}",
            "is_sanskritism": bool(lemmas),
            "pym_lemma": pym,
            "pym_pos": "NOUN",
            "layer_lemmas": lemmas,
            "overlay_lemma": (lemmas or [pym])[0],
        }
        for tid, pym, lemmas in (
            ("s1", "guess1", ["gold1"]),
            ("s2", "guess2", ["gold2"]),
            ("s3", "gold3", ["gold3"]),
            ("s4", "gold4", ["gold4"]),
            ("g1", "guess5", []),
            ("g2", "guess6", []),
        )
    ]


def csv_table(rows, fields):
    out = io.StringIO()
    writer = csv.DictWriter(out, fields, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({**{k: row[k] for k in fields if k != "layer_lemmas"},
                         "layer_lemmas": "|".join(row["layer_lemmas"])})
    return out.getvalue()


@pytest.fixture
def score_files(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    Path(RUN_DIR).mkdir()
    Path(NUMBERS).write_text("existing-synthetic-numbers", encoding="utf-8")
    Path(STACK).write_text("existing-synthetic-verdict", encoding="utf-8")
    rows = sample_rows()
    files = {
        TOKENS: csv_table(rows, ("token_id", "is_sanskritism", *SHARED)),
        DUMP: csv_table(rows, ("token_id", *SHARED)),
        VERDICTS: COMPLETE_VERDICTS,
        NUMBERS: "existing-synthetic-numbers",
        STACK: "existing-synthetic-verdict",
    }
    pin(files)

    class Output(io.StringIO):
        def __init__(self, path):
            super().__init__()
            self.path = path

        def close(self):
            if not self.closed:
                files[self.path] = self.getvalue()
            super().close()

    class BinaryOutput(io.BytesIO):
        def close(self):
            if not self.closed:
                files[IDENTITY] = self.getvalue().decode("utf-8")
            super().close()

    def open_fixture(path, mode="r", **_kwargs):
        path = os.fspath(path)
        if mode == "w":
            assert path in {TOKENS, DUMP, NUMBERS, STACK}, f"unexpected write: {path}"
            return Output(path)
        if mode == "wb":
            assert path == IDENTITY, f"unexpected binary write: {path}"
            return BinaryOutput()
        assert mode == "rb", mode
        if path not in files:
            raise FileNotFoundError(errno.ENOENT, "No such file or directory", path)
        return io.BytesIO(files[path].encode("utf-8"))

    monkeypatch.setattr(benchmark, "open", open_fixture, raising=False)
    return files


def run_score(files):
    return benchmark.main([
        "score", "--dir", RUN_DIR, "--verdicts", VERDICTS, "--identity-sha256", files[APPROVED],
    ])


def assert_refused(files, capsys, diagnostic):
    assert run_score(files) == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert diagnostic in output.err
    assert Path(NUMBERS).read_text(encoding="utf-8") == "existing-synthetic-numbers"
    assert Path(STACK).read_text(encoding="utf-8") == "existing-synthetic-verdict"
    assert not (Path(RUN_DIR) / "score-results" / "CURRENT").exists()


def test_score_refuses_missing_verdict_file(score_files, capsys):
    del score_files[VERDICTS]
    assert_refused(score_files, capsys, "No such file or directory")


@pytest.mark.parametrize(
    ("verdicts", "diagnostic"),
    [
        (VERDICT_HEADER, "6 missing"),
        (COMPLETE_VERDICTS.replace("s1,0,1\n", ""), "1 missing ('s1')"),
        (COMPLETE_VERDICTS + "not-in-dump,1,1\n", "1 unexpected ('not-in-dump')"),
        (COMPLETE_VERDICTS + "g1,1,1\n", "duplicate token_id 'g1'"),
        (COMPLETE_VERDICTS.replace("pym_ok,", ""), "missing columns: pym_ok"),
        (COMPLETE_VERDICTS.replace("s1,0,1", "s1,,1"), "pym_ok for 's1' must be 0 or 1"),
        (COMPLETE_VERDICTS.replace("s1,0,1", "s1,0,"), "layer_ok for 's1' must be 0 or 1"),
        (COMPLETE_VERDICTS.replace("s1,0,1", "s1,0"), "incomplete or malformed CSV row"),
        (COMPLETE_VERDICTS.replace("s1,0,1", "s1,0,yes"), "layer_ok for 's1' must be 0 or 1"),
    ],
)
def test_score_refuses_incomplete_or_invalid_verdicts(score_files, capsys, verdicts, diagnostic):
    score_files[VERDICTS] = verdicts
    assert_refused(score_files, capsys, diagnostic)


def remove_token(files, paths):
    for path in paths:
        files[path] = "".join(
            line for line in files[path].splitlines(keepends=True) if not line.startswith("s1,")
        )


def test_score_refuses_frozen_but_truncated_dump_and_verdicts(score_files, capsys):
    remove_token(score_files, (DUMP, VERDICTS))
    # Even a deliberately approved fresh digest does not waive coverage checks.
    pin(score_files)
    assert_refused(score_files, capsys, "adjudication_dump.csv: coverage mismatch: 1 missing")


def test_score_refuses_coordinated_truncation_of_all_three_inputs(score_files, capsys):
    remove_token(score_files, (TOKENS, DUMP, VERDICTS))
    assert_refused(score_files, capsys, "tokens.csv: SHA-256 does not match the frozen score identity")


def test_score_refuses_replacement_identity_in_the_run_directory(score_files, capsys):
    recorded = score_files[APPROVED]
    remove_token(score_files, (TOKENS, DUMP, VERDICTS))
    pin(score_files)
    assert score_files[APPROVED] != recorded
    score_files[APPROVED] = recorded
    assert_refused(score_files, capsys, "does not match the recorded identity SHA-256")


def test_score_refuses_missing_identity(score_files, capsys):
    del score_files[IDENTITY]
    assert_refused(score_files, capsys, "score_identity.json")


def test_score_refuses_invalid_identity_schema(score_files, capsys):
    score_files[IDENTITY] = score_files[IDENTITY].replace("ru_tagger_score_identity.v1", "unknown")
    score_files[APPROVED] = sha(score_files[IDENTITY])
    assert_refused(score_files, capsys, "unsupported score identity schema")


@pytest.mark.parametrize("field", SHARED)
def test_frozen_dump_still_must_match_token_fields(score_files, capsys, field):
    score_files[DUMP] = replace_cell(score_files[DUMP], "s1", field, "changed")
    pin(score_files)
    assert_refused(score_files, capsys, f"{field} does not match tokens.csv for 's1'")


def test_explicit_positive_and_negative_judgments_determine_score(score_files, capsys):
    assert run_score(score_files) == 0
    output = capsys.readouterr()
    current = benchmark.score_outputs.current_score_dir(RUN_DIR)
    assert output.err.strip() == f"score outputs: {current}"
    numbers = json.loads(output.out)
    assert json.loads((current / "numbers.json").read_text(encoding="utf-8")) == numbers
    verdict = json.loads((current / "verdict.json").read_text(encoding="utf-8"))
    assert Path(NUMBERS).read_text(encoding="utf-8") == "existing-synthetic-numbers"
    assert Path(STACK).read_text(encoding="utf-8") == "existing-synthetic-verdict"
    assert verdict["numbers"] == numbers
    assert verdict["score_identity_sha256"] == score_files[APPROVED]
    assert numbers["sample"]["tokens_total"] == 6
    sans = numbers["adjudicated"]["sans"]
    assert (sans["n"], sans["pymorphy3_top1_acc"], sans["layer_gold_ok_rate"]) == (4, 0.5, 0.75)
    assert sans["overlay_effect_dp"] == 25.0
    general = numbers["adjudicated"]["general"]
    assert (general["n"], general["pymorphy3_top1_acc"]) == (2, 0.5)
    assert numbers["adjudicated"]["judged_wrong_listed"] == 4


def test_run_prints_identity_for_the_exact_files_it_wrote(score_files, capsys, monkeypatch):
    monkeypatch.setattr(benchmark, "build_ctx", lambda: None)
    monkeypatch.setattr(benchmark, "sample_tokens", lambda _ctx: sample_rows())
    monkeypatch.setattr(benchmark, "tag_rows", lambda rows, _ctx: rows)
    monkeypatch.setattr(benchmark, "os", SimpleNamespace(
        path=os.path, makedirs=lambda path, *, exist_ok: None,
    ))
    assert benchmark.main(["run", "--out", RUN_DIR]) == 0
    output = capsys.readouterr()
    assert output.err == ""
    assert f"score identity SHA-256: {sha(score_files[IDENTITY])}" in output.out
    assert json.loads(score_files[IDENTITY]) == {
        "schema": "ru_tagger_score_identity.v1",
        "files": {"tokens.csv": sha(score_files[TOKENS]), "adjudication_dump.csv": sha(score_files[DUMP])},
    }


def test_cli_second_write_error_keeps_last_complete_pair(score_files, capsys, monkeypatch):
    assert run_score(score_files) == 0
    capsys.readouterr()
    old = benchmark.score_outputs.current_score_dir(RUN_DIR)
    old_bytes = [(old / name).read_bytes() for name in ("numbers.json", "verdict.json")]
    write = benchmark.score_outputs._write_json

    def fail_second(path, value):
        if path.name == "verdict.json":
            raise OSError("synthetic second write")
        write(path, value)

    monkeypatch.setattr(benchmark.score_outputs, "_write_json", fail_second)
    assert run_score(score_files) == 2
    result = capsys.readouterr()
    assert result.out == ""
    assert "could not publish output pair" in result.err and "synthetic second write" in result.err
    assert benchmark.score_outputs.current_score_dir(RUN_DIR) == old
    assert [(old / name).read_bytes() for name in ("numbers.json", "verdict.json")] == old_bytes
