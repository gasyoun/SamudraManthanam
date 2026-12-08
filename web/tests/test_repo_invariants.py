"""Mechanically verifiable repo invariants (previously prose in CLAUDE.md)."""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _parse_version_tuple(ver: str) -> tuple[int, ...]:
    return tuple(int(part) for part in ver.split("."))


def test_python_floor_sync() -> None:
    """CI matrix floor, dependency-floor-install, dependabot ignores, and requirements.txt caps must agree."""
    ci_text = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    floor_text = (
        REPO_ROOT / ".github" / "workflows" / "dependency-floor-install.yml"
    ).read_text(encoding="utf-8")

    matrix_match = re.search(r"python-version:\s*\[([^\]]+)\]", ci_text)
    assert matrix_match is not None, "Could not find python-version matrix in ci.yml"
    matrix_versions = re.findall(r'["\'](\d+\.\d+)["\']', matrix_match.group(1))
    assert matrix_versions, "Empty python-version matrix in ci.yml"
    ci_floor = min(matrix_versions, key=_parse_version_tuple)

    floor_match = re.search(r'python-version:\s*["\'](\d+\.\d+)["\']', floor_text)
    assert floor_match is not None, "Could not find python-version in dependency-floor-install.yml"
    floor_ver = floor_match.group(1)

    assert ci_floor == floor_ver, (
        f"Python floor mismatch: ci.yml has {ci_floor}, "
        f"dependency-floor-install.yml has {floor_ver}"
    )

    if ci_floor == "3.10":
        dependabot_text = (REPO_ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8")
        reqs_text = (REPO_ROOT / "web" / "requirements.txt").read_text(encoding="utf-8")
        for pkg in ("sse-starlette", "python-multipart", "pydantic-settings"):
            assert pkg in dependabot_text, (
                f"{pkg} must be in .github/dependabot.yml ignore: while Python 3.10 is supported"
            )
            assert re.search(rf"^{re.escape(pkg)}[<>=!~]+", reqs_text, re.MULTILINE), (
                f"{pkg} must be capped in web/requirements.txt while Python 3.10 is supported"
            )


def test_paper_priv_canary_intact() -> None:
    """papers/CANARY_paper_priv.md is the positive control for paper-priv-guard; never delete or allowlist it."""
    canary = REPO_ROOT / "papers" / "CANARY_paper_priv.md"
    assert canary.is_file(), "papers/CANARY_paper_priv.md must exist as the paper-priv positive control"

    allowlist = REPO_ROOT / ".paper-priv-allowlist"
    if allowlist.is_file():
        lines = [
            line.strip()
            for line in allowlist.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        assert not any("CANARY_paper_priv.md" in line for line in lines), (
            "papers/CANARY_paper_priv.md must never be allowlisted"
        )
