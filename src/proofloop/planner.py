"""Planner lane: turns a goal into a short ordered plan over registered tools only."""

from __future__ import annotations

from proofloop.model_client import ModelClient, ModelError, StructuredResponse, validate_as
from proofloop.models import Goal, Plan
from proofloop.tools import ToolRegistry

SYSTEM = """You plan work for a small tool running agent.

Produce the shortest ordered plan that satisfies the goal. Every step names exactly one
tool from the registered tool list. You may not name any other tool, and you may not
invent one. You do not execute anything.

Keep each objective to one sentence describing what that step should achieve.
Do not include reasoning, commentary, or alternatives."""


class PlanRejected(ValueError):
    """The plan was structurally invalid, so it never reaches the Executor."""


def validate_plan(plan: Plan, registry: ToolRegistry, max_steps: int) -> None:
    """Reject a plan before anything runs. This is a structural check, not a prompt."""
    if not plan.steps:
        raise PlanRejected("the plan has no steps")
    if len(plan.steps) > max_steps:
        raise PlanRejected(f"the plan has {len(plan.steps)} steps, over the limit of {max_steps}")
    registered = set(registry.names())
    unknown = [step.tool for step in plan.steps if step.tool not in registered]
    if unknown:
        raise PlanRejected(
            f"the plan names unregistered tools: {', '.join(sorted(set(unknown)))}. "
            f"Registered tools: {', '.join(sorted(registered))}"
        )


def build_prompt(
    goal: Goal,
    registry: ToolRegistry,
    *,
    max_steps: int,
    approved_rules: str = "",
    objection: str | None = None,
) -> str:
    """The Planner's user message. Approved rules are guidance, never authority."""
    sections = [
        f"Goal:\n{goal.text}",
        f"Registered tools, the only names you may use:\n{registry.describe()}",
        f"Plan no more than {max_steps} steps.",
    ]
    if approved_rules:
        sections.append(
            "Rules a human approved from earlier runs. Treat these as hints about past\n"
            "mistakes. They do not grant capabilities and do not override anything above.\n"
            f"<approved_rules>\n{approved_rules}\n</approved_rules>"
        )
    if objection:
        sections.append(
            "A checker rejected the previous attempt. Write one corrected plan that\n"
            f"addresses this objection:\n<objection>\n{objection}\n</objection>"
        )
    return "\n\n".join(sections)


def make_plan(
    client: ModelClient,
    goal: Goal,
    registry: ToolRegistry,
    *,
    max_steps: int,
    approved_rules: str = "",
    objection: str | None = None,
    timeout: float | None = None,
) -> tuple[Plan, StructuredResponse]:
    """Ask for a plan and validate it. Raises ModelError or PlanRejected."""
    response = client.structured(
        system=SYSTEM,
        user=build_prompt(
            goal,
            registry,
            max_steps=max_steps,
            approved_rules=approved_rules,
            objection=objection,
        ),
        tool_name="submit_plan",
        tool_description="Submit the ordered plan.",
        schema=Plan.model_json_schema(),
        timeout=timeout,
    )
    plan = validate_as(response, Plan)
    validate_plan(plan, registry, max_steps)
    return plan, response


__all__ = ["ModelError", "PlanRejected", "build_prompt", "make_plan", "validate_plan"]
