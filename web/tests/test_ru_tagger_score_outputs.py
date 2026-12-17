"""Real-filesystem H6401 output regressions; runnable with stdlib unittest."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

MODULE_DIR = Path(__file__).resolve().parents[1] / "corpus_builder"
sys.path.insert(0, str(MODULE_DIR))
import score_outputs as out  # noqa: E402


def verdict(n):
    return {"numbers": {"n": n}, "receipt": f"synthetic-{n}"}


def read_pair(directory):
    return tuple(json.loads((directory / f).read_text(encoding="utf-8"))
                 for f in ("numbers.json", "verdict.json"))


# A real child interpreter exits *without* cleanup. No source data or NLP.
INTERRUPT = r"""
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import score_outputs as out
phase = sys.argv[3]
write_json = out._write_json
replace = os.replace
def write(path, value):
    write_json(path, value)
    if phase == "after-first" and path.name == "numbers.json":
        os._exit(71)
def switch(old, new):
    if phase == "before-switch":
        os._exit(72)
    replace(old, new)
    if phase == "after-switch":
        os._exit(73)
out._write_json = write
os.replace = switch
out.publish_score_outputs(Path(sys.argv[2]), {"numbers":{"n":2}, "receipt":"synthetic-2"})
sys.exit(99)
"""


class ScoreOutputTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = self.root / "score-results"
        for name in ("numbers.json", "verdict.json"):
            (self.root / name).write_text("legacy fixture", encoding="utf-8")

    def test_legacy_untouched_and_path_pins_a_generation(self):
        first = out.publish_score_outputs(self.root, verdict(1))
        pinned = out.current_score_dir(self.root)
        second = out.publish_score_outputs(self.root, verdict(2))
        self.assertEqual(pinned, first)
        self.assertNotEqual(first, second)
        self.assertEqual(out.current_score_dir(self.root), second)
        self.assertEqual(read_pair(pinned), ({"n": 1}, verdict(1)))
        self.assertEqual(read_pair(second), ({"n": 2}, verdict(2)))
        for name in ("numbers.json", "verdict.json"):
            self.assertEqual((self.root / name).read_text(encoding="utf-8"), "legacy fixture")

    def test_first_run_second_write_failure_leaves_no_current(self):
        write = out._write_json
        def disk_full(path, value):
            if path.name == "verdict.json":
                path.write_bytes(b"{")
                raise OSError("synthetic disk full")
            write(path, value)
        with patch.object(out, "_write_json", disk_full), self.assertRaisesRegex(OSError, "disk full"):
            out.publish_score_outputs(self.root, verdict(1))
        self.assertFalse((self.store / "CURRENT").exists())
        with self.assertRaises(FileNotFoundError):
            out.current_score_dir(self.root)

    def test_replace_failure_preserves_old_pair(self):
        first = out.publish_score_outputs(self.root, verdict(1))
        original = (self.store / "CURRENT").read_bytes()
        with patch.object(os, "replace", side_effect=OSError("cannot switch")), self.assertRaises(OSError):
            out.publish_score_outputs(self.root, verdict(2))
        self.assertEqual((self.store / "CURRENT").read_bytes(), original)
        self.assertEqual(read_pair(first), ({"n": 1}, verdict(1)))

    def test_sync_failure_after_commit_reports_uncertain_durability_not_rollback(self):
        out.publish_score_outputs(self.root, verdict(1))
        replace, sync = os.replace, out._sync_dir
        switched = False
        def switch(*args):
            nonlocal switched
            replace(*args)
            switched = True
        def fail_after_switch(path):
            if switched:
                raise OSError("synthetic fsync error")
            sync(path)
        with patch.object(os, "replace", switch), patch.object(out, "_sync_dir", fail_after_switch):
            with self.assertRaisesRegex(out.ScoreDurabilityUncertain, "published complete generation"):
                out.publish_score_outputs(self.root, verdict(2))
        self.assertEqual(read_pair(out.current_score_dir(self.root)), ({"n": 2}, verdict(2)))

    def check_interruption(self, phase, exit_code, expected):
        first = out.publish_score_outputs(self.root, verdict(1))
        p = subprocess.run([sys.executable, "-B", "-c", INTERRUPT, str(MODULE_DIR), str(self.root), phase],
                           check=False, capture_output=True, text=True, timeout=20)
        self.assertEqual(p.returncode, exit_code, p.stderr)
        self.assertEqual(read_pair(out.current_score_dir(self.root)), ({"n": expected}, verdict(expected)))
        self.assertEqual(read_pair(first), ({"n": 1}, verdict(1)))

    def test_process_exits_after_first_write(self):
        self.check_interruption("after-first", 71, 1)

    def test_process_exits_before_pointer_replace(self):
        self.check_interruption("before-switch", 72, 1)

    def test_process_exits_after_pointer_replace(self):
        self.check_interruption("after-switch", 73, 2)

    def test_concurrent_writers_return_their_own_complete_generations(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            paths = list(pool.map(lambda n: out.publish_score_outputs(self.root, verdict(n)), range(8)))
        self.assertEqual(len(set(paths)), len(paths))
        for n, path in enumerate(paths):
            self.assertEqual(read_pair(path), ({"n": n}, verdict(n)))
        current = out.current_score_dir(self.root)
        self.assertIn(current, paths)
        n = paths.index(current)
        self.assertEqual(read_pair(current), ({"n": n}, verdict(n)))

    def test_unrecognized_pointer_is_not_a_result(self):
        self.store.mkdir()
        (self.store / "CURRENT").write_bytes(b"unrecognized-generation\n")
        with self.assertRaisesRegex(ValueError, "invalid"):
            out.current_score_dir(self.root)


if __name__ == "__main__":
    unittest.main()
