"""calc: a small AST based arithmetic evaluator. No names, calls, or attributes."""

from __future__ import annotations

import ast

from pydantic import BaseModel, ConfigDict, Field

from proofloop.tools.registry import RegisteredTool, ToolContext, ToolError

# Only these node types survive the walk. Anything else is rejected before evaluation.
ALLOWED_BINARY = (ast.Add, ast.Sub, ast.Mult, ast.Div)
ALLOWED_UNARY = (ast.UAdd, ast.USub)


class CalcArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expression: str = Field(
        description="Arithmetic over numeric literals using + - * / and parentheses only."
    )


def _evaluate(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _evaluate(node.body)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, int | float):
            raise ToolError("calc accepts numeric literals only")
        return float(node.value)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ALLOWED_UNARY):
        operand = _evaluate(node.operand)
        return operand if isinstance(node.op, ast.UAdd) else -operand
    if isinstance(node, ast.BinOp) and isinstance(node.op, ALLOWED_BINARY):
        left, right = _evaluate(node.left), _evaluate(node.right)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if right == 0:
            raise ToolError("division by zero")
        return left / right
    raise ToolError(f"calc rejected {type(node).__name__}, which is not arithmetic")


def calc(args: CalcArgs, context: ToolContext) -> float:
    """Evaluate arithmetic. Parsing is done by ast.parse, never by eval."""
    del context
    try:
        tree = ast.parse(args.expression, mode="eval")
    except SyntaxError as exc:
        raise ToolError(f"calc could not parse the expression: {exc.msg}") from None
    result = _evaluate(tree)
    if result != result or result in (float("inf"), float("-inf")):
        raise ToolError("calc produced a value that is not finite")
    return result


TOOL = RegisteredTool(
    name="calc",
    description="Evaluate an arithmetic expression over numeric literals. Returns a number.",
    args_model=CalcArgs,
    run=calc,
)
