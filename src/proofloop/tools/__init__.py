"""Registered tools. Nothing outside this package is callable by the agent."""

from __future__ import annotations

from proofloop.tools import calc, fetch_url, files, json_query
from proofloop.tools.registry import (
    RegisteredTool,
    ToolContext,
    ToolError,
    ToolRegistry,
    UnknownToolError,
)


def default_registry() -> ToolRegistry:
    """The five tools an agent starts with. This list is the whole allowlist."""
    return ToolRegistry(
        [
            fetch_url.TOOL,
            files.READ_TOOL,
            files.WRITE_TOOL,
            calc.TOOL,
            json_query.TOOL,
        ]
    )


__all__ = [
    "RegisteredTool",
    "ToolContext",
    "ToolError",
    "ToolRegistry",
    "UnknownToolError",
    "default_registry",
]
