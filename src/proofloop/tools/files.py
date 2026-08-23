"""read_file and write_file, contained inside the configured workspace."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from proofloop.tools.registry import RegisteredTool, ToolContext, ToolError

MAX_READ_BYTES = 1_048_576
MAX_WRITE_BYTES = 1_048_576


class ReadFileArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(description="Path inside the workspace, relative to the workspace root.")


class WriteFileArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(description="Path inside the workspace, relative to the workspace root.")
    content: str = Field(description="The full text to write. The file is replaced.")


def resolve_in_workspace(raw_path: str, workspace: Path) -> Path:
    """Return the real path, or raise if it lands outside the workspace.

    Both sides are fully resolved before comparison, so `..` traversal, an absolute
    path, and a symlink pointing out of the workspace all fail the same check. The
    check is on the resolved path, not on the text of the path.
    """
    if not raw_path.strip():
        raise ToolError("path must not be empty")
    root = workspace.resolve()
    candidate = Path(raw_path)
    target = (candidate if candidate.is_absolute() else root / candidate).resolve()
    if target != root and root not in target.parents:
        raise ToolError(f"{raw_path!r} resolves outside the workspace and was rejected")
    return target


def read_file(args: ReadFileArgs, context: ToolContext) -> str:
    """Read a text file from inside the workspace."""
    target = resolve_in_workspace(args.path, context.workspace)
    if not target.is_file():
        raise ToolError(f"{args.path!r} is not a file inside the workspace")
    size = target.stat().st_size
    if size > MAX_READ_BYTES:
        raise ToolError(f"{args.path!r} is {size} bytes, over the {MAX_READ_BYTES} byte read cap")
    try:
        return target.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise ToolError(f"{args.path!r} is not UTF-8 text") from None


def write_file(args: WriteFileArgs, context: ToolContext) -> dict[str, object]:
    """Write a text file inside the workspace, creating parent directories as needed."""
    target = resolve_in_workspace(args.path, context.workspace)
    encoded = args.content.encode("utf-8")
    if len(encoded) > MAX_WRITE_BYTES:
        raise ToolError(f"content is {len(encoded)} bytes, over the {MAX_WRITE_BYTES} byte cap")
    if target.is_dir():
        raise ToolError(f"{args.path!r} is a directory")
    # The parent is inside the workspace because the resolved target is.
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(args.content, encoding="utf-8")
    # Report the workspace relative path. The absolute host path is not the agent's
    # business and would end up in answers and logs.
    relative = target.relative_to(context.workspace.resolve())
    return {"path": relative.as_posix(), "bytes_written": len(encoded)}


READ_TOOL = RegisteredTool(
    name="read_file",
    description="Read a UTF-8 text file from inside the workspace.",
    args_model=ReadFileArgs,
    run=read_file,
)

WRITE_TOOL = RegisteredTool(
    name="write_file",
    description="Write a UTF-8 text file inside the workspace, replacing it if it exists.",
    args_model=WriteFileArgs,
    run=write_file,
)
