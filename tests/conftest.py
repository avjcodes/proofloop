"""Shared fixtures. Nothing here touches the network or the Anthropic API."""

from __future__ import annotations

from pathlib import Path

import pytest

from proofloop.models import RunBudget
from proofloop.runner import RunOptions


@pytest.fixture
def options(tmp_path: Path) -> RunOptions:
    """A run confined to a throwaway workspace, logging to a throwaway directory.

    The cost limit is switched off on purpose. The stub model has no pricing entry, and
    Proofloop refuses to enforce a cost limit it cannot compute rather than assume a
    rate. `test_budgets.py` covers that refusal directly.
    """
    return RunOptions(
        workspace=tmp_path / "workspace",
        log_dir=tmp_path / "runs",
        budget=RunBudget(max_steps=4, max_replans=1, max_cost_usd=None),
        # Point at a file that does not exist, so a test never picks up the repository's
        # real MISTAKES.md and never depends on what a human happened to approve.
        mistakes_path=tmp_path / "MISTAKES.md",
    )
