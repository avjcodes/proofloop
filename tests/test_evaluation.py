"""Repeated runs, the positive control, and the metrics. Every model call is scripted."""

from __future__ import annotations

from pathlib import Path

import pytest

from proofloop.evaluation import (
    CONTROL_EXPECTED,
    HARNESS_SUSPECT,
    EvaluationReport,
    as_number,
    compute_fingerprint,
    evaluate,
    metrics,
    normalize_answer,
    render_report,
    write_report,
)
from proofloop.models import RunStatus, Verdict
from proofloop.runner import RunOptions
from tests.stubs import ScriptedModelClient, answer, args, plan, verdict

GOAL = "Average the prices and write a summary."

# The control is a real run through the harness, so its four model calls must be scripted
# before anything belonging to the evaluated goal.
CONTROL_OK = [
    plan(("Compute the arithmetic", "calc")),
    args("calc", expression="(12 + 8) / 4"),
    answer("5.0"),
    verdict("accept", "the arithmetic is right"),
]


def numeric_run(value: str) -> list:
    return [
        plan(("Compute the arithmetic", "calc")),
        args("calc", expression="(12 + 8) / 4"),
        answer(value),
        verdict("accept", "the evidence supports it"),
    ]


def file_run(content: str) -> list:
    return [
        plan(("Write the summary", "write_file")),
        args("write_file", path="summary.md", content=content),
        answer("Wrote the summary to summary.md."),
        verdict("accept", "the file was written"),
    ]


# Pure helpers


@pytest.mark.parametrize(
    ("text", "expected"),
    [("5", 5.0), (" 5.0 ", 5.0), ("10.26.", 10.26), ("1,024", 1024.0), ("-3", -3.0)],
)
def test_as_number_reads_a_bare_number(text: str, expected: float) -> None:
    assert as_number(text) == expected


@pytest.mark.parametrize(
    "text", ["The result is 5.", "5 items", "", None, "about $10.26", "five"]
)
def test_as_number_refuses_anything_that_is_not_only_a_number(text: str | None) -> None:
    assert as_number(text) is None


def test_normalize_collapses_whitespace_but_not_wording() -> None:
    assert normalize_answer("  the  result\nis 5 ") == "the result is 5"
    assert normalize_answer("The result is 5") != normalize_answer("the result is 5")


def test_fingerprint_prefers_the_number(tmp_path: Path) -> None:
    assert compute_fingerprint("5.0", []) == ("number", repr(5.0))


def test_fingerprint_hashes_a_single_written_file(tmp_path: Path) -> None:
    first, second = tmp_path / "a.md", tmp_path / "b.md"
    first.write_text("same", encoding="utf-8")
    second.write_text("same", encoding="utf-8")
    kind, value = compute_fingerprint("Wrote it.", [first])

    assert kind == "file"
    assert compute_fingerprint("Wrote it.", [second]) == (kind, value)


def test_fingerprint_gives_up_on_anything_else(tmp_path: Path) -> None:
    two = [tmp_path / "a.md", tmp_path / "b.md"]
    for path in two:
        path.write_text("x", encoding="utf-8")

    assert compute_fingerprint("Wrote two files.", two) == ("none", None)
    assert compute_fingerprint("A prose answer.", []) == ("none", None)


# The positive control gate


def test_control_passes_and_the_goal_is_scored(options: RunOptions) -> None:
    client = ScriptedModelClient(CONTROL_OK + numeric_run("5.0") + numeric_run("5.0"))
    report = evaluate(GOAL, client, options, runs=2)

    assert report.control_passed
    assert report.scored
    assert str(CONTROL_EXPECTED) in report.control_detail
    assert len(report.records) == 2
    assert client.remaining == 0


def test_a_wrong_control_answer_stops_the_evaluation(options: RunOptions) -> None:
    """The harness returned 4 for (12 + 8) / 4. Nothing it measures can be trusted."""
    broken = [
        plan(("Compute the arithmetic", "calc")),
        args("calc", expression="(12 + 8) / 5"),
        answer("4.0"),
        verdict("accept", "the checker was fooled too"),
    ]
    client = ScriptedModelClient(broken + numeric_run("5.0"))
    report = evaluate(GOAL, client, options, runs=1)

    assert not report.control_passed
    assert report.records == []
    assert client.remaining == 4, "the real goal was never run"


def test_a_control_that_escalates_stops_the_evaluation(options: RunOptions) -> None:
    escalating = [
        plan(("Compute the arithmetic", "calc")),
        args("calc", expression="(12 + 8) / 4"),
        answer("5.0"),
        verdict("escalate", "something is wrong with this harness"),
    ]
    client = ScriptedModelClient(escalating + numeric_run("5.0"))
    report = evaluate(GOAL, client, options, runs=1)

    assert not report.control_passed
    assert "escalated" in report.control_detail
    assert report.records == []


def test_a_failed_control_report_says_harness_suspect(options: RunOptions) -> None:
    broken = [
        plan(("Compute the arithmetic", "calc")),
        args("calc", expression="1 + 1"),
        answer("2.0"),
        verdict("accept", "wrong but accepted"),
    ]
    report = evaluate(GOAL, ScriptedModelClient(broken), options, runs=1)
    markdown = render_report(report)

    assert HARNESS_SUSPECT in markdown
    assert "was not run" in markdown
    assert "## Aggregate" not in markdown, "nothing is scored after a failed control"
    assert "| # | Run |" not in markdown, "and there is no run table to read"


def test_the_control_is_a_real_run_not_a_shortcut(options: RunOptions) -> None:
    """It has to plan, call a registered tool, execute, and be checked, like anything else."""
    client = ScriptedModelClient(CONTROL_OK + numeric_run("5.0"))
    evaluate(GOAL, client, options, runs=1)
    control_calls = [call["tool"] for call in client.calls[:4]]

    assert control_calls == ["submit_plan", "calc", "submit_answer", "submit_verdict"]


def test_the_control_fails_if_no_tool_actually_ran(options: RunOptions) -> None:
    """The right number is not enough. The harness has to have done the work.

    Here the model plans a calc step, then answers 5.0 without the calc result being
    what produced it: the planned tool is json_query, so calc never executes. The
    control refuses, because it checks the audit log rather than the answer alone.
    """
    no_calc = [
        plan(("Look the answer up", "json_query")),
        args("json_query", document='{"answer": 5.0}', pointer="/answer"),
        answer("5.0"),
        verdict("accept", "the number is right"),
    ]
    client = ScriptedModelClient(no_calc + numeric_run("5.0"))
    report = evaluate(GOAL, client, options, runs=1)

    assert not report.control_passed
    assert "never executed the calc tool" in report.control_detail
    assert "json_query" in report.control_detail
    assert report.records == []


# Metrics


def test_metrics_over_runs_that_agree(options: RunOptions) -> None:
    client = ScriptedModelClient(CONTROL_OK + numeric_run("5.0") * 3)
    stats = metrics(evaluate(GOAL, client, options, runs=3))

    assert stats["runs"] == 3
    assert stats["successful"] == 3
    assert stats["distinct_answers"] == 1
    assert stats["evaluable"] == 3
    assert stats["distinct_outcomes"] == 1
    assert stats["agreement_rate"] == 1.0
    assert stats["verdicts"] == {"accept": 3}


def test_metrics_over_runs_that_disagree(options: RunOptions) -> None:
    """Three runs, two results. Agreement is the share holding the majority outcome."""
    client = ScriptedModelClient(
        CONTROL_OK + numeric_run("5.0") + numeric_run("5.0") + numeric_run("4.0")
    )
    stats = metrics(evaluate(GOAL, client, options, runs=3))

    assert stats["distinct_answers"] == 2
    assert stats["distinct_outcomes"] == 2
    assert stats["agreement_rate"] == pytest.approx(2 / 3)


def test_answers_can_differ_while_the_outcome_agrees(options: RunOptions) -> None:
    """Different wording, same file. Exact diversity says 2, outcome agreement says 1.

    This is the case exact string comparison gets wrong, and the reason the report
    carries both numbers instead of one.
    """
    same_content = "average: 10.26"
    worded_one = [
        plan(("Write the summary", "write_file")),
        args("write_file", path="summary.md", content=same_content),
        answer("Wrote the summary to summary.md."),
        verdict("accept", "the file was written"),
    ]
    worded_two = [
        plan(("Write the summary", "write_file")),
        args("write_file", path="summary.md", content=same_content),
        answer("The summary has been saved."),
        verdict("accept", "the file was written"),
    ]
    client = ScriptedModelClient(CONTROL_OK + worded_one + worded_two)
    stats = metrics(evaluate(GOAL, client, options, runs=2))

    assert stats["distinct_answers"] == 2, "the wording varied"
    assert stats["evaluable"] == 2
    assert stats["distinct_outcomes"] == 1, "the result did not"
    assert stats["agreement_rate"] == 1.0


def test_a_prose_answer_is_not_evaluable(options: RunOptions) -> None:
    prose = [
        plan(("Compute the arithmetic", "calc")),
        args("calc", expression="(12 + 8) / 4"),
        answer("The result is 5, which seems right."),
        verdict("accept", "fine"),
    ]
    report = evaluate(GOAL, ScriptedModelClient(CONTROL_OK + prose), options, runs=1)
    stats = metrics(report)

    assert stats["evaluable"] == 0
    assert stats["agreement_rate"] is None
    assert "only exact answer diversity is reported" in render_report(report)


def test_escalations_and_halts_are_counted_not_hidden(options: RunOptions) -> None:
    escalating = [
        plan(("Compute the arithmetic", "calc")),
        args("calc", expression="(12 + 8) / 4"),
        answer("5.0"),
        verdict("escalate", "the goal is ambiguous"),
    ]
    client = ScriptedModelClient(CONTROL_OK + numeric_run("5.0") + escalating)
    report = evaluate(GOAL, client, options, runs=2)
    stats = metrics(report)

    assert stats["successful"] == 1
    assert stats["escalated"] == 1
    markdown = render_report(report)
    assert "Runs that did not complete:" in markdown
    assert "escalated" in markdown


# Runs are independent


def test_each_run_gets_its_own_workspace(options: RunOptions) -> None:
    """Two runs write the same file with the same content.

    With a shared workspace, run 2 would change nothing on disk, so it would look like a
    run that wrote no file and would drop out of the evaluable set. Both runs being
    evaluable is what proves they did not share a directory.
    """
    client = ScriptedModelClient(CONTROL_OK + file_run("identical") + file_run("identical"))
    stats = metrics(evaluate(GOAL, client, options, runs=2))

    assert stats["evaluable"] == 2, "run 2 wrote its own copy, in its own sandbox"
    assert stats["distinct_outcomes"] == 1


# The report on disk


def test_the_report_is_written_and_readable(options: RunOptions, tmp_path: Path) -> None:
    client = ScriptedModelClient(CONTROL_OK + numeric_run("5.0"))
    report = evaluate(GOAL, client, options, runs=1)
    path = write_report(report, tmp_path / "runs")
    markdown = path.read_text(encoding="utf-8")

    assert path.name.startswith("eval-")
    assert path.suffix == ".md"
    for section in ("# Proofloop evaluation", "## Positive control", "## Aggregate", "## Runs"):
        assert section in markdown
    assert GOAL in markdown
    assert "| # | Run | Status |" in markdown


def test_the_report_refuses_to_claim_significance(options: RunOptions) -> None:
    client = ScriptedModelClient(CONTROL_OK + numeric_run("5.0") * 5)
    markdown = render_report(evaluate(GOAL, client, options, runs=5))

    assert "do not establish" in markdown
    assert "nothing here is a significance test" in markdown
    for overclaim in ("statistically significant", "proves", "guarantees"):
        assert overclaim not in markdown.lower()


def test_the_report_carries_no_host_paths(options: RunOptions) -> None:
    client = ScriptedModelClient(CONTROL_OK + numeric_run("5.0"))
    markdown = render_report(evaluate(GOAL, client, options, runs=1))

    assert str(Path.home()) not in markdown
    assert str(Path.home()).replace("\\", "/") not in markdown


def test_an_empty_report_renders_without_dividing_by_zero() -> None:
    report = EvaluationReport(
        goal="anything",
        model="stub-model",
        started_at="2026-08-23T00:00:00+00:00",
        requested_runs=0,
        control_passed=True,
        control_detail="passed",
        sandbox_root=".",
    )
    stats = metrics(report)

    assert stats["agreement_rate"] is None
    assert stats["average_tokens"] == 0.0
    assert "## Aggregate" in render_report(report)


def test_report_records_carry_status_and_verdict_types(options: RunOptions) -> None:
    client = ScriptedModelClient(CONTROL_OK + numeric_run("5.0"))
    record = evaluate(GOAL, client, options, runs=1).records[0]

    assert record.status is RunStatus.COMPLETED
    assert record.verdict is Verdict.ACCEPT
    assert record.succeeded


def test_the_report_does_not_call_byte_inequality_a_disagreement(options: RunOptions) -> None:
    """Two runs, same computed result, different prose in the file.

    A hash says these differ. Saying they "did not agree on the result" would be the same
    mistake as treating exact string equality as semantic agreement, one level down.
    """
    first = [
        plan(("Write the summary", "write_file")),
        args("write_file", path="summary.md", content="The average is 10.26."),
        answer("Wrote it."),
        verdict("accept", "the file was written"),
    ]
    second = [
        plan(("Write the summary", "write_file")),
        args("write_file", path="summary.md", content="Average price: 10.26"),
        answer("Wrote it."),
        verdict("accept", "the file was written"),
    ]
    client = ScriptedModelClient(CONTROL_OK + first + second)
    markdown = render_report(evaluate(GOAL, client, options, runs=2))

    assert "2 different outcome fingerprints" in markdown
    assert "did not agree on the result" not in markdown
    assert "not whether they agreed" in markdown


def test_evaluation_runs_use_the_configured_approved_rules(
    options: RunOptions, tmp_path: Path
) -> None:
    """An evaluation has to measure the same configuration `run` would use.

    `_run_once` rebuilds RunOptions for each sandbox. When it was first written it
    dropped `mistakes_path`, so every evaluation quietly fell back to the default file
    and `--mistakes` did nothing. The failure was invisible because the default file
    holds no rules.
    """
    mistakes = tmp_path / "MISTAKES.md"
    mistakes.write_text(
        "## 2026-08-23 - A distinctive approved rule\n\nRule:\nUNIQUE-RULE-MARKER\n",
        encoding="utf-8",
    )
    options.mistakes_path = mistakes

    client = ScriptedModelClient(CONTROL_OK + numeric_run("5.0"))
    evaluate(GOAL, client, options, runs=1)

    planner_prompts = [call["user"] for call in client.calls if call["tool"] == "submit_plan"]
    assert len(planner_prompts) == 2, "the control and the one scored run"
    assert all("UNIQUE-RULE-MARKER" in prompt for prompt in planner_prompts)
