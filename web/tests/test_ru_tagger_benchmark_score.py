"""Fail closed when scoring synthetic RU-tagging adjudication receipts."""

import errno
import io
import json
import os

import pytest

from corpus_builder import ru_tagger_benchmark as benchmark


RUN_DIR = "synthetic-run"
TOKENS = os.path.join(RUN_DIR, "tokens.csv")
DUMP = os.path.join(RUN_DIR, "adjudication_dump.csv")
VERDICTS = os.path.join(RUN_DIR, "verdicts.csv")
NUMBERS = os.path.join(RUN_DIR, "numbers.json")
STACK = os.path.join(RUN_DIR, "verdict.json")

VERDICT_HEADER = "token_id,pym_ok,layer_ok\n"
COMPLETE_VERDICTS = VERDICT_HEADER + "s1,0,1\ns2,0,1\ns3,1,0\ns4,1,1\ng1,0,0\ng2,1,1\n"


@pytest.fixture
def score_files(monkeypatch):
    source = benchmark.SOURCES[0][0]
    files = {
        TOKENS: (
            "token_id,source,is_sanskritism,pym_lemma,layer_lemmas\n"
            f"s1,{source},True,guess1,gold1\n"
            f"s2,{source},True,guess2,gold2\n"
            f"s3,{source},True,gold3,gold3\n"
            f"s4,{source},True,gold4,gold4\n"
            f"g1,{source},False,guess5,\n"
            f"g2,{source},False,guess6,\n"
        ),
        DUMP: "token_id,layer_lemmas\ns1,gold1\ns2,gold2\ns3,gold3\ns4,gold4\ng1,\ng2,\n",
        VERDICTS: COMPLETE_VERDICTS,
        NUMBERS: "existing-synthetic-numbers",
        STACK: "existing-synthetic-verdict",
    }

    class Output(io.StringIO):
        def __init__(self, path):
            super().__init__()
            self.path = path

        def close(self):
            if not self.closed:
                files[self.path] = self.getvalue()
            super().close()

    def open_fixture(path, mode="r", **_kwargs):
        path = os.fspath(path)
        if mode == "w":
            assert path in {NUMBERS, STACK}, f"unexpected write: {path}"
            return Output(path)
        assert mode == "r", mode
        if path not in files:
            raise FileNotFoundError(errno.ENOENT, "No such file or directory", path)
        return io.StringIO(files[path])

    monkeypatch.setattr(benchmark, "open", open_fixture, raising=False)
    return files


def run_score():
    return benchmark.main(["score", "--dir", RUN_DIR, "--verdicts", VERDICTS])


def assert_refused(files, capsys, diagnostic):
    assert run_score() == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert diagnostic in output.err
    assert files[NUMBERS] == "existing-synthetic-numbers"
    assert files[STACK] == "existing-synthetic-verdict"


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


def test_score_refuses_matching_but_truncated_dump_and_verdicts(score_files, capsys):
    score_files[DUMP] = score_files[DUMP].replace("s1,gold1\n", "")
    score_files[VERDICTS] = score_files[VERDICTS].replace("s1,0,1\n", "")
    assert_refused(score_files, capsys, "adjudication_dump.csv: coverage mismatch: 1 missing")


def test_score_refuses_changed_dump_candidates(score_files, capsys):
    score_files[DUMP] = score_files[DUMP].replace("s1,gold1\n", "s1,changed\n")
    assert_refused(score_files, capsys, "layer candidates do not match tokens.csv for 's1'")


def test_explicit_positive_and_negative_judgments_determine_score(score_files, capsys):
    assert run_score() == 0
    output = capsys.readouterr()
    assert output.err == ""
    numbers = json.loads(output.out)
    assert json.loads(score_files[NUMBERS]) == numbers
    assert json.loads(score_files[STACK])["numbers"] == numbers
    assert numbers["sample"]["tokens_total"] == 6
    sans = numbers["adjudicated"]["sans"]
    assert (sans["n"], sans["pymorphy3_top1_acc"], sans["layer_gold_ok_rate"]) == (4, 0.5, 0.75)
    assert sans["overlay_effect_dp"] == 25.0
    general = numbers["adjudicated"]["general"]
    assert (general["n"], general["pymorphy3_top1_acc"]) == (2, 0.5)
    assert numbers["adjudicated"]["judged_wrong_listed"] == 4
