"""Budgets halt. Every test here asserts a run stopped, not that it warned and continued."""

from __future__ import annotations

from pathlib import Path

import pytest

from proofloop.audit import AuditLog
from proofloop.budgets import BudgetConfigError, BudgetExceeded, BudgetTracker
from proofloop.model_client import ModelUsage
from proofloop.models import RunBudget, RunStatus
from proofloop.runner import RunOptions, run_goal
from tests.stubs import ScriptedModelClient, answer, args, plan, verdict

GOAL = "Calculate (12 + 8) / 4 and report the result."

# The stub reports these on every call, so token and cost arithmetic in tests is exact.
TOKENS_PER_CALL = 120


def make_options(tmp_path: Path, budget: RunBudget) -> RunOptions:
    return RunOptions(workspace=tmp_path / "workspace", log_dir=tmp_path / "runs", budget=budget)


def kinds(options: RunOptions, run_id: str) -> list[str]:
    return [e["event"] for e in AuditLog(options.log_dir / f"{run_id}.jsonl").read_events()]


# The tracker on its own


def test_tracker_refuses_a_cost_limit_it_cannot_compute() -> None:
    """Fail closed. An unpriced model plus a cost limit is a configuration error."""
    with pytest.raises(BudgetConfigError, match="no pricing entry"):
        BudgetTracker(RunBudget(max_cost_usd=1.00), "some-unpriced-model")


def test_tracker_allows_an_unpriced_model_when_the_cost_limit_is_off() -> None:
    tracker = BudgetTracker(RunBudget(max_cost_usd=None), "some-unpriced-model")
    tracker.record_model_call(ModelUsage(input_tokens=10, output_tokens=5))
    assert tracker.usage.estimated_cost_usd is None
    tracker.guard()


def test_tracker_halts_on_wall_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    ticks = iter([0.0, 1.0, 2.0, 400.0, 400.0, 400.0])
    monkeypatch.setattr("proofloop.budgets.time.monotonic", lambda: next(ticks))
    tracker = BudgetTracker(RunBudget(max_seconds=300.0, max_cost_usd=None), "stub-model")
    tracker.guard()
    with pytest.raises(BudgetExceeded) as caught:
        tracker.guard()
    assert caught.value.limit_name == "max_seconds"


def test_remaining_seconds_never_goes_negative(monkeypatch: pytest.MonkeyPatch) -> None:
    ticks = iter([0.0] + [9999.0] * 10)
    monkeypatch.setattr("proofloop.budgets.time.monotonic", lambda: next(ticks))
    tracker = BudgetTracker(RunBudget(max_seconds=10.0, max_cost_usd=None), "stub-model")
    assert tracker.remaining_seconds == 0.0


def test_replans_are_exhaustible() -> None:
    tracker = BudgetTracker(RunBudget(max_replans=1, max_cost_usd=None), "stub-model")
    tracker.take_replan()
    with pytest.raises(BudgetExceeded) as caught:
        tracker.take_replan()
    assert caught.value.limit_name == "max_replans"


# Halting a real run


def test_token_budget_halts_the_run(tmp_path: Path) -> None:
    options = make_options(
        tmp_path, RunBudget(max_steps=4, max_tokens=2 * TOKENS_PER_CALL, max_cost_usd=None)
    )
    client = ScriptedModelClient(
        [
            plan(("Compute the arithmetic", "calc")),
            args("calc", expression="(12 + 8) / 4"),
        ]
    )
    summary = run_goal(GOAL, client, options)

    assert summary.status is RunStatus.HALTED_BUDGET
    assert summary.halted_by == "max_tokens"
    assert summary.verdict is None
    assert "budget_halt" in kinds(options, summary.run_id)


def test_cost_budget_halts_the_run(tmp_path: Path) -> None:
    """claude-opus-5 has a pricing entry, so the estimate is real and the limit binds."""
    options = make_options(tmp_path, RunBudget(max_steps=4, max_cost_usd=0.0015))
    client = ScriptedModelClient(
        [
            plan(("Compute the arithmetic", "calc")),
            args("calc", expression="(12 + 8) / 4"),
        ],
        model="claude-opus-5",
    )
    summary = run_goal(GOAL, client, options)

    assert summary.status is RunStatus.HALTED_BUDGET
    assert summary.halted_by == "max_cost_usd"
    assert summary.usage.estimated_cost_usd is not None


def test_step_budget_covers_the_whole_run_including_the_correction(tmp_path: Path) -> None:
    """max_steps is a run total. A correction cannot hand the run a fresh allowance."""
    options = make_options(tmp_path, RunBudget(max_steps=2, max_replans=1, max_cost_usd=None))
    client = ScriptedModelClient(
        [
            plan(("Compute", "calc"), ("Compute again", "calc")),
            args("calc", expression="1 + 1"),
            args("calc", formula="2 + 2"),  # rejected, but the step is already spent
            plan(("Compute", "calc")),  # never reached
        ]
    )
    summary = run_goal(GOAL, client, options)

    assert summary.status is RunStatus.HALTED_BUDGET
    assert summary.halted_by == "max_steps"
    assert summary.usage.steps_executed == 2
    assert client.remaining == 1, "the run stopped before asking for the corrected plan"


def test_an_unpriced_model_with_a_cost_limit_fails_before_any_model_call(tmp_path: Path) -> None:
    options = make_options(tmp_path, RunBudget(max_cost_usd=1.00))
    client = ScriptedModelClient([])
    summary = run_goal(GOAL, client, options)

    assert summary.status is RunStatus.FAILED
    assert "no pricing entry" in (summary.verdict_reason or "")
    assert summary.usage.model_calls == 0
    assert "budget_unenforceable" in kinds(options, summary.run_id)


def test_halted_run_reports_a_nonzero_exit_status(tmp_path: Path) -> None:
    """A budget halt is not a success, and the summary does not read like one."""
    options = make_options(tmp_path, RunBudget(max_tokens=1, max_cost_usd=None))
    client = ScriptedModelClient([plan(("Compute", "calc"))])
    summary = run_goal(GOAL, client, options)

    rendered = summary.render()
    assert summary.status is RunStatus.HALTED_BUDGET
    assert "halted by: max_tokens" in rendered
    assert "status: halted_budget" in rendered


def test_a_completed_run_stays_inside_its_budget(tmp_path: Path) -> None:
    """The control case. Generous limits do not halt anything."""
    options = make_options(tmp_path, RunBudget(max_steps=4, max_cost_usd=None))
    client = ScriptedModelClient(
        [
            plan(("Compute the arithmetic", "calc")),
            args("calc", expression="(12 + 8) / 4"),
            answer("The result is 5."),
            verdict("accept", "the evidence supports it"),
        ]
    )
    summary = run_goal(GOAL, client, options)

    assert summary.status is RunStatus.COMPLETED
    assert summary.halted_by is None
    assert summary.usage.total_tokens == 4 * TOKENS_PER_CALL
