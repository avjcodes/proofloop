"""Argparse command line interface for the `run` and `eval` commands."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from proofloop.evaluation import (
    DEFAULT_RUNS,
    HARNESS_SUSPECT,
    evaluate,
    metrics,
    write_report,
)
from proofloop.model_client import (
    DEFAULT_EFFORT,
    DEFAULT_MODEL,
    AnthropicModelClient,
    ModelError,
)
from proofloop.models import RunBudget, RunStatus
from proofloop.runner import RunOptions, run_goal

# Runs that end in escalation or failure are not successes, and the exit code says so.
EXIT_HARNESS_SUSPECT = 4
EXIT_CODES = {
    RunStatus.COMPLETED: 0,
    RunStatus.ESCALATED: 2,
    RunStatus.HALTED_BUDGET: 3,
    RunStatus.FAILED: 1,
}


def add_shared_options(parser: argparse.ArgumentParser) -> None:
    """Flags every subcommand takes. One definition, so `run` and `eval` cannot drift."""
    parser.add_argument(
        "--workspace",
        type=Path,
        default=Path("workspace"),
        help="Directory the file tools are confined to. Created if missing.",
    )
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Model ID to use for all lanes.")
    parser.add_argument("--effort", default=DEFAULT_EFFORT, help="Model effort level.")
    parser.add_argument(
        "--max-steps",
        type=int,
        default=6,
        help="Tool executions allowed for the whole run, corrections included.",
    )
    parser.add_argument(
        "--max-replans",
        type=int,
        default=1,
        help="Corrective re-plans allowed for the whole run.",
    )
    parser.add_argument("--max-tokens", type=int, default=60_000, help="Token ceiling per run.")
    parser.add_argument(
        "--max-seconds", type=float, default=300.0, help="Wall clock ceiling per run."
    )
    parser.add_argument(
        "--max-cost",
        default="1.00",
        help="Estimated USD ceiling per run, or 'off' to disable it. "
        "A model with no pricing entry requires 'off'.",
    )
    parser.add_argument("--log-dir", type=Path, default=Path("runs"), help="Where output goes.")
    parser.add_argument(
        "--mistakes",
        type=Path,
        default=Path("MISTAKES.md"),
        help="Human approved rules shown to the Planner. Ignored if the file is missing.",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="proofloop",
        description="Run a bounded agent: plan, execute with typed tools, then check.",
    )
    subcommands = parser.add_subparsers(dest="command", required=True)

    run = subcommands.add_parser("run", help="Run one goal.")
    run.add_argument("goal", help="What the agent should achieve.")
    add_shared_options(run)

    evaluation = subcommands.add_parser(
        "eval", help="Run one goal several times and report what varied."
    )
    evaluation.add_argument("goal", help="What the agent should achieve.")
    evaluation.add_argument(
        "--runs", type=int, default=DEFAULT_RUNS, help="How many times to run the goal."
    )
    add_shared_options(evaluation)
    return parser


def parse_cost_limit(raw: str) -> float | None:
    """`off` disables the cost limit. Anything else must be a positive number."""
    if raw.strip().lower() in {"off", "none"}:
        return None
    try:
        value = float(raw)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"--max-cost expects a number or 'off', got {raw!r}"
        ) from None
    if value <= 0:
        raise argparse.ArgumentTypeError("--max-cost must be greater than zero, or 'off'")
    return value


def build_options(args: argparse.Namespace) -> RunOptions:
    return RunOptions(
        workspace=args.workspace,
        log_dir=args.log_dir,
        budget=RunBudget(
            max_steps=args.max_steps,
            max_replans=args.max_replans,
            max_tokens=args.max_tokens,
            max_seconds=args.max_seconds,
            max_cost_usd=parse_cost_limit(args.max_cost),
        ),
        mistakes_path=args.mistakes,
    )


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    try:
        client = AnthropicModelClient(model=args.model, effort=args.effort)
    except Exception as exc:  # noqa: BLE001
        print(f"could not start the model client: {type(exc).__name__}", file=sys.stderr)
        print("ANTHROPIC_API_KEY must be set in the environment.", file=sys.stderr)
        return 1

    try:
        options = build_options(args)
    except (argparse.ArgumentTypeError, ValueError) as exc:
        print(f"invalid budget: {exc}", file=sys.stderr)
        return 1

    if args.command == "eval":
        return _evaluate(args, client, options)
    return _run(args, client, options)


def _run(args: argparse.Namespace, client: AnthropicModelClient, options: RunOptions) -> int:
    try:
        summary = run_goal(args.goal, client, options)
    except ModelError as exc:
        print(f"run stopped: {exc}", file=sys.stderr)
        return 1
    print(summary.render())
    return EXIT_CODES[summary.status]


def _evaluate(
    args: argparse.Namespace, client: AnthropicModelClient, options: RunOptions
) -> int:
    if args.runs < 1:
        print("--runs must be at least 1", file=sys.stderr)
        return 1
    try:
        report = evaluate(args.goal, client, options, runs=args.runs)
    except ModelError as exc:
        print(f"evaluation stopped: {exc}", file=sys.stderr)
        return 1

    path = write_report(report, options.log_dir)
    if not report.control_passed:
        print(f"{HARNESS_SUSPECT}: {report.control_detail}", file=sys.stderr)
        print(f"the goal was not scored. report: {path}", file=sys.stderr)
        return EXIT_HARNESS_SUSPECT

    stats = metrics(report)
    agreement = stats["agreement_rate"]
    print(f"Evaluated {stats['runs']} runs of: {args.goal}")
    print("positive control: passed")
    print(f"successful: {stats['successful']}/{stats['runs']}")
    print(f"distinct answers: {stats['distinct_answers']}")
    print(
        "outcome agreement: "
        + ("not applicable" if agreement is None else f"{agreement * 100:.0f}%")
    )
    print(f"average tokens: {stats['average_tokens']:,.0f}")
    print(f"report: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
