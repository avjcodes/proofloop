"""Failure learning: candidate lessons at runtime, approved rules in MISTAKES.md.

There are two layers here and the gap between them is the point.

A run that ends in retry or escalate appends a candidate lesson to
`runs/lessons.jsonl`. That file is an observation log. Nothing reads it back into a
prompt, and nothing in it reaches the Planner.

A rule reaches the Planner only after a human reads a candidate lesson, decides it is
worth keeping, and writes it into `MISTAKES.md` by hand. There is no code path from the
first file to the second. A model failure cannot promote itself into policy.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

LESSONS_FILENAME = "lessons.jsonl"

# How much of MISTAKES.md the Planner is allowed to see. Approved rules are history, not
# instructions, and an unbounded block of history would crowd out the actual goal and
# grow the cost of every run forever. Newest entries win when the cap is reached.
MISTAKES_INJECTION_CHARS = 2000

# `## 2026-08-22 - Verify expected field names`
_ENTRY = re.compile(r"^##[ \t]+(\d{4}-\d{2}-\d{2})[ \t]*-[ \t]*(.+)$")
_FENCE = re.compile(r"^\s*(```|~~~)")


class CandidateLesson(BaseModel):
    """One observation from a run that did not go well. Not policy. Not trusted."""

    recorded_at: str
    run_id: str
    goal: str
    outcome: str
    reason: str
    proposed_rule: str


def propose_rule(reason: str) -> str:
    """Turn a Checker objection into a suggested rule, mechanically.

    Deliberately not a model call. Asking a model to write the rule that gets shown to
    the model on later runs is how a bad run writes its own policy, and the whole design
    here is that a human stands between the two. A restatement is enough for a person to
    read, edit, and decide on.
    """
    trimmed = " ".join(reason.split()).rstrip(".")
    return f"Before finishing, confirm this does not apply: {trimmed}." if trimmed else ""


def record_candidate(
    log_dir: Path, *, run_id: str, goal: str, outcome: str, reason: str
) -> CandidateLesson:
    """Append one candidate lesson to runs/lessons.jsonl and return it."""
    lesson = CandidateLesson(
        recorded_at=datetime.now(UTC).isoformat(timespec="seconds"),
        run_id=run_id,
        goal=goal,
        outcome=outcome,
        reason=reason,
        proposed_rule=propose_rule(reason),
    )
    log_dir.mkdir(parents=True, exist_ok=True)
    with (log_dir / LESSONS_FILENAME).open("a", encoding="utf-8") as handle:
        handle.write(lesson.model_dump_json() + "\n")
    return lesson


def parse_entries(markdown: str) -> list[tuple[str, str]]:
    """Approved rules from MISTAKES.md as (date, text), newest first.

    An entry is a `## YYYY-MM-DD - Title` heading and everything under it. Fenced code
    blocks are skipped, because the file documents its own entry format inside a fence
    and a naive parse would treat that example as a real approved rule.
    """
    entries: list[tuple[str, str]] = []
    current: list[str] = []
    date = ""
    in_fence = False
    for line in markdown.splitlines():
        if _FENCE.match(line):
            in_fence = not in_fence
        if not in_fence:
            match = _ENTRY.match(line)
            if match:
                if date:
                    entries.append((date, "\n".join(current).strip()))
                date, current = match.group(1), [line.strip()]
                continue
        if date:
            current.append(line)
    if date:
        entries.append((date, "\n".join(current).strip()))
    return sorted(entries, key=lambda entry: entry[0], reverse=True)


def load_approved_rules(path: Path | None, cap: int = MISTAKES_INJECTION_CHARS) -> str:
    """The approved rules the Planner may see, newest first, capped.

    Returns an empty string when the file is missing or holds no entries, which is the
    normal state. An entry that would cross the cap is dropped whole, so the Planner
    never receives half a rule.
    """
    if path is None or not path.is_file():
        return ""
    kept: list[str] = []
    used = 0
    for _, text in parse_entries(path.read_text(encoding="utf-8")):
        if used + len(text) > cap:
            continue
        kept.append(text)
        used += len(text) + 2
    return "\n\n".join(kept)


__all__ = [
    "LESSONS_FILENAME",
    "MISTAKES_INJECTION_CHARS",
    "CandidateLesson",
    "load_approved_rules",
    "parse_entries",
    "propose_rule",
    "record_candidate",
]
