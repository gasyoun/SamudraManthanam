"""Publish an H6401 score as one generation. This module has no NLP dependencies."""

import json
import os
from pathlib import Path
import re
import tempfile
import uuid


class ScoreDurabilityUncertain(OSError):
    """The pointer was replaced, but its final directory sync failed."""


def _sync_dir(path):
    # Directory fsync is not exposed portably on Windows. The publication
    # boundary there still protects against process failure, not power loss.
    if os.name != "posix":
        return
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write_json(path, value):
    with path.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(value, f, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())


def current_score_dir(report_dir):
    """Resolve CURRENT ONCE; open both JSON files under the returned path."""
    store = Path(report_dir) / "score-results"
    raw = (store / "CURRENT").read_bytes()
    if not re.fullmatch(rb"gen-[0-9a-f]{32}\n", raw):
        raise ValueError("invalid score-results/CURRENT generation")
    return store / raw[:-1].decode("ascii")


def publish_score_outputs(report_dir, verdict):
    """Return this run's immutable pair directory, never rewrite a legacy file.

    CURRENT is the sole commit point. On failure a generation (or marker temp)
    can remain for diagnosis; unreferenced files are not published results.
    Published generations are retained for readers that pinned an older one.
    Use a filesystem providing atomic same-directory replace.
    """
    report_dir = Path(report_dir)
    numbers = verdict["numbers"]
    store = report_dir / "score-results"
    store.mkdir(exist_ok=True)
    _sync_dir(report_dir)
    generation = store / ("gen-" + uuid.uuid4().hex)
    generation.mkdir(mode=0o700)  # exclusive; never reuse a directory
    _write_json(generation / "numbers.json", numbers)
    _write_json(generation / "verdict.json", verdict)
    _sync_dir(generation)
    _sync_dir(store)
    with tempfile.NamedTemporaryFile(mode="wb", prefix=".CURRENT-", dir=store, delete=False) as marker:
        marker.write((generation.name + "\n").encode("ascii"))
        marker.flush()
        os.fsync(marker.fileno())
    os.replace(marker.name, store / "CURRENT")
    try:
        _sync_dir(store)
    except OSError as exc:
        raise ScoreDurabilityUncertain(
            f"published complete generation {generation}, but directory sync failed; "
            f"durability after power loss is unknown: {exc}"
        ) from exc
    return generation
