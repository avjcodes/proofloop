"""Run orchestration: wires the three lanes together and enforces one corrective re-plan."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from pathlib import Path

from proofloop import checker, planner
from proofloop.audit import AuditLog
from proofloop.budgets import BudgetConfigError, BudgetExceeded, BudgetTracker
from proofloop.executor import Executor
from proofloop.learning import load_approved_rules, record_candidate
from proofloop.model_client import ModelClient, ModelError
from proofloop.models import Goal, RunBudget, RunStatus, RunSummary, RunUsage, Verdict
from proofloop.tools import ToolRegistry, default_registry


def new_run_id() -> str:
    """Short unique run ID. Short enough to type, long enough not to collide in practice."""
    return uuid.uuid4().hex[:8]


@dataclass
class RunOptions:
    """Everything one run needs that is not the goal itself."""

    workspace: Path
    log_dir: Path = Path("runs")
    budget: RunBudget = field(default_factory=RunBudget)
    registry: ToolRegistry | None = None
    mistakes_path: Path | None = Path("MISTAKES.md")


def run_goal(goal_text: str, client: ModelClient, options: RunOptions) -> RunSummary:
    """Plan, execute, check, and allow at most one corrective re-plan. Always returns."""
    run_id = new_run_id()
    goal = Goal(text=goal_text)
    registry = options.registry or default_registry()
    workspace = options.workspace.resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    audit = AuditLog(options.log_dir / f"{run_id}.jsonl")

    audit.event(
        "run_started",
        run_id=run_id,
        goal=goal.text,
        model=client.model,
        workspace=str(workspace),
        tools=registry.names(),
        budget=options.budget.model_dump(),
    )

    try:
        tracker = BudgetTracker(options.budget, client.model)
    except BudgetConfigError as exc:
        audit.event("budget_unenforceable", error=str(exc))
        summary = RunSummary(
            run_id=run_id,
            status=RunStatus.FAILED,
            goal=goal.text,
            model=client.model,
            verdict_reason=str(exc),
            usage=RunUsage(),
            log_path=str(audit.path),
        )
        audit.event("run_completed", **summary.model_dump(exclude={"goal", "log_path"}))
        return summary

    executor = Executor(client, registry, workspace, audit, tracker)
    approved_rules = load_approved_rules(options.mistakes_path)
    if approved_rules:
        audit.event(
            "approved_rules_loaded",
            source=str(options.mistakes_path),
            characters=len(approved_rules),
        )

    def note_lesson(outcome: str, reason: str | None) -> None:
        """Record an observation. This is not policy and nothing reads it back."""
        record_candidate(
            options.log_dir,
            run_id=run_id,
            goal=goal.text,
            outcome=outcome,
            reason=reason or "(no reason given)",
        )
        audit.event("candidate_lesson_recorded", outcome=outcome)

    def finish(
        status: RunStatus,
        *,
        answer: str | None = None,
        verdict: Verdict | None = None,
        reason: str | None = None,
        halted_by: str | None = None,
    ) -> RunSummary:
        tracker.sync_elapsed()
        summary = RunSummary(
            run_id=run_id,
            status=status,
            goal=goal.text,
            model=client.model,
            answer=answer,
            verdict=verdict,
            verdict_reason=reason,
            halted_by=halted_by,
            usage=tracker.usage,
            log_path=str(audit.path),
        )
        # The log path is not logged into the log. You are already reading it.
        audit.event("run_completed", **summary.model_dump(exclude={"goal", "log_path"}))
        return summary

    objection: str | None = None
    answer_so_far: str | None = None
    try:
        while True:
            tracker.guard()
            try:
                plan, response = planner.make_plan(
                    client,
                    goal,
                    registry,
                    max_steps=tracker.steps_remaining,
                    approved_rules=approved_rules,
                    objection=objection,
                    timeout=tracker.remaining_seconds,
                )
            except planner.PlanRejected as exc:
                audit.event("plan_rejected", reason=str(exc), corrected=objection is not None)
                return finish(RunStatus.FAILED, answer=answer_so_far, reason=str(exc))
            except ModelError as exc:
                audit.event("planner_failed", error=str(exc))
                return finish(RunStatus.FAILED, answer=answer_so_far, reason=str(exc))
            tracker.record_model_call(response.usage)
            audit.event(
                "plan_produced",
                corrected=objection is not None,
                steps=[{"objective": s.objective, "tool": s.tool} for s in plan.steps],
            )

            outcome = executor.run(goal, plan)
            answer_so_far = outcome.answer or answer_so_far

            if not outcome.ok:
                objection = outcome.failure
                try:
                    tracker.take_replan()
                except BudgetExceeded as exc:
                    audit.event("escalation", reason=outcome.failure, cause="no_replans_left")
                    note_lesson("escalate", outcome.failure)
                    return finish(
                        RunStatus.ESCALATED, reason=outcome.failure, halted_by=exc.limit_name
                    )
                audit.event("retry_requested", source="executor", objection=objection)
                continue

            tracker.guard()
            try:
                verdict, response = checker.check(
                    client, goal, plan, outcome, timeout=tracker.remaining_seconds
                )
            except ModelError as exc:
                audit.event("checker_failed", error=str(exc))
                return finish(RunStatus.FAILED, answer=outcome.answer, reason=str(exc))
            tracker.record_model_call(response.usage)
            audit.event("checker_verdict", verdict=verdict.verdict, reason=verdict.reason)

            if verdict.verdict is Verdict.ACCEPT:
                return finish(
                    RunStatus.COMPLETED,
                    answer=outcome.answer,
                    verdict=verdict.verdict,
                    reason=verdict.reason,
                )
            if verdict.verdict is Verdict.ESCALATE:
                audit.event("escalation", reason=verdict.reason, cause="checker")
                note_lesson("escalate", verdict.reason)
                return finish(
                    RunStatus.ESCALATED,
                    answer=outcome.answer,
                    verdict=verdict.verdict,
                    reason=verdict.reason,
                )

            # retry. The second one has nowhere to go, so it becomes an escalation.
            try:
                tracker.take_replan()
            except BudgetExceeded as exc:
                audit.event("escalation", reason=verdict.reason, cause="retry_limit")
                note_lesson("escalate", verdict.reason)
                return finish(
                    RunStatus.ESCALATED,
                    answer=outcome.answer,
                    verdict=Verdict.ESCALATE,
                    reason=f"second retry, escalating: {verdict.reason}",
                    halted_by=exc.limit_name,
                )
            audit.event("retry_requested", source="checker", objection=verdict.reason)
            note_lesson("retry", verdict.reason)
            objection = verdict.reason
    except BudgetExceeded as exc:
        audit.event("budget_halt", limit=exc.limit_name, detail=str(exc))
        return finish(
            RunStatus.HALTED_BUDGET,
            answer=answer_so_far,
            reason=str(exc),
            halted_by=exc.limit_name,
        )
