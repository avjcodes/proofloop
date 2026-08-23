"""The README is checked against the artifacts it quotes.

Every number the README states about a real run has to come from a committed file. If
someone regenerates an evaluation and updates one file but not the other, these fail.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
README = REPO_ROOT / "README.md"
EXAMPLE_EVAL = REPO_ROOT / "examples" / "example-eval.md"
EXAMPLE_RUN = REPO_ROOT / "examples" / "example-run.jsonl"


def readme() -> str:
    return README.read_text(encoding="utf-8")


def quoted_block(anchor: str, lang: str = "text") -> list[str]:
    """The lines of the first fenced block of `lang` after `anchor`.

    Language aware on purpose. Several sections put a bash command directly above the
    output it produces, and a finder that grabbed the first fence of any kind would
    compare the command against the artifact.
    """
    text = readme()
    fence = text.index(f"```{lang}", text.index(anchor))
    body_start = text.index("\n", fence) + 1
    body_end = text.index("```", body_start)
    return [line for line in text[body_start:body_end].splitlines() if line.strip()]


def test_the_quoted_metrics_come_from_the_committed_example() -> None:
    """Line for line. The README may not state a number the example does not contain."""
    example = EXAMPLE_EVAL.read_text(encoding="utf-8").splitlines()
    quoted = quoted_block("### What it actually found")

    assert quoted, "the README quotes an evaluation result"
    for line in quoted:
        assert f"- {line}" in example, f"README quotes {line!r}, which is not in the example"


def test_the_readme_agrees_with_the_example_on_repeated_outcomes() -> None:
    """The README says two of five runs wrote byte-identical files. Count them."""
    hashes = re.findall(r"file ([0-9a-f]{16})", EXAMPLE_EVAL.read_text(encoding="utf-8"))

    assert len(hashes) == 5
    assert len(set(hashes)) == 4
    assert max(hashes.count(value) for value in hashes) == 2
    assert "Two of the five wrote byte-identical summary files" in readme()


def test_the_committed_examples_carry_no_host_paths() -> None:
    home = str(Path.home())
    for path in (EXAMPLE_EVAL, EXAMPLE_RUN):
        text = path.read_text(encoding="utf-8")
        assert home not in text, f"{path.name} contains a home directory path"
        assert home.replace("\\", "/") not in text
        assert Path.home().name not in text, f"{path.name} contains a username"


def test_the_example_evaluation_records_a_passing_control() -> None:
    """A committed example of a scored evaluation has to be one that was allowed to score."""
    text = EXAMPLE_EVAL.read_text(encoding="utf-8")

    assert "## Positive control" in text
    assert "harness suspect" not in text
    assert "## Aggregate" in text
    assert "does not detect a Checker that has stopped rejecting anything" in text


def test_the_guardrail_table_names_tests_that_exist() -> None:
    """A row promising a test that does not exist is a claim the code does not support."""
    rows = re.findall(r"^\| .+ \| .+ \| `(test_[a-z0-9_]+)` \|$", readme(), re.MULTILINE)
    assert len(rows) >= 16, "the guardrail table still has its rows"

    defined = set()
    for path in (REPO_ROOT / "tests").glob("test_*.py"):
        source = path.read_text(encoding="utf-8")
        defined |= set(re.findall(r"^def (test_[a-z0-9_]+)", source, re.MULTILINE))

    missing = sorted(set(rows) - defined)
    assert not missing, f"the guardrails table names tests that do not exist: {missing}"


def test_the_readme_has_no_unfinished_markers() -> None:
    """The markers are assembled at runtime so this file does not contain them itself."""
    marker = "TO" + "DO"
    assert marker not in readme()
    assert "<!" + "--" not in readme(), "no leftover placeholder comments"


@pytest.mark.parametrize(
    "path", [README, EXAMPLE_EVAL, REPO_ROOT / "MISTAKES.md", REPO_ROOT / "docs" / "decisions.md"]
)
def test_prose_files_use_no_em_dashes(path: Path) -> None:
    """Assembled by code point, so a repository wide dash scan does not flag this file."""
    text = path.read_text(encoding="utf-8")
    assert chr(0x2014) not in text
    assert chr(0x2013) not in text


def test_the_quoted_run_summary_matches_the_committed_log() -> None:
    """The README's example run block is rendered from the committed log, not typed.

    An earlier version of this block was typed by hand. It corrupted the log path and
    paraphrased the answer, and neither was caught by reading it.
    """
    import json

    from proofloop.models import RunSummary, RunUsage

    event = json.loads(EXAMPLE_RUN.read_text(encoding="utf-8").splitlines()[-1])
    expected = RunSummary(
        run_id=event["run_id"],
        status=event["status"],
        goal="(not logged)",
        model=event["model"],
        answer=event["answer"],
        verdict=event["verdict"],
        verdict_reason=event["verdict_reason"],
        halted_by=event["halted_by"],
        usage=RunUsage(**event["usage"]),
        log_path=f"runs/{event['run_id']}.jsonl",
    ).render()

    quoted = quoted_block("One real run of that")
    assert quoted == [line for line in expected.splitlines() if line.strip()]


def test_the_readme_lists_every_audit_event_kind() -> None:
    """A reader given a list of event kinds should be given all of them."""
    import ast

    kinds = set()
    for path in (REPO_ROOT / "src").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "event"
                and node.args
                and isinstance(node.args[0], ast.Constant)
            ):
                kinds.add(node.args[0].value)

    listed = quoted_block("There are sixteen event kinds")
    documented = set(" ".join(listed).split())

    assert kinds == documented, f"undocumented: {kinds - documented}, stale: {documented - kinds}"
    assert f"{len(kinds)} event kinds" in readme().replace("sixteen", str(len(kinds)))


def test_the_committed_example_log_matches_the_shape_the_code_emits_today(
    tmp_path: Path,
) -> None:
    """The example log was recorded once. The code kept changing after that.

    This replays the same four step shape with a scripted model and compares the event
    kinds and their field names against the committed file. It does not compare values,
    which differ every run. If someone adds or renames a field, the committed example is
    stale and this says so instead of a reader finding out.
    """
    import json

    from proofloop.models import RunBudget
    from proofloop.runner import RunOptions, run_goal
    from tests.stubs import ScriptedModelClient, answer, args, plan, verdict

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    document = (REPO_ROOT / "examples" / "items.json").read_text(encoding="utf-8")
    (workspace / "items.json").write_text(document, encoding="utf-8")

    client = ScriptedModelClient(
        [
            plan(
                ("Read items.json", "read_file"),
                ("Extract prices", "json_query"),
                ("Average them", "calc"),
                ("Write summary", "write_file"),
            ),
            args("read_file", path="items.json"),
            args("json_query", document=document, pointer="/items"),
            args("calc", expression="(4.29 + 12.55 + 7.8 + 19.99 + 6.5 + 10.42) / 6"),
            args("write_file", path="summary.md", content="# Item Summary\n"),
            answer("The average is 10.2583."),
            verdict("accept", "checked"),
        ],
        model="claude-opus-5",
    )
    summary = run_goal(
        "Read items.json, compute the average of the item prices, and write a short "
        "summary to summary.md",
        client,
        RunOptions(
            workspace=workspace,
            log_dir=tmp_path / "runs",
            budget=RunBudget(max_steps=6, max_cost_usd=0.5),
            mistakes_path=None,
        ),
    )

    produced = [
        json.loads(line)
        for line in (tmp_path / "runs" / f"{summary.run_id}.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    committed = [
        json.loads(line) for line in EXAMPLE_RUN.read_text(encoding="utf-8").splitlines()
    ]

    assert len(produced) == len(committed)
    for today, example in zip(produced, committed, strict=True):
        assert today["event"] == example["event"]
        assert set(today) == set(example), f"{today['event']} field names drifted"


def test_every_pytest_command_in_the_readme_selects_something() -> None:
    """A documented command that quietly matches zero tests reads as if it passed."""
    import re
    import subprocess
    import sys

    blocks = re.findall(r"```bash\n(.*?)```", readme(), re.S)
    commands = [
        line.strip()
        for block in blocks
        for line in block.splitlines()
        if line.strip().startswith("pytest ") and "-m integration" not in line
    ]
    assert commands, "the README documents at least one pytest invocation"

    for command in commands:
        arguments = [part.strip('"') for part in re.findall(r'"[^"]*"|\S+', command)[1:]]
        result = subprocess.run(  # noqa: S603
            [sys.executable, "-m", "pytest", *arguments, "--collect-only", "-q"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, f"{command!r} failed to collect:\n{result.stdout}"
        assert "no tests ran" not in result.stdout, f"{command!r} selects no tests"


def test_the_status_badge_points_at_a_workflow_that_exists() -> None:
    """A badge for a workflow that is not there renders "no status" and reads as a pass.

    This checks the claim the badge makes about this repository: that the workflow it
    names is committed here. It cannot check what a remote service renders.
    """
    import re

    badges = re.findall(r"!\[[^\]]*\]\((https://github\.com/\S+?/badge\.svg)\)", readme())
    assert len(badges) == 1, "one status badge"

    workflow = re.search(r"/actions/workflows/([^/]+)/badge\.svg", badges[0])
    assert workflow, "the badge names a workflow file"
    assert (REPO_ROOT / ".github" / "workflows" / workflow.group(1)).is_file()


def test_the_workflow_runs_on_more_than_one_operating_system() -> None:
    """A single runner cannot tell a real pass from one the machine happened to give.

    This is here because a test once passed on Windows and failed on Linux for reasons
    that had nothing to do with the code, and one runner would not have caught it.
    """
    workflow = (REPO_ROOT / ".github" / "workflows" / "test.yml").read_text(encoding="utf-8")

    assert "ubuntu-latest" in workflow
    assert "windows-latest" in workflow
    assert "fail-fast: false" in workflow, "a red on one OS must not cancel the other"


def test_the_reading_order_section_describes_the_files_accurately() -> None:
    """The entry point section makes three checkable claims. Check them.

    A reader who follows this section and finds it wrong about the first file has no
    reason to trust the rest of the README.
    """
    import re

    text = readme()
    section = text[text.index("## Where to start reading") : text.index("## Why it exists")]

    named = re.findall(r"\[([^\]]+)\]\(([^)]+)\)", section)
    for label, target in named:
        assert (REPO_ROOT / target).is_file(), f"{label} points at {target}, which is missing"

    runner = (REPO_ROOT / "src" / "proofloop" / "runner.py").read_text(encoding="utf-8")
    assert runner.count("while True") == 1, "the section promises one loop"
    assert runner.count("return finish") == 8, "the section promises eight named exits"

    from proofloop.models import RunStatus

    assert len(list(RunStatus)) == 4, "the section promises four endings"

    events = EXAMPLE_RUN.read_text(encoding="utf-8").strip().splitlines()
    assert len(events) == 12, "the section promises twelve lines"
