"""One live request against the real API.

Deselected by default. `pytest` runs with `-m 'not integration'`, so a normal test run
spends nothing even on a machine with a key set. Run it deliberately:

    pytest -m integration

It costs a few cents.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from proofloop.evaluation import CONTROL_EXPECTED, CONTROL_GOAL, as_number
from proofloop.model_client import AnthropicModelClient
from proofloop.models import RunBudget, RunStatus, Verdict
from proofloop.runner import RunOptions, run_goal

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.environ.get("ANTHROPIC_API_KEY"),
        reason="ANTHROPIC_API_KEY is not set, so there is nothing to talk to",
    ),
]


def test_a_real_run_completes_against_the_live_api(tmp_path: Path) -> None:
    """The positive control goal, end to end, with a real model.

    This is the check the mocked suite cannot make: that the request shape Proofloop
    builds is one the API actually accepts, and that a real model returns something the
    validation layer is happy with.
    """
    client = AnthropicModelClient()
    options = RunOptions(
        workspace=tmp_path / "workspace",
        log_dir=tmp_path / "runs",
        budget=RunBudget(max_steps=3, max_replans=1, max_seconds=180.0, max_cost_usd=0.25),
        mistakes_path=None,
    )

    summary = run_goal(CONTROL_GOAL, client, options)

    assert summary.status is RunStatus.COMPLETED, summary.render()
    assert summary.verdict is Verdict.ACCEPT
    assert as_number(summary.answer) == CONTROL_EXPECTED
    assert summary.usage.input_tokens > 0, "token counts come from the model, not an estimate"
    assert summary.usage.output_tokens > 0
    assert summary.usage.estimated_cost_usd is not None
    assert Path(summary.log_path).is_file()


def test_the_live_client_reports_usage_and_no_reasoning_trace(tmp_path: Path) -> None:
    """A structured call returns validated fields and usage, and nothing else."""
    from proofloop.models import CheckerVerdict

    client = AnthropicModelClient()
    response = client.structured(
        system="You check whether an answer satisfies a goal.",
        user="Goal: state the capital of France.\nProposed answer: Paris.\nEvaluate it.",
        tool_name="submit_verdict",
        tool_description="Submit one verdict and a one sentence reason.",
        schema=CheckerVerdict.model_json_schema(),
        timeout=60.0,
    )
    verdict = CheckerVerdict.model_validate(response.data)

    assert verdict.verdict in set(Verdict)
    assert verdict.reason
    assert response.usage.input_tokens > 0
    assert set(response.data) == {"verdict", "reason"}, "no extra fields, no reasoning trace"
