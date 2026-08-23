"""Typed domain models for goals, plans, tool calls, verdicts, budgets, and run summaries."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError


def describe_validation_error(exc: ValidationError) -> str:
    """One readable line naming the field and the problem, never the offending value.

    The value is left out on purpose. Validation failures are logged and shown, and the
    value that failed can be a fetched document or anything else the run picked up.
    """
    first = exc.errors()[0]
    location = ".".join(str(part) for part in first["loc"]) or "(root)"
    extra = f" (and {exc.error_count() - 1} more)" if exc.error_count() > 1 else ""
    return f"{location}: {first['msg']}{extra}"


class RunStatus(StrEnum):
    """How a run ended."""

    COMPLETED = "completed"
    ESCALATED = "escalated"
    HALTED_BUDGET = "halted_budget"
    FAILED = "failed"


class Verdict(StrEnum):
    """The Checker's three allowed answers."""

    ACCEPT = "accept"
    RETRY = "retry"
    ESCALATE = "escalate"


class Goal(BaseModel):
    """What the user asked for, unchanged for the life of the run."""

    text: str


class PlanStep(BaseModel):
    """One step of a plan. `tool` must name a registered tool."""

    model_config = ConfigDict(extra="forbid")

    objective: str = Field(description="What this step should achieve, in one sentence.")
    tool: str = Field(description="The name of the registered tool this step uses.")


class Plan(BaseModel):
    """An ordered plan produced by the Planner."""

    model_config = ConfigDict(extra="forbid")

    steps: list[PlanStep] = Field(description="The ordered steps, shortest plan that works.")


class ProposedAnswer(BaseModel):
    """The Executor's proposed final answer, built from the evidence it gathered."""

    model_config = ConfigDict(extra="forbid")

    answer: str = Field(description="The final answer to the goal, stated plainly.")


class CheckerVerdict(BaseModel):
    """The Checker's decision plus a one line reason. No reasoning trace."""

    model_config = ConfigDict(extra="forbid")

    verdict: Verdict = Field(description="One of accept, retry, or escalate.")
    reason: str = Field(description="One short sentence. State the concrete problem or finding.")


class ToolCall(BaseModel):
    """A validated call about to cross the execution boundary."""

    step_index: int
    tool: str
    arguments: dict[str, Any]


class ToolResult(BaseModel):
    """The outcome of one tool call. `preview` is what prompts and logs are allowed to see."""

    tool: str
    ok: bool
    value: Any = None
    error: str | None = None
    preview: str = ""
    size_bytes: int = 0


class RunBudget(BaseModel):
    """Limits that bound a run. Every one of these halts the run. None of them warn.

    `max_steps` counts tool executions across the whole run, including any executed
    during a correction. It is not a per-plan allowance.

    `max_cost_usd` of None means the cost limit is switched off on purpose. It is the
    only way to run a model that has no pricing entry, because an unpriced model
    cannot be held to a cost limit and Proofloop will not assume a rate.
    """

    model_config = ConfigDict(extra="forbid")

    max_steps: int = Field(default=6, gt=0)
    max_replans: int = Field(default=1, ge=0)
    max_tokens: int = Field(default=60_000, gt=0)
    max_seconds: float = Field(default=300.0, gt=0)
    max_cost_usd: float | None = Field(default=1.00, gt=0)


class RunUsage(BaseModel):
    """What the run actually spent."""

    model_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    steps_executed: int = 0
    replans: int = 0
    elapsed_seconds: float = 0.0
    estimated_cost_usd: float | None = None

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


class RunSummary(BaseModel):
    """The human readable and machine readable result of one run."""

    run_id: str
    status: RunStatus
    goal: str
    model: str
    answer: str | None = None
    verdict: Verdict | None = None
    verdict_reason: str | None = None
    halted_by: str | None = None
    usage: RunUsage
    log_path: str

    def render(self) -> str:
        """The end of run summary printed to the terminal."""
        cost = self.usage.estimated_cost_usd
        if cost is not None:
            cost_line = f"${cost:.4f}"
        elif self.usage.model_calls == 0:
            cost_line = "$0.0000 (no model call was made)"
        else:
            cost_line = f"unknown (no pricing entry for {self.model})"
        lines = [
            f"Run {self.run_id}",
            f"status: {self.status}",
            f"steps: {self.usage.steps_executed}",
            f"checker: {self.verdict or 'not reached'}",
            f"tokens: {self.usage.total_tokens:,}",
            f"estimated cost: {cost_line}",
            f"log: {self.log_path}",
        ]
        if self.halted_by:
            lines.insert(2, f"halted by: {self.halted_by}")
        if self.verdict_reason:
            lines.append(f"reason: {self.verdict_reason}")
        if self.answer:
            lines.append("")
            lines.append(f"answer: {self.answer}")
        return "\n".join(lines)
