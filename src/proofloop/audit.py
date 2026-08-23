"""JSONL audit log: one event per significant state transition, with capped previews."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# Previews exist so a log line stays readable. Whole fetched documents never go in the log.
PREVIEW_CHARS = 300

# A value under one of these key names is replaced outright. Matching is on the key, so
# it does not depend on recognising what a credential looks like.
#
# Matching is by whole word, not substring. `max_tokens` and `input_tokens` are counters
# and must survive; `token` and `access_token` are credentials and must not.
SECRET_KEY_NAMES = (
    "authorization",
    "auth",
    "api_key",
    "apikey",
    "token",
    "access_token",
    "refresh_token",
    "secret",
    "password",
    "passwd",
    "credential",
    "credentials",
)

# Anything named `<something>_key` is treated as a credential: `session_key`,
# `private_key`, `signing_key`. This will also catch a `sort_key` or a `cache_key` if one
# ever appears. Losing a sort order from a log line is cheaper than publishing a key.
SECRET_KEY_SUFFIXES = ("_key",)

REDACTED = "[redacted]"

# Best effort patterns for credentials that arrive inside a string rather than under a
# key of their own. This catches the common shapes and nothing more. It is not a
# guarantee that no secret can reach the log.
_AUTH_SCHEME = re.compile(r"\b(Bearer|Basic|Token)\s+\S+", re.IGNORECASE)
_KEY_LIKE = re.compile(r"\bsk-[A-Za-z0-9_-]{16,}")


def preview(value: Any, limit: int = PREVIEW_CHARS) -> str:
    """A short single line rendering of any value, truncated with an explicit marker."""
    if isinstance(value, str):
        text = value
    else:
        try:
            text = json.dumps(value, default=str)
        except (TypeError, ValueError):
            text = str(value)
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return f"{text[:limit]}... [truncated, {len(text)} chars total]"


class Scrubber:
    """Removes host paths and obvious credentials from anything on its way to the log.

    Two jobs. Local filesystem prefixes become `.` or `~`, so a published run does not
    carry the operator's username or directory layout. Values under credential shaped
    keys are replaced, and two common inline credential shapes are matched in text.

    The limit is worth stating plainly: this removes what it recognises. A secret in an
    unusual shape, under an unusual key, inside a fetched document, is not recognised.
    """

    def __init__(self, cwd: Path | None = None, home: Path | None = None) -> None:
        roots = []
        for label, root in (
            (".", (cwd or Path.cwd()).resolve()),
            ("~", (home or Path.home()).resolve()),
        ):
            text = str(root)
            # Both separators, because paths reach the log from several directions.
            roots.append((text, label))
            roots.append((text.replace("\\", "/"), label))
        # Longest first, so the more specific root wins when one contains the other.
        self._roots = sorted(set(roots), key=lambda pair: len(pair[0]), reverse=True)

    def text(self, value: str) -> str:
        for root, label in self._roots:
            value = value.replace(root, label)
        value = _AUTH_SCHEME.sub(lambda m: f"{m.group(1)} {REDACTED}", value)
        return _KEY_LIKE.sub(REDACTED, value)

    def value(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, dict):
            return {
                key: REDACTED if _is_secret_key(key) else self.value(item)
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [self.value(item) for item in value]
        return value


def _is_secret_key(key: Any) -> bool:
    """True when the key names a credential rather than merely containing the word.

    Matching is on the whole name or on a trailing word, never on a leading one.
    `access_token` is a credential and `token_budget` is a limit; `api_key` is a
    credential and `max_tokens` is a counter. Redacting a counter hides the numbers a
    budget is audited by, which is its own kind of failure.
    """
    normalized = str(key).lower().replace("-", "_").replace(" ", "_")
    if normalized.endswith(SECRET_KEY_SUFFIXES):
        return True
    return any(normalized == name or normalized.endswith(f"_{name}") for name in SECRET_KEY_NAMES)


class AuditLog:
    """Appends one JSON object per event to runs/<run-id>.jsonl."""

    def __init__(self, path: Path, scrubber: Scrubber | None = None) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.scrubber = scrubber or Scrubber()

    def event(self, kind: str, **fields: Any) -> None:
        record = {
            "ts": datetime.now(UTC).isoformat(timespec="seconds"),
            "event": kind,
            **self.scrubber.value(fields),
        }
        line = json.dumps(record, default=str, ensure_ascii=False)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    def read_events(self) -> list[dict[str, Any]]:
        """Read the events back. Used by tests and by the run summary."""
        if not self.path.exists():
            return []
        with self.path.open(encoding="utf-8") as handle:
            return [json.loads(line) for line in handle if line.strip()]
