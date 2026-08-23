"""A deterministic model client for tests. No network, no API key, no cost."""

from __future__ import annotations

from typing import Any

from proofloop.model_client import ModelUsage, StructuredResponse


class ScriptedModelClient:
    """Returns queued responses in order and asserts each one was asked for.

    The script is a list of (expected_tool_name, data) pairs. If the run asks for a
    different tool than the script expects, the test fails loudly instead of drifting.
    """

    def __init__(self, script: list[tuple[str, dict[str, Any]]], model: str = "stub-model"):
        self.model = model
        self._script = list(script)
        self.calls: list[dict[str, Any]] = []

    def structured(
        self,
        *,
        system: str,
        user: str,
        tool_name: str,
        tool_description: str,
        schema: dict[str, Any],
        timeout: float | None = None,
    ) -> StructuredResponse:
        del tool_description, schema, timeout
        if not self._script:
            raise AssertionError(f"the run asked for {tool_name!r} but the script is empty")
        expected, data = self._script.pop(0)
        if expected != tool_name:
            raise AssertionError(f"script expected {expected!r}, run asked for {tool_name!r}")
        self.calls.append({"tool": tool_name, "system": system, "user": user})
        return StructuredResponse(
            data=data, usage=ModelUsage(input_tokens=100, output_tokens=20)
        )

    @property
    def remaining(self) -> int:
        return len(self._script)


def plan(*steps: tuple[str, str]) -> tuple[str, dict[str, Any]]:
    """A submit_plan response from (objective, tool) pairs."""
    return ("submit_plan", {"steps": [{"objective": o, "tool": t} for o, t in steps]})


def args(tool: str, **arguments: Any) -> tuple[str, dict[str, Any]]:
    """A tool argument response."""
    return (tool, arguments)


def answer(text: str) -> tuple[str, dict[str, Any]]:
    return ("submit_answer", {"answer": text})


def verdict(value: str, reason: str = "stub reason") -> tuple[str, dict[str, Any]]:
    return ("submit_verdict", {"verdict": value, "reason": reason})
