# Module audit

Date: 2026-08-23

One question asked of every module: is anything in here unnecessary. Recorded so the
answer is a record rather than a recollection, including where the answer was no.

Method: a script walked every function and class defined under `src/`, counted references
across `src/` and `tests/` while ignoring `__all__` re-exports, and flagged anything with
no use outside its own definition. Then each module was read against the requirements it
exists to satisfy.

## Findings acted on

**`learning.py`: `read_candidates` and `lessons_path` removed.** Both were referenced only
by tests. `read_candidates` read `runs/lessons.jsonl` back into validated models and
`lessons_path` joined a filename. Nothing Proofloop ships called either, which is
consistent with the design (nothing may read that file back into a prompt) but meant they
were test scaffolding living in production code. Both moved into `tests/test_learning.py`,
where the reader now carries a comment explaining why nothing in `src/` reads that file.
Removed 12 code lines.

**`learning.py`: `to_json` removed during Milestone 4.** Written as a helper "for the CLI
when showing candidates back to a person", for a CLI command that does not exist. Caught
before the audit and recorded here for completeness.

**`tools/registry.py`: `_first_problem` merged away.** It was a near copy of the same
logic in `model_client.py`. Both now call `describe_validation_error` in `models.py`. This
also improved a real error message: a plan that failed validation used to report
"1 problems" and now reports "steps: Field required".

After these, the scan reports no unused and no test-only names in `src/`.

## Module by module

| Module | Code lines | Necessary | Note |
| --- | ---: | --- | --- |
| `__init__.py` | 0 | yes | Package docstring only. |
| `__main__.py` | 2 | yes | `python -m proofloop` entry point. |
| `models.py` | 96 | yes | The typed vocabulary. Every model is constructed somewhere and most cross a boundary. `RunSummary.render` is the terminal output. |
| `model_client.py` | 90 | yes | The whole model boundary. Removing it means Anthropic response objects in three lanes and no stub for tests. |
| `pricing.py` | 17 | yes | Section 13 wants pricing in one explicit place with a review date. Folding it into `budgets.py` was considered and rejected: it would hide the one table a reader should check first. |
| `budgets.py` | 86 | yes | Five limits, the fail-closed cost check, and the tracker. |
| `audit.py` | 85 | yes | JSONL writer, preview capping, and the scrubber. The scrubber is the largest part and is what makes a run log publishable. |
| `planner.py` | 76 | yes | Prompt, plan validation, and the approved-rules framing. `validate_plan` is separate from `make_plan` because the runner needs to reject a plan without producing one. |
| `executor.py` | 148 | yes | Step loop, argument binding, evidence formatting, answer composition. The largest single piece is `format_evidence`, which is what makes retrieved content delimited data rather than instructions. |
| `checker.py` | 47 | yes | The smallest lane, which is the right size for it. |
| `runner.py` | 182 | yes | The loop. Long because every exit is explicit and named rather than collapsed into shared cleanup. That is deliberate and is the thing a reviewer reads first. |
| `learning.py` | 68 | yes | Candidate log, entry parser, capped injection. The fence handling in `parse_entries` looks like an edge case and is not: without it the file's own format example is injected as a rule. |
| `evaluation.py` | 317 | yes, with a caveat | The largest module. Roughly 120 lines are the markdown report, which section 17 requires in that shape. The rest is the control, isolation, fingerprinting, and metrics. Nothing here is beyond sections 15 to 17. See below. |
| `cli.py` | 161 | yes | Argparse is verbose. `add_shared_options` exists so `run` and `eval` cannot drift, which is cheaper than duplicating ten flags. |
| `tools/registry.py` | 52 | yes | The execution boundary. |
| `tools/calc.py` | 49 | yes | AST evaluator and its rejections. |
| `tools/json_query.py` | 47 | yes | Pointer resolution and its rejections. |
| `tools/files.py` | 55 | yes | Containment plus the two tools. |
| `tools/fetch_url.py` | 92 | yes | Scheme, credential, address, redirect, size, and timeout checks. The largest tool because it has the most ways to be wrong. |
| `tools/__init__.py` | 27 | yes | The registry builder and the re-exports. This is the allowlist. |

## The one caveat

`evaluation.py` at 317 code lines is 19 percent of the project for one command. It is not
bloated for what it does, and the alternative considered was compressing `render_report`
into a template, worth about 40 lines at a real cost in readability. That was rejected.

The honest statement is that a document generator costs lines and this one is carrying a
requirement list of eight report sections. If it grows further it should be split, but
splitting it now would create two modules where the work is genuinely one job.

## What this audit does not cover

It asks whether code is unnecessary. It does not ask whether code is correct, which is
what the tests are for, or whether the design is right, which is what `docs/decisions.md`
records.
