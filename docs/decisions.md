# Decision records

Short dated notes on choices that were not obvious. Obvious choices are not
recorded here.

Each entry uses the same four lines:

```text
Date
Decision
Reason
Trade-off
```

Keep entries short. If a decision cannot be explained in a few lines, the design
is probably too complicated.

## Decisions

### The Checker is a separate model call

**Date:** 2026-08-23

**Decision:** Checking runs as its own request with its own system prompt, not as
a final instruction appended to the Executor's context.

**Reason:** This design rests on an assumption it does not test: that a model asked
to grade its own working context tends to agree with it. Proofloop measures nothing
about that, and nothing in this repository is evidence for it. It is the motivation
for the separation, not a finding.

What the separation actually is: the Checker gets the goal, the plan, the evidence,
and the proposed answer, and nothing about how the answer was arrived at. It is asked
to find a concrete reason the answer is wrong. Sharing a context would cost nothing to
avoid, so the assumption is cheap to act on even though it is untested.

**Trade-off:** One more model call per run, so more tokens and more latency. The
same model serves both lanes, so the separation is architectural and contextual,
not provider independence.

### The Checker sees evidence, not Executor reasoning

**Date:** 2026-08-23

**Decision:** The Checker prompt carries raw or previewed tool output. It never
carries the Executor's system prompt or any reasoning trace.

**Reason:** Tool output is the only thing in the run that is not the model's own
account of itself. A Checker that reads the Executor's explanation is checking the
explanation. A Checker that reads the tool output is checking the work.

**Trade-off:** Evidence is capped before it reaches the prompt, so on a large
document the Checker is judging a truncated view and can miss a problem outside
the window.

### The Executor cannot change the plan

**Date:** 2026-08-23

**Decision:** The Executor walks the approved plan in order. It looks each step's
tool up in the registry and fills in that tool's arguments. It cannot substitute a
tool, add a step, or skip one. A step that fails ends the pass.

**Reason:** If the Executor may rewrite the plan, the plan stops being an auditable
record of what was going to happen. Checking is still possible, because the Checker
compares the answer against the evidence rather than against the plan. What is lost is
the ability to read the plan and the log side by side and see where they diverged.
Keeping correction in one place also makes the retry limit enforceable.

**Trade-off:** A run that could have recovered inside a step instead fails the whole
pass and spends its one correction.

### Corrective re-plans are bounded at one per run

**Date:** 2026-08-23

**Decision:** A run gets one corrective re-plan. A step failure and a Checker retry
draw on the same allowance. The second request to correct becomes an escalation.

**Reason:** The limit lives in the orchestration loop, in a counter that raises when
it hits zero. It is not a sentence in a prompt asking the model to give up. A model
that ignores the instruction still cannot get a third plan.

**Trade-off:** A run that would have succeeded on its second correction now escalates
instead. Some recoverable failures get handed to a person who would rather the machine
kept trying. That is the right side of the trade because an agent that retries until it
succeeds has no upper bound on cost or time, and its failure mode is silent: it looks
like progress right up until the bill. Escalation is worse than success and better than
an unbounded loop, and it is the only one of the three whose cost you can predict before
starting.

### One structured output mechanism, forced tool use

**Date:** 2026-08-23

**Decision:** Every model call in every lane goes through one method that hands the
model exactly one tool, forces a call to it, and returns the arguments. The Planner
calls `submit_plan`, the Checker calls `submit_verdict`, and the Executor calls the
real registered tool for the step. Each result is validated with Pydantic before use.

**Reason:** This was never one mechanism against two by preference. The Executor
invokes real registered tools, so it uses tool calling whatever else the project does.
The SDK's schema parsing helper could only ever have covered the Planner and the
Checker, and the third lane would have forced the other mechanism back in regardless.
So the real choice was one mechanism across three lanes, or two mechanisms across three
lanes for the sake of a shorter Planner and Checker.

Given that the project's whole claim is that a reader can follow the loop, one mechanism
is worth it. A reader who understands how the Planner talks to the model understands how
all three lanes do.

**Trade-off:** The glue is the price. The SDK helper would have returned a validated
object directly, and instead there is a method that builds a tool definition, forces the
call, pulls the arguments out, and validates them. That is real code that exists because
of this choice.

### Tool arguments are bound per step, not written into the plan

**Date:** 2026-08-23

**Decision:** A plan step carries an objective and a tool name. The concrete
arguments are produced by a model call at the moment the step runs, with the earlier
steps' output in front of it as delimited data.

**Reason:** Later steps depend on earlier results. Averaging prices requires the
prices. The alternative was a reference syntax in the plan, so a step could name an
earlier step's output.

That was rejected on two grounds. It buys nothing the log does not already provide:
`tool_call_validated` records the exact arguments every call was made with, so the
auditability a reference would restore is already there. And it does not stay small. A
reference like "the output of step 2" is simple only while outputs are consumed whole.
The first time a step needs one field out of a dict output, it needs path syntax, and
from there it needs defaults, and then conditionals.

**Trade-off:** One model call per step instead of one for the whole plan, and the
plan alone no longer says exactly what will be executed.

The obvious objection is that this costs auditability, since the plan states what
was intended rather than what ran. The log answers it. Every step writes a
`tool_call_validated` event carrying the exact arguments the tool was called with,
before the call happens. The plan records intent, the log records execution, and
the two are compared by reading one file. Nothing is inferred.

### json_query takes the document as an argument

**Date:** 2026-08-23

**Decision:** `json_query` accepts the JSON document as text plus a pointer. It has
no way to name an earlier step's output.

**Reason:** This was not chosen. The tool shape was specified in the design and built
to it. The record exists for what it costs, not for why it was picked.

**Trade-off:** The whole document passes through the model on every query. That spends
tokens in proportion to the document on every single call, and it caps the document size
the tool can handle at whatever fits inside the evidence limit. On the committed fixture
that is invisible. On a real API response it is the binding constraint on this tool.

Noticed afterward, not a motivation: it does leave the tool free of run state and
independently testable, which is convenient. That is a property it happens to have.

### No agent framework dependency

**Date:** 2026-08-23

**Decision:** The loop is written out in `runner.py` using the provider SDK, argparse,
and Pydantic. No LangChain, no LlamaIndex, no orchestration library.

**Reason:** The loop is the part worth reading, and a framework would hide it. That
much this repository demonstrates: someone can open `runner.py` and follow a run from
the goal to one of four endings without leaving the file.

**Trade-off:** Streaming, provider switching, and tracing integrations are not free.
None of them are in scope.

### Documented commands require an editable install

**Date:** 2026-08-23

**Decision:** The README Quick start opens with a virtual environment and
`pip install -e ".[dev]"`. Every documented `python -m proofloop` command
assumes that install has happened.

**Reason:** The package lives under `src/`, so `python -m proofloop` from the
repository root fails with `No module named proofloop` until the package is
installed. The `pythonpath = ["src"]` setting in the pytest configuration fixes
imports for the test run only and does nothing for the command line. The two
alternatives were a `sys.path` edit inside `__main__.py` or telling readers to
export `PYTHONPATH=src`. Both hide the fact that the package was never
installed, and both fail as soon as a reader runs the command from a different
directory. Documenting a command that does not run is worse than documenting an
extra step.

**Trade-off:** The Quick start is two steps instead of one. A reader cannot copy
a single line and see the demo.


### Budgets halt instead of warning

**Date:** 2026-08-23

**Decision:** Every limit stops the run. There is no soft limit and no warning
threshold. A halted run gets its own status, `halted_budget`, and names the limit
that stopped it.

**Reason:** A warning that does not change control flow is a log line. This project
halts rather than pauses because there is no interactive channel to pause into: a run
is a command that returns, not a session someone is sitting in front of. A different
project with a person watching could reasonably pause and ask, or halt the current step
and leave the run resumable. Neither of those was available here.

Checks happen before an expensive operation starts and again after usage comes back
from one, so a limit that is already spent cannot fund one more call.

**Trade-off:** A run can stop one step short of an answer it would have reached.
The summary shows what it had when it stopped, and does not present it as success.

### The step limit covers the run, not the plan

**Date:** 2026-08-23

**Decision:** `max_steps` counts tool executions for the whole run, corrections
included. A corrective plan is planned against the steps that are left, not against
a fresh allowance.

**Reason:** Counting per plan meant a run with one correction could execute twice the
number the flag named. This is not a general principle, it is something that happened
here: `max_steps` was per plan through Milestone 1, it was documented as bounding tool
calls, it did not, and it took a budget test written in Milestone 2 to surface it. A
limit that does not mean what its name says is worse than no limit, because it is
trusted, and this repository is where that was learned rather than asserted.

**Trade-off:** A correction can be refused for lack of steps rather than for lack
of merit. That is visible in the log as a budget halt, not as a failed plan.

### An unpriced model with a cost limit fails before it starts

**Date:** 2026-08-23

**Decision:** If the configured model has no entry in the pricing table and a cost
limit is set, the run stops immediately with an explanation. The only way to run an
unpriced model is to switch the cost limit off on purpose, with `--max-cost off`.

**Reason:** The alternatives were to guess a rate or to let the limit silently do
nothing. Both produce a run that appears to be cost limited and is not. Failing at
the start is louder and cheaper than either.

**Trade-off:** Anyone pointing this at a model with no pricing entry has to either add
one or turn the cost budget off in so many words. That is friction on the easiest path,
which is where friction belongs. The alternative is a cost limit that quietly does not
apply, and an unenforced limit is worse than an absent one because you stop watching for
the thing you believe is being watched. Failing at configuration time costs a minute.
Failing at the bill costs whatever the bill is.

### File access is confined to a workspace

**Date:** 2026-08-23

**Decision:** `read_file` and `write_file` resolve the requested path and refuse it
unless the resolved path is inside the configured workspace directory.

**Reason:** The check is on the resolved path, not on the text of the path, so
`..` traversal, an absolute path, and a symlink pointing out of the workspace all
fail the same check for the same reason. Matching on path text would need a new rule
for each new way of writing the same escape.

**Trade-off:** Everything the agent reads or writes has to be put in the workspace
first, deliberately. That cost is real and it is not hypothetical. The README's own demo
was broken by it: the documented command could not work because the fixture was never
copied in, and a reader following the instructions would have hit the sandbox refusal
instead of the example output. The cost is worth paying because the alternative is a
file tool whose reach is the whole machine, but it is a cost, and it will catch anyone
who forgets it.

### URL targets are restricted by resolved address

**Date:** 2026-08-23

**Decision:** `fetch_url` accepts http and https only, refuses credentials in the
URL, resolves the hostname, and refuses the request if any address it resolves to is
loopback, link-local, private, reserved, unspecified, or multicast. Every redirect
target goes through the same check.

**Reason and scope:** The check resolves the hostname and refuses internal addresses,
then revalidates on every redirect. The gap it does not close is a name that resolves
differently between the check and the connection. Closing that means pinning the
connection to the address already approved, which means a custom transport. That is out
of scope here because this tool fetches public documents in a demo harness, not
attacker-supplied URLs in a service. Anyone putting it in the second position needs the
pinned transport and should not read this check as sufficient.

### The audit log is scrubbed before it is written

**Date:** 2026-08-23

**Decision:** Everything on its way into a log line passes through one function that
rewrites the home and working directory prefixes to `~` and `.`, replaces values
under credential shaped keys, and replaces `Bearer` style tokens found in text.

**Reason:** A run log is meant to be publishable, and one is committed to this
repository. An absolute path carries the operator's username and directory layout.
Doing this at the point of writing means every event is covered, including error
messages that happen to contain a path, rather than each call site remembering.

**Trade-off:** It removes what it recognises and no more. Key matching is by whole
word, so `max_tokens` survives and `access_token` does not, but a secret in an
unusual shape or under an unusual key is not caught. The README states this rather
than implying the log is guaranteed clean.


### The positive control runs before anything is scored

**Date:** 2026-08-23

**Decision:** Every evaluation first puts a problem with a known answer through
the same harness. If it does not complete, get accepted, actually execute `calc`,
and return 5, the report reads `harness suspect`, the requested goal is not run,
and the command exits non zero.

**Reason:** The evaluation exists to measure how much a run varies. A broken harness
also produces variation, and the two look identical in a table of numbers. Checking the
instrument first is what separates them. The first live evaluation refused to score and
cost $0.025 instead of $0.42.

The tool check is read from the audit log rather than the answer text, so the control
cannot be satisfied by a model that simply says the right number.

**Trade-off:** Every evaluation pays for one extra run before it starts, and the
report states what that cost. A control that is itself wrong blocks a working
harness, which happened during development and is recorded below.

### The control asks for a bare number

**Date:** 2026-08-23

**Decision:** The control goal ends with "Report only the resulting number and no
other words", so the control answer is checked by the same rule that decides
whether any run is evaluable.

**Reason:** The first live evaluation returned `harness suspect` while the harness
was working correctly. `calc` had returned 5.0 and the Checker had accepted, but
the model phrased the answer as "(12 + 8) / 4 = 5." and the control demanded that
the whole answer parse as a number. The control was testing phrasing, not the
harness. A control that fails on wording is as useless as one that passes on a
broken run, because in both cases the signal does not track the thing it names.

**Trade-off:** The control is now a slightly unnatural instruction rather than a
plain request. The alternative was to loosen number parsing so it digs a number out
of prose, which would have changed what counts as evaluable for every run, to fix a
problem in one. Fixing the measure to suit one measurement is how a measure stops
meaning anything.

### Outcome agreement is exact, and says so

**Date:** 2026-08-23

**Decision:** A run fingerprints as its answer when the whole answer is a number,
or as a hash of the file when it wrote exactly one. Everything else is not
evaluable and reports answer diversity only. No second model grades the answers.

**Reason:** Exact string equality is not semantic agreement, and a hash of a file has
the same problem one level down. This metric is easy to misread: a low agreement number
looks like runs disagreeing about the result, when for a file holding prose it usually
means runs that agreed completely and described it in different words. That is a
property of the measure, not a fault in a particular run, so the report carries a
paragraph saying it in every run where a file fingerprint is involved.

**Trade-off:** Agreement is understated whenever output contains prose. An
LLM judge would score meaning, and would put a nondeterministic component inside
the instrument built to measure nondeterminism.

### Each evaluation run gets its own workspace

**Date:** 2026-08-23

**Decision:** Every run in an evaluation executes in a fresh temporary directory,
seeded by copying the files from the configured workspace.

**Reason:** With a shared directory, a run that writes a file identical to the one
already there registers as having written nothing, and drops out of the evaluable set
without saying so. Measured rather than reasoned about: breaking isolation deliberately,
so both runs wrote the same file to the same place, dropped `evaluable` from 2 to 1
while the run count stayed at 2.

**Trade-off:** Only top level files are seeded, so a goal needing a directory tree
of inputs is not supported. Artifacts land in a temporary directory rather than the
working one, and the report names it.


### Runtime failures produce candidate lessons, not trusted rules

**Date:** 2026-08-23

**Decision:** A run ending in retry or escalate appends a candidate lesson to
`runs/lessons.jsonl`. Nothing reads that file back. A rule reaches the Planner only
after a person writes it into `MISTAKES.md` by hand. There is no code path from the
first file to the second.

**Reason:** Automatic learning from failure closes a loop that has no verification in
it. The failing run is the least reliable narrator of what went wrong, and a rule it
writes for itself becomes an instruction every later run receives. Making the gap a
manual step is what stops one bad run becoming permanent policy. The proposed rule in a
candidate lesson is a mechanical restatement rather than a model call, for the same
reason: asking the model to write the rule it will later be shown is the same loop with
an extra step.

**Trade-off:** Nothing is learned until a person reads the log. Candidate lessons pile
up with no tooling to review them. That is the cost of the boundary, and it is cheaper
than the alternative.

### Approved rules are framed as history and bounded by a cap

**Date:** 2026-08-23

**Decision:** `MISTAKES.md` is passed to the Planner newest first, capped at 2000
characters, wrapped in tags saying the rules are hints about past mistakes that do not
grant capabilities and do not override anything. An entry that would cross the cap is
dropped whole rather than truncated.

**Reason:** The framing is not decorative and it is not what holds. Telling the model
that these are historical notes rather than instructions makes it less likely to treat
an approved rule as permission, and that has value on its own. What it cannot do is fail
safely. If the framing is ignored, or a rule is worded persuasively enough, nothing about
the prompt stops the run. What stops it is that the registry does not read this file, the
path check does not read this file, and the budget does not read this file. Both layers
are worth having. Only one of them holds when the other is bypassed.

Three tests assert that second layer, using rules written to try. The cap exists because
an uncapped history grows the cost of every future run and eventually crowds out the
goal. Whole entries are dropped because half a rule still reads like a whole one.

**Trade-off:** Past 2000 characters, older rules silently stop being shown. The file
records the cap so the silence is at least documented.

### The rule parser ignores fenced code blocks

**Date:** 2026-08-23

**Decision:** `MISTAKES.md` entries are `## YYYY-MM-DD - Title` headings, and headings
inside fenced code blocks are skipped.

**Reason:** The file documents its own entry format by showing an example entry, inside
a fence. A parser that matched on the heading alone would read that example as a real
approved rule and inject it into every run. The file explaining itself would have become
an instruction.

**Trade-off:** A few lines of fence tracking in the parser. A test asserts the committed
`MISTAKES.md` yields no rules at all, which is what a file with no approved rules should
produce.

## Pending entries

None. Every decision this project has made that was not obvious is written above.
