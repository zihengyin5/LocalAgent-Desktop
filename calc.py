"""Safe arithmetic evaluator (no names, calls or attributes).

Standalone so core and tools can both depend on it without a
circular import. Depth is capped explicitly; the 200-char input
limit alone is not a recursion guarantee on deep call stacks.
"""
import ast
import math
import operator

OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}
MAX_DEPTH = 64


def calculate(s):
    if len(s) > 200:
        raise ValueError("Expression too long")

    def ev(n, depth=0):
        if depth > MAX_DEPTH:
            raise ValueError("Expression too deeply nested")
        if isinstance(n, ast.Constant) and type(n.value) in (int, float):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in OPS:
            return OPS[type(n.op)](ev(n.left, depth + 1), ev(n.right, depth + 1))
        if isinstance(n, ast.UnaryOp) and type(n.op) in OPS:
            return OPS[type(n.op)](ev(n.operand, depth + 1))
        raise ValueError("Only arithmetic is supported")

    try:
        result = ev(ast.parse(s, mode="eval").body)
    except RecursionError:
        raise ValueError("Expression too deeply nested") from None
    try:
        finite = math.isfinite(result)
    except OverflowError:
        finite = False
    if not finite:
        raise ValueError("Overflow")
    return result
