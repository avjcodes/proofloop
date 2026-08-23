"""The explicit tool registry and the validated execution boundary."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from proofloop.audit import preview
from proofloop.models import describe_validation_error


class ToolError(Exception):
    """A tool refused or failed. Carries a message safe to show the model."""


class UnknownToolError(ToolError):
    """A call named a tool that is not registered. This is the boundary doing its job."""


@dataclass(frozen=True)
class ToolContext:
    """Everything a tool is allowed to know about the run it belongs to.

    `deadline_seconds` is the run's remaining wall clock allowance at the moment this
    call starts. A tool that waits on the network must not wait past it.
    """

    workspace: Path
    deadline_seconds: float | None = None


@dataclass(frozen=True)
class RegisteredTool:
    """One callable tool with its argument model."""

    name: str
    description: str
    args_model: type[BaseModel]
    run: Callable[[Any, ToolContext], Any]

    def schema(self) -> dict[str, Any]:
        return self.args_model.model_json_schema()


class ToolRegistry:
    """Holds the tools an agent may call, and is the only place a call can be made.

    Nothing reaches a tool function without passing through `call`: the name must be
    registered and the arguments must validate against that tool's model first. This
    holds whatever the model was told, and whatever a fetched document tried to say.
    """

    def __init__(self, tools: list[RegisteredTool]) -> None:
        self._tools = {tool.name: tool for tool in tools}

    def names(self) -> list[str]:
        return sorted(self._tools)

    def get(self, name: str) -> RegisteredTool:
        try:
            return self._tools[name]
        except KeyError:
            raise UnknownToolError(
                f"{name!r} is not a registered tool. Registered tools: {', '.join(self.names())}"
            ) from None

    def describe(self) -> str:
        """The tool list handed to the Planner. Names here are the only legal names."""
        lines = []
        for name in self.names():
            tool = self._tools[name]
            fields = ", ".join(tool.args_model.model_fields)
            lines.append(f"- {name}({fields}): {tool.description}")
        return "\n".join(lines)

    def call(self, name: str, raw_arguments: dict[str, Any], context: ToolContext) -> Any:
        """Validate and execute. Raises UnknownToolError or ToolError. Never returns junk."""
        tool = self.get(name)
        try:
            arguments = tool.args_model.model_validate(raw_arguments)
        except ValidationError as exc:
            raise ToolError(
                f"arguments for {name} did not validate: {describe_validation_error(exc)}"
            ) from None
        return tool.run(arguments, context)


def result_preview(value: Any) -> tuple[str, int]:
    """A capped preview and the byte size of a tool result."""
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    return preview(value), len(text.encode("utf-8"))
