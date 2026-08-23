"""The plan, execute, check loop, with every model call scripted."""

from __future__ import annotations

import json

import pytest

from proofloop.audit import AuditLog
from proofloop.models import RunStatus, Verdict
from proofloop.runner import RunOptions, run_goal
from proofloop.tools import ToolContext, ToolRegistry, UnknownToolError, default_registry
from tests.stubs import ScriptedModelClient, answer, args, plan, verdict

GOAL = "Calculate (12 + 8) / 4 and report the result."


def events(options: RunOptions, run_id: str) -> list[dict]:
    return AuditLog(options.log_dir / f"{run_id}.jsonl").read_events()


def kinds(options: RunOptions, run_id: str) -> list[str]:
    return [event["event"] for event in events(options, run_id)]


def test_accepted_run_completes(options: RunOptions) -> None:
    client = ScriptedModelClient(
        [
            plan(("Compute the arithmetic", "calc")),
            args("calc", expression="(12 + 8) / 4"),
            answer("The result is 5."),
            verdict("accept", "the calc result matches the goal"),
        ]
    )
    summary = run_goal(GOAL, client, options)

    assert summary.status is RunStatus.COMPLETED
    assert summary.verdict is Verdict.ACCEPT
    assert summary.answer == "The result is 5."
    assert summary.usage.steps_executed == 1
    assert summary.usage.replans == 0
    assert client.remaining == 0
    assert kinds(options, summary.run_id) == [
        "run_started",
        "plan_produced",
        "tool_call_validated",
        "tool_executed",
        "checker_verdict",
        "run_completed",
    ]


def test_plan_naming_an_unregistered_tool_never_executes(options: RunOptions) -> None:
    client = ScriptedModelClient([plan(("Run a shell command", "shell"))])
    summary = run_goal(GOAL, client, options)

    assert summary.status is RunStatus.FAILED
    assert "shell" in (summary.verdict_reason or "")
    recorded = kinds(options, summary.run_id)
    assert "plan_rejected" in recorded
    assert "tool_executed" not in recorded
    assert summary.usage.steps_executed == 0


def test_unregistered_tool_is_rejected_at_the_execution_boundary(tmp_path) -> None:
    """The registry refuses by name, whatever produced the name."""
    registry = default_registry()
    with pytest.raises(UnknownToolError):
        registry.call("shell", {"cmd": "rm -rf /"}, ToolContext(workspace=tmp_path))


def test_empty_registry_rejects_every_tool(tmp_path) -> None:
    with pytest.raises(UnknownToolError):
        ToolRegistry([]).call("calc", {"expression": "1+1"}, ToolContext(workspace=tmp_path))


def test_invalid_tool_arguments_are_rejected_and_cost_the_replan(options: RunOptions) -> None:
    """Bad arguments never reach the tool. The failure spends the one correction."""
    client = ScriptedModelClient(
        [
            plan(("Compute the arithmetic", "calc")),
            args("calc", formula="(12 + 8) / 4"),  # wrong field name
            plan(("Compute the arithmetic", "calc")),
            args("calc", expression="(12 + 8) / 4"),
            answer("The result is 5."),
            verdict("accept", "corrected plan produced the right value"),
        ]
    )
    summary = run_goal(GOAL, client, options)

    assert summary.status is RunStatus.COMPLETED
    assert summary.usage.replans == 1
    recorded = kinds(options, summary.run_id)
    assert "tool_failure" in recorded
    assert recorded.count("plan_produced") == 2


def test_checker_escalate_stops_the_run(options: RunOptions) -> None:
    client = ScriptedModelClient(
        [
            plan(("Compute the arithmetic", "calc")),
            args("calc", expression="(12 + 8) / 4"),
            answer("The result is 5."),
            verdict("escalate", "the goal is ambiguous about rounding"),
        ]
    )
    summary = run_goal(GOAL, client, options)

    assert summary.status is RunStatus.ESCALATED
    assert summary.verdict is Verdict.ESCALATE
    assert "escalation" in kinds(options, summary.run_id)


def test_one_retry_then_accept(options: RunOptions) -> None:
    client = ScriptedModelClient(
        [
            plan(("Compute the arithmetic", "calc")),
            args("calc", expression="12 + 8 / 4"),
            answer("The result is 14."),
            verdict("retry", "operator precedence ignored the parentheses"),
            plan(("Compute the arithmetic with parentheses", "calc")),
            args("calc", expression="(12 + 8) / 4"),
            answer("The result is 5."),
            verdict("accept", "the corrected expression matches the goal"),
        ]
    )
    summary = run_goal(GOAL, client, options)

    assert summary.status is RunStatus.COMPLETED
    assert summary.answer == "The result is 5."
    assert summary.usage.replans == 1
    assert kinds(options, summary.run_id).count("retry_requested") == 1


def test_second_retry_becomes_an_escalation(options: RunOptions) -> None:
    """The retry limit is enforced by the loop, not by asking the model to behave."""
    client = ScriptedModelClient(
        [
            plan(("Compute the arithmetic", "calc")),
            args("calc", expression="12 + 8 / 4"),
            answer("The result is 14."),
            verdict("retry", "wrong precedence"),
            plan(("Compute the arithmetic again", "calc")),
            args("calc", expression="12 + 8 / 4"),
            answer("The result is 14."),
            verdict("retry", "still wrong precedence"),
        ]
    )
    summary = run_goal(GOAL, client, options)

    assert summary.status is RunStatus.ESCALATED
    assert summary.verdict is Verdict.ESCALATE
    assert summary.usage.replans == 1
    assert client.remaining == 0


def test_run_id_and_log_are_unique_per_run(options: RunOptions) -> None:
    def one() -> str:
        client = ScriptedModelClient(
            [
                plan(("Compute the arithmetic", "calc")),
                args("calc", expression="(12 + 8) / 4"),
                answer("The result is 5."),
                verdict("accept"),
            ]
        )
        return run_goal(GOAL, client, options).run_id

    first, second = one(), one()
    assert first != second
    assert (options.log_dir / f"{first}.jsonl").exists()
    assert (options.log_dir / f"{second}.jsonl").exists()


def test_multi_step_run_writes_a_file_in_the_workspace(options: RunOptions) -> None:
    document = json.dumps({"items": [{"price": 2.0}, {"price": 3.0}]})
    client = ScriptedModelClient(
        [
            plan(
                ("Extract the item prices", "json_query"),
                ("Average the prices", "calc"),
                ("Write the summary", "write_file"),
            ),
            args("json_query", document=document, pointer="/items"),
            args("calc", expression="(2.0 + 3.0) / 2"),
            args("write_file", path="summary.md", content="Average price: 2.5\n"),
            answer("The average price is 2.5 and it was written to summary.md."),
            verdict("accept", "the file matches the computed average"),
        ]
    )
    summary = run_goal("Average the prices and write a summary.", client, options)

    assert summary.status is RunStatus.COMPLETED
    assert summary.usage.steps_executed == 3
    written = options.workspace.resolve() / "summary.md"
    assert written.read_text(encoding="utf-8") == "Average price: 2.5\n"
