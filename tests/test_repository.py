"""Checks on the repository itself rather than on the code it contains."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_example_fixture_is_valid_json() -> None:
    """The committed fixture is what the demo and several tests read."""
    data = json.loads((REPO_ROOT / "examples" / "items.json").read_text(encoding="utf-8"))

    assert isinstance(data["items"], list)
    assert all("price" in item for item in data["items"])
    prices = [item["price"] for item in data["items"]]
    average = sum(prices) / len(prices)
    assert average != round(average, 2), (
        "the fixture average is deliberately a long decimal, so a rounding or "
        "integer division bug shows up instead of hiding"
    )


def test_spec_is_not_tracked() -> None:
    """SPEC.md is a private working file and must stay out of the repository.

    This checks the index, not .gitignore. An ignore rule can be bypassed with
    `git add -f`, so only the tracked file list proves the real state.
    """
    git = shutil.which("git")
    if git is None:
        pytest.skip("git is not available")
    result = subprocess.run(  # noqa: S603
        [git, "-C", str(REPO_ROOT), "ls-files"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        pytest.skip("not a git working tree")

    assert "SPEC.md" not in result.stdout.splitlines()


def test_nothing_committed_looks_like_a_credential() -> None:
    """A public repository must not carry a key, or anything shaped like one.

    The prefix is assembled at runtime rather than written out, so this file does not
    contain the string it searches for and cannot flag itself.
    """
    needle = "sk" + "-ant-"
    skip_dirs = {".git", ".venv", "runs", "workspace", "__pycache__", ".pytest_cache"}
    checked = 0
    for path in sorted(REPO_ROOT.rglob("*")):
        if not path.is_file() or skip_dirs & set(path.parts):
            continue
        if path.name == "SPEC.md" or path.suffix == ".pyc":
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        checked += 1
        assert needle not in text, f"{path.name} contains something shaped like an API key"

    assert checked > 20, "the scan actually walked the repository"
