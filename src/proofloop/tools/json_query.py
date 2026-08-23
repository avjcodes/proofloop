"""json_query: read one value out of a JSON document using an RFC 6901 JSON Pointer."""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from proofloop.tools.registry import RegisteredTool, ToolContext, ToolError


class JsonQueryArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document: str = Field(description="The JSON document as text.")
    pointer: str = Field(
        description="RFC 6901 JSON Pointer, for example /items/0/price or /metadata/name. "
        "An empty pointer returns the whole document."
    )


def _unescape(token: str) -> str:
    """RFC 6901 escaping. ~1 is / and ~0 is ~, and the order of replacement matters."""
    return token.replace("~1", "/").replace("~0", "~")


def json_query(args: JsonQueryArgs, context: ToolContext) -> Any:
    """Resolve a JSON Pointer against a JSON document."""
    del context
    try:
        document = json.loads(args.document)
    except json.JSONDecodeError as exc:
        raise ToolError(f"document is not valid JSON: {exc.msg} at line {exc.lineno}") from None

    if args.pointer == "":
        return document
    if not args.pointer.startswith("/"):
        raise ToolError("a JSON Pointer must be empty or start with /")

    current = document
    for raw_token in args.pointer.split("/")[1:]:
        token = _unescape(raw_token)
        if isinstance(current, dict):
            if token not in current:
                raise ToolError(f"pointer {args.pointer} failed: no key {token!r}")
            current = current[token]
        elif isinstance(current, list):
            if not token.isdigit():
                raise ToolError(f"pointer {args.pointer} failed: {token!r} is not an array index")
            index = int(token)
            if index >= len(current):
                raise ToolError(f"pointer {args.pointer} failed: index {index} is out of range")
            current = current[index]
        else:
            raise ToolError(f"pointer {args.pointer} failed: {token!r} has no container to index")
    return current


TOOL = RegisteredTool(
    name="json_query",
    description="Read one value from a JSON document using a JSON Pointer such as /items/0/price.",
    args_model=JsonQueryArgs,
    run=json_query,
)
