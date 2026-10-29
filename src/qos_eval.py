"""Numeric evaluator for a QoS `Spec`'s objective/constraint expressions.

Mirrors `qos.Compiler`'s AST semantics (same grammar, same per-offering
aggregate filtering), but instead of generating MiniZinc text it computes an
actual scalar from one solved run's already-parsed per-offering values. This
is what lets `benchmark.py` report a solution's real QoS objective value --
the thing the scenario actually asks the solver to minimize -- so runs can be
compared on solution quality independent of solve time.
"""

from src.qos import (
    Aggregate,
    BinOp,
    IndexedVariable,
    Number,
    PER_OFFERING_VARIABLES,
    QosCompileError,
    UnaryOp,
    Variable,
)


def _eval_body(node, offering, details, shots):
    """Evaluate a per-offering (aggregate-body) expression for one offering."""
    if isinstance(node, Variable):
        if node.name == "shots":
            return float(shots.get(offering, 0))
        if node.name in PER_OFFERING_VARIABLES:
            return details[offering][node.name]
        raise QosCompileError(f"'{node.name}' cannot be used inside an aggregate")

    if isinstance(node, UnaryOp):
        return -_eval_body(node.expr, offering, details, shots)

    if isinstance(node, BinOp) and node.op in ("+", "-"):
        left = _eval_body(node.left, offering, details, shots)
        right = _eval_body(node.right, offering, details, shots)
        return left + right if node.op == "+" else left - right

    raise QosCompileError(f"unsupported expression inside an aggregate: {node!r}")


def evaluate(node, weights, details, shots, total_shots):
    """Evaluate a top-level QoS expression (an objective, or one side of a
    constraint) against one solved run.

    `details` is offering -> {fidelity, cost, execution_time, waiting_time}
    for offerings that actually received shots (mirrors model.mzn's
    `where fix(s[o]) > 0` output filter, which is the same `y[o]=1` filter
    the DSL's aggregates use). `shots` is offering -> shot count, same
    filter. `total_shots` is the run's total S.
    """
    if isinstance(node, Number):
        return node.value

    if isinstance(node, Variable):
        if node.name in weights:
            return weights[node.name]
        if node.name == "total_shots":
            return float(total_shots)
        if node.name == "used":
            return float(len(details))
        raise QosCompileError(
            f"'{node.name}' is per-offering; wrap it in sum/max/min or index it"
        )

    if isinstance(node, IndexedVariable):
        if node.name == "shots":
            return float(shots.get(node.index, 0))
        return details.get(node.index, {}).get(node.name, 0.0)

    if isinstance(node, Aggregate):
        values = [_eval_body(node.expr, o, details, shots) for o in details]
        if not values:
            return 0.0
        if node.op == "sum":
            return sum(values)
        if node.op == "max":
            return max(values)
        return min(values)  # "min"

    if isinstance(node, UnaryOp):
        return -evaluate(node.expr, weights, details, shots, total_shots)

    if isinstance(node, BinOp):
        left = evaluate(node.left, weights, details, shots, total_shots)
        right = evaluate(node.right, weights, details, shots, total_shots)
        if node.op == "+":
            return left + right
        if node.op == "-":
            return left - right
        if node.op == "*":
            return left * right
        if node.op == "/":
            return left / right
        if node.op == "**":
            return left**right

    raise QosCompileError(f"unsupported AST node: {node!r}")
