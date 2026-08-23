"""Repeated run evaluation, positive control, and the markdown evaluation report.

The same goal can take a different path on every run. Running it once tells you what
happened once. This runs it several times and reports what varied.

Nothing is scored until a positive control passes through the same harness first. If the
control fails, the harness itself is suspect, and measurements taken with a suspect
instrument are worse than no measurement, because they look like data.
"""

from __future__ import annotations

import hashlib
import shutil
import tempfile
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

from proofloop.audit import AuditLog, Scrubber
from proofloop.model_client import ModelClient
from proofloop.models import RunStatus, RunSummary, Verdict
from proofloop.runner import RunOptions, run_goal

DEFAULT_RUNS = 5

# The control requires the Planner, a registered tool, the Executor, and the Checker, it
# touches no network, and its answer is known. If this cannot get through, nothing can.
#
# It asks for the number alone so the answer is checkable by the same rule that decides
# whether any run is evaluable. An earlier version left the phrasing open and the model
# answered "(12 + 8) / 4 = 5.", which failed the check while the harness was working
# perfectly. A control that fails on wording reports a fault that is not there, which is
# the same disease as a control that passes when the harness is broken.
CONTROL_GOAL = (
    "Calculate (12 + 8) / 4. Report only the resulting number and no other words."
)
CONTROL_EXPECTED = 5.0

HARNESS_SUSPECT = "harness suspect"


class EvaluatedRun(BaseModel):
    """One run of the evaluated goal."""

    index: int
    run_id: str
    status: RunStatus
    verdict: Verdict | None
    answer: str | None
    halted_by: str | None
    total_tokens: int
    estimated_cost_usd: float | None
    fingerprint_kind: str
    fingerprint: str | None

    @property
    def succeeded(self) -> bool:
        return self.status is RunStatus.COMPLETED


class EvaluationReport(BaseModel):
    """Everything one evaluation produced, including the control that gated it."""

    goal: str
    model: str
    started_at: str
    requested_runs: int
    control_passed: bool
    control_detail: str
    sandbox_root: str
    control_tokens: int = 0
    control_cost_usd: float | None = None
    records: list[EvaluatedRun] = []

    @property
    def scored(self) -> bool:
        return self.control_passed


def normalize_answer(answer: str | None) -> str:
    """Collapse whitespace. Nothing else. Case and wording are left alone on purpose,
    because exact answer diversity is meant to count wordings, not meanings."""
    return " ".join((answer or "").split())


def as_number(answer: str | None) -> float | None:
    """The answer as a number when the whole answer is one, otherwise None."""
    text = normalize_answer(answer).rstrip(".").replace(",", "")
    try:
        return float(text)
    except ValueError:
        return None


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def _snapshot(directory: Path) -> dict[str, str]:
    """Relative path to content hash for everything already in a directory."""
    return {
        str(path.relative_to(directory)): _digest(path.read_bytes())
        for path in directory.rglob("*")
        if path.is_file()
    }


def _written_files(directory: Path, before: dict[str, str]) -> list[Path]:
    """Files the run created or changed, found by comparing against the seeded state."""
    return [
        path
        for path in sorted(directory.rglob("*"))
        if path.is_file()
        and before.get(str(path.relative_to(directory))) != _digest(path.read_bytes())
    ]


def compute_fingerprint(answer: str | None, written: list[Path]) -> tuple[str, str | None]:
    """A normalized result representation, when the run is one this version can evaluate.

    Two kinds are supported. A run whose whole answer is a number fingerprints as that
    number. A run that wrote exactly one file fingerprints as a hash of that file. Every
    other run is not evaluable, and reports exact answer diversity only.
    """
    number = as_number(answer)
    if number is not None:
        return "number", repr(number)
    if len(written) == 1:
        return "file", _digest(written[0].read_bytes())
    return "none", None


def _sandbox(root: Path, index: int, seed: Path | None) -> tuple[Path, dict[str, str]]:
    """A fresh workspace per run, seeded from the configured one so runs stay independent."""
    run_dir = root / f"run-{index}"
    run_dir.mkdir(parents=True, exist_ok=True)
    if seed is not None and seed.is_dir():
        for item in seed.iterdir():
            if item.is_file():
                shutil.copy2(item, run_dir / item.name)
    return run_dir, _snapshot(run_dir)


def _run_once(
    goal: str,
    client: ModelClient,
    options: RunOptions,
    index: int,
    root: Path,
) -> tuple[RunSummary, tuple[str, str | None]]:
    run_dir, before = _sandbox(root, index, options.workspace)
    summary = run_goal(
        goal,
        client,
        RunOptions(
            workspace=run_dir,
            log_dir=options.log_dir,
            budget=options.budget,
            registry=options.registry,
            # Carried through deliberately. An evaluation that silently ignored the
            # approved rules would be measuring a different configuration than `run`.
            mistakes_path=options.mistakes_path,
        ),
    )
    return summary, compute_fingerprint(summary.answer, _written_files(run_dir, before))


def _executed_tools(summary: RunSummary) -> list[str]:
    """Which tools actually ran, read back from the run's own audit log."""
    events = AuditLog(Path(summary.log_path)).read_events()
    return [e["tool"] for e in events if e["event"] == "tool_executed"]


def run_positive_control(
    client: ModelClient, options: RunOptions, root: Path
) -> tuple[bool, str, RunSummary]:
    """Put a known problem through the real harness and check the known answer comes back.

    This is a real run. It plans, calls a registered tool, executes, and is checked. Four
    things must hold, and the tool check is there so the control cannot be satisfied by a
    model that simply says the right number without the harness doing any work.

    What it cannot detect: a Checker that accepts everything satisfies all four
    conditions, because the control's expected answer is the correct one and an
    indiscriminate Checker accepts correct answers too. This proves the Checker ran. It
    does not prove the Checker can still reject. Catching that needs a negative control,
    a run with a known wrong answer that the Checker is expected to refuse, which this
    version does not have.
    """
    summary, (kind, value) = _run_once(CONTROL_GOAL, client, options, 0, root)
    if summary.status is not RunStatus.COMPLETED:
        return False, f"control run ended {summary.status}, expected completed", summary
    if summary.verdict is not Verdict.ACCEPT:
        return False, f"control run verdict was {summary.verdict}, expected accept", summary
    tools = _executed_tools(summary)
    if "calc" not in tools:
        return False, (
            f"control run never executed the calc tool. Tools that ran: {tools or 'none'}"
        ), summary
    if kind != "number" or value != repr(CONTROL_EXPECTED):
        return False, (
            f"control answer did not resolve to {CONTROL_EXPECTED}. Got {summary.answer!r}"
        ), summary
    return True, f"control returned {CONTROL_EXPECTED} through the full harness", summary


def evaluate(
    goal: str,
    client: ModelClient,
    options: RunOptions,
    runs: int = DEFAULT_RUNS,
) -> EvaluationReport:
    """Run the control, then the goal `runs` times. Refuse to score if the control fails."""
    root = Path(tempfile.mkdtemp(prefix="proofloop-eval-"))
    control_passed, control_detail, control = run_positive_control(client, options, root)
    report = EvaluationReport(
        goal=goal,
        model=client.model,
        started_at=datetime.now(UTC).isoformat(timespec="seconds"),
        requested_runs=runs,
        control_passed=control_passed,
        control_detail=control_detail,
        sandbox_root=Scrubber().text(str(root)),
        control_tokens=control.usage.total_tokens,
        control_cost_usd=control.usage.estimated_cost_usd,
    )
    if not control_passed:
        # The instrument failed its own check. The requested goal is not run at all,
        # because a number produced here would be reported as if it meant something.
        return report

    for index in range(1, runs + 1):
        summary, (kind, value) = _run_once(goal, client, options, index, root)
        report.records.append(
            EvaluatedRun(
                index=index,
                run_id=summary.run_id,
                status=summary.status,
                verdict=summary.verdict,
                answer=summary.answer,
                halted_by=summary.halted_by,
                total_tokens=summary.usage.total_tokens,
                estimated_cost_usd=summary.usage.estimated_cost_usd,
                fingerprint_kind=kind,
                fingerprint=value,
            )
        )
    return report


def metrics(report: EvaluationReport) -> dict[str, object]:
    """Aggregates over the completed evaluation. Descriptive only."""
    records = report.records
    evaluable = [r for r in records if r.fingerprint_kind != "none"]
    fingerprints = Counter((r.fingerprint_kind, r.fingerprint) for r in evaluable)
    costs = [r.estimated_cost_usd for r in records if r.estimated_cost_usd is not None]
    return {
        "runs": len(records),
        "successful": sum(1 for r in records if r.succeeded),
        "escalated": sum(1 for r in records if r.status is RunStatus.ESCALATED),
        "budget_halts": sum(1 for r in records if r.status is RunStatus.HALTED_BUDGET),
        "failed": sum(1 for r in records if r.status is RunStatus.FAILED),
        "distinct_answers": len({normalize_answer(r.answer) for r in records if r.answer}),
        "evaluable": len(evaluable),
        "distinct_outcomes": len(fingerprints),
        "agreement_rate": (
            fingerprints.most_common(1)[0][1] / len(evaluable) if evaluable else None
        ),
        "average_tokens": (
            sum(r.total_tokens for r in records) / len(records) if records else 0.0
        ),
        "average_cost_usd": (sum(costs) / len(costs) if costs else None),
        "verdicts": Counter(str(r.verdict) for r in records),
    }


def _percent(value: float | None) -> str:
    return "not applicable" if value is None else f"{value * 100:.0f}%"


def _money(value: float | None) -> str:
    return "unknown (no pricing entry)" if value is None else f"${value:.4f}"


def render_report(report: EvaluationReport) -> str:
    """The markdown written to runs/eval-<timestamp>.md."""
    head = [
        "# Proofloop evaluation",
        "",
        f"- Goal: {report.goal}",
        f"- Model: {report.model}",
        f"- Started: {report.started_at}",
        f"- Requested runs: {report.requested_runs}",
        f"- Run sandboxes: {report.sandbox_root}",
        "",
        "## Positive control",
        "",
    ]
    if not report.control_passed:
        head += [
            f"**{HARNESS_SUSPECT}**",
            "",
            f"The control failed: {report.control_detail}",
            "",
            f"Control run cost: {report.control_tokens:,} tokens, "
            f"{_money(report.control_cost_usd)}.",
            "",
            "The control puts a problem with a known answer through the same harness. It "
            "failed, so the harness is not measuring correctly, and the requested goal "
            "was not run. Nothing here is scored. Fix the harness, then evaluate.",
            "",
        ]
        return "\n".join(head)

    head += [
        f"Passed. {report.control_detail}",
        "",
        f"Control run cost: {report.control_tokens:,} tokens, "
        f"{_money(report.control_cost_usd)}. This is spent before the goal is run, on "
        "every evaluation.",
        "",
        "What a passing control does not prove: a Checker that returns accept for "
        "everything passes all four of its conditions, because the control's expected "
        "answer is the correct one. The control detects a harness that produces the "
        "wrong answer. It does not detect a Checker that has stopped rejecting anything.",
        "",
    ]
    stats = metrics(report)
    verdicts = ", ".join(f"{name}: {count}" for name, count in sorted(stats["verdicts"].items()))

    body = [
        "## Aggregate",
        "",
        f"- Successful runs: {stats['successful']} of {stats['runs']}",
        f"- Escalations: {stats['escalated']}",
        f"- Budget halts: {stats['budget_halts']}",
        f"- Failures: {stats['failed']}",
        f"- Checker verdicts: {verdicts or 'none recorded'}",
        f"- Exact answer diversity: {stats['distinct_answers']} distinct normalized answers",
        f"- Evaluable runs: {stats['evaluable']} of {stats['runs']}",
        f"- Distinct outcomes among evaluable runs: {stats['distinct_outcomes']}",
        f"- Outcome agreement: {_percent(stats['agreement_rate'])}",
        f"- Average tokens: {stats['average_tokens']:,.0f}",
        f"- Average estimated cost: {_money(stats['average_cost_usd'])}",
        "",
        "## Runs",
        "",
        "| # | Run | Status | Verdict | Tokens | Est. cost | Outcome | Answer |",
        "| - | --- | ------ | ------- | -----: | --------: | ------- | ------ |",
    ]
    for record in report.records:
        outcome = (
            f"{record.fingerprint_kind} {record.fingerprint}"
            if record.fingerprint
            else "not evaluable"
        )
        answer = normalize_answer(record.answer) or "(none)"
        if len(answer) > 90:
            answer = answer[:90] + "..."
        body.append(
            f"| {record.index} | `{record.run_id}` | {record.status} "
            f"| {record.verdict or '-'} | {record.total_tokens:,} "
            f"| {_money(record.estimated_cost_usd)} | {outcome} | {answer.replace('|', '/')} |"
        )

    body += ["", "## Variation", ""] + _variation(report, stats)
    body += ["", "## Interpretation", ""] + _interpretation(stats, report.requested_runs)
    return "\n".join(head + body)


def _variation(report: EvaluationReport, stats: dict[str, object]) -> list[str]:
    lines = []
    if stats["distinct_answers"] <= 1:
        lines.append("Every run produced the same answer text.")
    else:
        lines.append(
            f"{stats['distinct_answers']} different answer texts appeared across "
            f"{stats['runs']} runs. Wording varying is not the same as the result varying, "
            "which is what the outcome fingerprint is for."
        )
    if stats["evaluable"] == 0:
        lines.append(
            "No run was evaluable, so only exact answer diversity is reported. A run is "
            "evaluable when its whole answer is a number, or when it wrote exactly one file."
        )
    elif stats["distinct_outcomes"] == 1:
        lines.append(f"All {stats['evaluable']} evaluable runs produced the same outcome.")
    else:
        lines.append(
            f"{stats['distinct_outcomes']} different outcome fingerprints appeared among "
            f"{stats['evaluable']} evaluable runs."
        )
        if any(r.fingerprint_kind == "file" for r in report.records):
            lines.append(
                "Read that carefully. A file fingerprint is a hash of the file's bytes, so "
                "two runs that reached the same result and described it in different words "
                "count as two outcomes. This measures whether the runs produced identical "
                "output, not whether they agreed. For a file holding prose, expect them to "
                "differ even when nothing went wrong."
            )
    problems = [r for r in report.records if not r.succeeded]
    if problems:
        lines.append("")
        lines.append("Runs that did not complete:")
        for record in problems:
            reason = f", halted by {record.halted_by}" if record.halted_by else ""
            lines.append(f"- Run {record.index} (`{record.run_id}`): {record.status}{reason}")
    return lines


def _interpretation(stats: dict[str, object], requested: int) -> list[str]:
    return [
        f"{requested} runs describe what these {requested} runs did. They do not establish "
        "a rate, and nothing here is a significance test. A different day, a different "
        "model version, or a different goal can produce a different picture.",
        "",
        "The positive control passed, so the harness was working when these numbers were "
        "taken. That is what the control is for, and it is the only claim it supports.",
    ]


def write_report(report: EvaluationReport, log_dir: Path) -> Path:
    """Write the markdown report and return where it went."""
    log_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = log_dir / f"eval-{stamp}.md"
    path.write_text(render_report(report), encoding="utf-8")
    return path
