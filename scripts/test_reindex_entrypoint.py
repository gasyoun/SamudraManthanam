"""Offline ZR4 test: no real headless builder, publisher, corpus or database."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

REINDEX = Path(__file__).resolve().parents[1] / "reindex.sh"


class ReindexEntrypointTest(unittest.TestCase):
    def test_packaged_publish_in_legacy_and_manifest_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repository with spaces"
            pkg = root / "web/ingest"
            pkg.mkdir(parents=True)
            (root / "scripts").mkdir()
            (root / "scripts/run_headless_cb.py").write_text('print("HEADLESS STUB")\n')
            (pkg / "__init__.py").touch()
            (pkg / "ingest.py").write_text('fixture_value = "RESOLVED PACKAGE"\n')
            (pkg / "publish.py").write_text(
                "from ingest.ingest import fixture_value\n"
                "import json,sys\n"
                "print(fixture_value)\n"
                "print(json.dumps(sys.argv[1:]))\n"
            )
            script = root / "reindex.sh"
            shutil.copyfile(REINDEX, script)
            env = os.environ.copy()
            for key in ("VENV", "CORPUS_MANIFEST"):
                env.pop(key, None)
            for key in ("CORPUS_PATH", "DB_PATH", "NEXT_DB_PATH", "BACKUP_DIR"):
                env[key] = str(root / key)
            env["MIN_SOURCES"] = "2"
            db_args = [
                "--db-path", env["DB_PATH"],
                "--next-db-path", env["NEXT_DB_PATH"],
                "--backup-dir", env["BACKUP_DIR"],
                "--min-sources", "2",
            ]
            for manifest in (None, "pins/my current.json", str(root / "absolute manifest.json")):
                with self.subTest(manifest=manifest):
                    child_env = env.copy()
                    if manifest is not None:
                        child_env["CORPUS_MANIFEST"] = manifest
                    out = subprocess.run(["bash", str(script)], cwd=tmp, env=child_env,
                                         capture_output=True, text=True)
                    self.assertEqual(out.returncode, 0, out.stderr)
                    self.assertIn("RESOLVED PACKAGE", out.stdout)
                    args = json.loads(next(line for line in out.stdout.splitlines()
                                           if line.startswith('["')))
                    expected = (["--corpus-path", env["CORPUS_PATH"]] if manifest is None else
                                ["--manifest", str(root / manifest), "--repo-root", str(root)])
                    self.assertEqual(args, expected + db_args)
                    self.assertEqual("HEADLESS STUB" in out.stdout, manifest is None)


if __name__ == "__main__":
    unittest.main()
