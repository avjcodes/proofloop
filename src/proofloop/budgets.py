"""Run budgets for steps, tokens, wall clock, estimated cost, and corrective re-plans.

Every limit here halts the run. None of them warn and continue. The check happens before
an expensive operation starts and again after usage comes back from one, so a limit that
is already spent cannot fund one more call.
"""

from __future__ import annotations

import time

from proofloop.model_client import ModelUsage
from proofloop.models import RunBudget, RunUsage
from proofloop.pricing import PRICES, estimate_cost_usd


class BudgetExceeded(Exception):
    """A limit was reached. The run stops with status halted_budget."""

    def __init__(self, limit_name: str, message: str) -> None:
        super().__init__(message)
        self.limit_name = limit_name


class BudgetConfigError(Exception):
    """The budget cannot be enforced as configured, so the run does not start."""


class BudgetTracker:
    """Holds the limits and the running total, and is the only place they are compared."""

    def __init__(self, budget: RunBudget, model: str, clock: object = None) -> None:
        if budget.max_cost_usd is not None and model not in PRICES:
            # Fail closed. A cost limit on a model with no known price would be
            # unenforceable, and guessing a rate would make the limit a decoration.
            raise BudgetConfigError(
                f"no pricing entry for {model!r}, so the cost limit cannot be enforced. "
                f"Add the model to proofloop.pricing, or disable the cost limit "
                f"explicitly by setting max_cost_usd to None."
            )
        self.budget = budget
        self.model = model
        self.usage = RunUsage()
        self._clock = clock or time.monotonic
        self._started = self._clock()

    # Time

    @property
    def elapsed_seconds(self) -> float:
        return self._clock() - self._started

    @property
    def remaining_seconds(self) -> float:
        return max(0.0, self.budget.max_seconds - self.elapsed_seconds)

    # Consumption

    def record_model_call(self, usage: ModelUsage) -> None:
        """Token counts come from the model. Nothing here estimates them."""
        self.usage.model_calls += 1
        self.usage.input_tokens += usage.input_tokens
        self.usage.output_tokens += usage.output_tokens
        self.usage.estimated_cost_usd = estimate_cost_usd(
            self.model, self.usage.input_tokens, self.usage.output_tokens
        )
        self.sync_elapsed()

    def sync_elapsed(self) -> None:
        self.usage.elapsed_seconds = round(self.elapsed_seconds, 3)

    @property
    def steps_remaining(self) -> int:
        return self.budget.max_steps - self.usage.steps_executed

    def take_step(self) -> None:
        """Consume one tool execution from the run wide step allowance, or halt."""
        if self.steps_remaining <= 0:
            raise BudgetExceeded(
                "max_steps",
                f"{self.usage.steps_executed} steps executed, the run limit is "
                f"{self.budget.max_steps}",
            )
        self.usage.steps_executed += 1

    @property
    def replans_remaining(self) -> int:
        return self.budget.max_replans - self.usage.replans

    def take_replan(self) -> None:
        """Consume one corrective re-plan, or raise. This is the structural retry limit."""
        if self.replans_remaining <= 0:
            raise BudgetExceeded(
                "max_replans",
                f"already used {self.usage.replans} corrective re-plans, "
                f"the limit is {self.budget.max_replans}",
            )
        self.usage.replans += 1

    # Gate

    def guard(self) -> None:
        """Raise if any limit is spent. Called before anything expensive begins.

        Cost is checked first on purpose. The estimate is derived from the token count,
        so a run that blows through both would otherwise always be reported as halted by
        max_tokens, and the cost limit, which is the one a person sets to protect money,
        would never be the thing named. The first limit raised is the one reported.
        """
        self.sync_elapsed()
        cost = self.usage.estimated_cost_usd
        if self.budget.max_cost_usd is not None and cost is not None:
            if cost >= self.budget.max_cost_usd:
                raise BudgetExceeded(
                    "max_cost_usd",
                    f"estimated cost ${cost:.4f} reached the limit of "
                    f"${self.budget.max_cost_usd:.4f}",
                )
        if self.usage.total_tokens >= self.budget.max_tokens:
            raise BudgetExceeded(
                "max_tokens",
                f"{self.usage.total_tokens} tokens used, the limit is {self.budget.max_tokens}",
            )
        if self.elapsed_seconds >= self.budget.max_seconds:
            raise BudgetExceeded(
                "max_seconds",
                f"{self.usage.elapsed_seconds} seconds elapsed, the limit is "
                f"{self.budget.max_seconds}",
            )
        if self.steps_remaining <= 0:
            raise BudgetExceeded(
                "max_steps",
                f"{self.usage.steps_executed} steps executed, the run limit is "
                f"{self.budget.max_steps}",
            )
