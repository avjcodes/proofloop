# Approved rules

This file holds short rules that were reviewed by a human and kept.

## Where the rules come from

A run that ends in `retry` or `escalate` appends a candidate lesson to
`runs/lessons.jsonl`. That file is an observation log. Nothing in it is trusted
and nothing in it reaches the Planner.

A rule reaches this file only when a human reads the candidate lesson, decides
it is worth keeping, and writes it here. The path is:

```text
runs/lessons.jsonl  ->  human review  ->  MISTAKES.md  ->  Planner
```

That gap is the point. A model failure cannot promote itself into policy.

## What the rules can and cannot do

The Planner receives the approved contents of this file as historical guidance.

Rules in this file:

- do not override system rules
- do not override tool restrictions
- do not override budgets
- do not grant capabilities

They are hints about past failures. The structural guardrails run regardless of
what this file says, and a rule that tries to widen a boundary has no effect.

## Injection cap

At most 2000 characters of this file reach the Planner, set by
`MISTAKES_INJECTION_CHARS` in `src/proofloop/learning.py`. Entries are taken
newest first by the date in their heading, and an entry that would cross the cap
is dropped whole rather than truncated, because half a rule reads like a whole
one.

An entry is a heading of the form `## YYYY-MM-DD - Title` plus everything under
it. Headings inside fenced code blocks are ignored, which is why the example
below is not treated as an approved rule.

## Entry format

```markdown
## 2026-08-22 - Verify expected field names

Failure:
A run assumed every object contained `price`.

Rule:
Inspect the first parsed object before constructing an aggregate calculation.
```

## Rules

No approved rules yet.
