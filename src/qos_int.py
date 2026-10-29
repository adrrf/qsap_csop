"""Integer (fixed-point) compiler for the QoS language, targeting
model/model.mzn. Same parser and language as src/qos.py; only the code
generation differs:

  - No floats: every compiled value is an exact rational `text / scale`,
    where `text` is an integer MiniZinc expression and `scale` a positive
    int. Numbers and weights become exact fractions (0.5 -> 1/2, 0.85 ->
    17/20), and comparisons/sums bring both sides to the lcm of their scales.
  - Aggregates need no `where y[o]=1` filter: an unused offering contributes
    0 to a sum, and a neutral bound (a par lower/upper bound of the body) to
    a max/min.
  - Per-offering constraints -- `max(body) <= c`, `min(body) >= c` (and the
    strict/mirrored forms), and `x['backend'] op c` -- don't become solver
    constraints at all: they are evaluated on the model's tables at compile
    time and emitted as ALLOWED[o], the set of unit counts offering o may
    receive, restricting s_units' domains directly.
"""

from fractions import Fraction
from math import lcm

from src.qos import (
    Aggregate,
    BinOp,
    FID_SCALE,
    IndexedVariable,
    MONEY_SCALE,
    Number,
    QosCompileError,
    TIME_SCALE,
    UnaryOp,
    Variable,
    parse_spec,
)

SCALES = {
    "shots": 1,
    "used": 1,
    "cost": MONEY_SCALE,
    "execution_time": TIME_SCALE,
    "waiting_time": TIME_SCALE,
    "fidelity": FID_SCALE,
}

COMPARATORS = {"<": "<", ">": ">", "<=": "<=", ">=": ">=", "==": "=", "!=": "!="}
FLIPPED = {"<": ">", ">": "<", "<=": ">=", ">=": "<=", "==": "==", "!=": "!="}

# per-offering value arrays a compiled spec declares only when referenced
DECLARATIONS = {
    "cost_int": (
        "array[OFFERING] of var 0..COST_UB: cost_int;\n"
        "constraint forall(o in OFFERING)( cost_int[o] = cost_i[o, s_units[o]] );"
    ),
    "exec_time_int": (
        "array[OFFERING] of var 0..EXEC_TIME_UB: exec_time_int;\n"
        "constraint forall(o in OFFERING)( exec_time_int[o] =\n"
        "  if EXEC_AFFINE[o] then EXEC_A[o] * s_units[o] + EXEC_B[o] * bool2int(used[o])\n"
        "  else exec_i[o, s_units[o]] endif );"
    ),
    "fidelity_int": (
        "array[OFFERING] of var 0..FID_SCALE: fidelity_int;\n"
        "constraint forall(o in OFFERING)( fidelity_int[o] = fid_i[o, s_units[o]] );"
    ),
    "fidelity_masked_int": (
        "array[OFFERING] of var 0..FID_SCALE: fidelity_masked_int;\n"
        "constraint forall(o in OFFERING)( fidelity_masked_int[o] = fid_masked_i[o, s_units[o]] );"
    ),
}


def _rescale(text, scale, target):
    factor = target // scale
    return text if factor == 1 else f"({text} * {factor})"


def _fraction(value):
    return Fraction(repr(float(value)))


def _constant(value):
    f = _fraction(value)
    return (f"({f.numerator})" if f.numerator < 0 else str(f.numerator)), f.denominator


class IntCompiler:
    def __init__(self, weights):
        self.weights = weights
        self.needed = set()
        self._gensym_counter = 0

    def _fresh_loop_var(self):
        self._gensym_counter += 1
        return "o" if self._gensym_counter == 1 else f"o{self._gensym_counter}"

    # -- per-offering leaves, in the three contexts they appear in -------------

    def _leaf_masked(self, name, o):
        """Value inside an aggregate: 0 when offering o is unused."""
        if name == "shots":
            return f"s[{o}]"
        if name == "used":
            return f"bool2int(used[{o}])"
        if name == "cost":
            self.needed.add("cost_int")
            return f"cost_int[{o}]"
        if name == "execution_time":
            self.needed.add("exec_time_int")
            return f"exec_time_int[{o}]"
        if name == "waiting_time":
            return f"(waiting_time_i[{o}] * bool2int(used[{o}]))"
        if name == "fidelity":
            self.needed.add("fidelity_masked_int")
            return f"fidelity_masked_int[{o}]"
        raise QosCompileError(f"'{name}' cannot be used inside an aggregate")

    def _leaf_raw(self, name, o):
        """Indexed pick x['backend']: same values as the model's tables, used or not."""
        if name == "shots":
            return f"s[{o}]"
        if name == "used":
            return f"bool2int(used[{o}])"
        if name == "cost":
            self.needed.add("cost_int")
            return f"cost_int[{o}]"
        if name == "execution_time":
            self.needed.add("exec_time_int")
            return f"exec_time_int[{o}]"
        if name == "waiting_time":
            return f"waiting_time_i[{o}]"
        if name == "fidelity":
            self.needed.add("fidelity_int")
            return f"fidelity_int[{o}]"
        raise QosCompileError(f"'{name}' cannot be indexed")

    @staticmethod
    def _leaf_par(name, o, k):
        """Parameter value of offering o at k units (for ALLOWED)."""
        return {
            "shots": f"({k} * STEP)",
            "used": f"bool2int({k} > 0)",
            "cost": f"cost_i[{o}, {k}]",
            "execution_time": f"exec_i[{o}, {k}]",
            "waiting_time": f"waiting_time_i[{o}]",
            "fidelity": f"fid_i[{o}, {k}]",
        }[name]

    @staticmethod
    def _leaf_bounds(name, o):
        """Par int (lower, upper) bound of a used offering's value."""
        return {
            "shots": ("0", "S"),
            "used": ("0", "1"),
            "cost": ("0", "COST_UB"),
            "execution_time": ("0", "EXEC_TIME_UB"),
            "waiting_time": (f"waiting_time_i[{o}]", f"waiting_time_i[{o}]"),
            "fidelity": ("0", "FID_SCALE"),
        }[name]

    # -- aggregate body: +/- of same-unit per-offering variables ---------------

    def _body(self, node, leaf):
        """Returns (int text, scale); `leaf(name)` renders one variable."""
        if isinstance(node, Variable):
            if node.name not in SCALES:
                raise QosCompileError(f"'{node.name}' cannot be used inside an aggregate")
            return leaf(node.name), SCALES[node.name]
        if isinstance(node, UnaryOp):
            text, scale = self._body(node.expr, leaf)
            return f"(-{text})", scale
        if isinstance(node, BinOp) and node.op in ("+", "-"):
            left, left_scale = self._body(node.left, leaf)
            right, right_scale = self._body(node.right, leaf)
            if left_scale != right_scale:
                raise QosCompileError(
                    "cannot combine values of different units inside an aggregate "
                    f"(e.g. {node.left!r} with {node.right!r})"
                )
            return f"({left} {node.op} {right})", left_scale
        raise QosCompileError(
            f"unsupported expression inside an aggregate: {node!r} "
            "(only +/- of same-unit per-offering variables is supported)"
        )

    def _body_bounds(self, node, o):
        if isinstance(node, Variable):
            return self._leaf_bounds(node.name, o)
        if isinstance(node, UnaryOp):
            lb, ub = self._body_bounds(node.expr, o)
            return f"(-({ub}))", f"(-({lb}))"
        if isinstance(node, BinOp) and node.op in ("+", "-"):
            left_lb, left_ub = self._body_bounds(node.left, o)
            right_lb, right_ub = self._body_bounds(node.right, o)
            if node.op == "+":
                return f"({left_lb} + {right_lb})", f"({left_ub} + {right_ub})"
            return f"({left_lb} - {right_ub})", f"({left_ub} - {right_lb})"
        raise QosCompileError(f"unsupported expression inside an aggregate: {node!r}")

    # -- top level: returns (int text, scale), value = text / scale ------------

    def is_par(self, node):
        if isinstance(node, Number):
            return True
        if isinstance(node, Variable):
            return node.name in self.weights or node.name == "total_shots"
        if isinstance(node, UnaryOp):
            return self.is_par(node.expr)
        if isinstance(node, BinOp):
            return self.is_par(node.left) and self.is_par(node.right)
        return False

    def compile_expression(self, node):
        if isinstance(node, Number):
            return _constant(node.value)
        if isinstance(node, Variable):
            if node.name in self.weights:
                return _constant(self.weights[node.name])
            if node.name == "total_shots":
                return "total_shots", 1
            if node.name in SCALES:
                raise QosCompileError(
                    f"'{node.name}' is per-offering; wrap it in sum/max/min "
                    f"or index it, e.g. {node.name}['backend_name']"
                )
            raise QosCompileError(f"unknown variable or weight: {node.name!r}")
        if isinstance(node, IndexedVariable):
            if node.name not in SCALES:
                raise QosCompileError(f"'{node.name}' cannot be indexed")
            return self._leaf_raw(node.name, _index(node.index)), SCALES[node.name]
        if isinstance(node, Aggregate):
            return self._aggregate(node)
        if isinstance(node, UnaryOp):
            text, scale = self.compile_expression(node.expr)
            return f"(-{text})", scale
        if isinstance(node, BinOp):
            return self._binop(node)
        raise QosCompileError(f"unsupported AST node: {node!r}")

    def _binop(self, node):
        if node.op in ("/", "**"):
            if not (isinstance(node.left, Number) and isinstance(node.right, Number)):
                raise QosCompileError(
                    f"'{node.op}' with a non-literal operand is not supported at the "
                    "top level (only +, -, * of per-offering aggregates/weights are)"
                )
            a, b = node.left.value, node.right.value
            return _constant(a / b if node.op == "/" else a ** b)
        left, left_scale = self.compile_expression(node.left)
        right, right_scale = self.compile_expression(node.right)
        if node.op == "*":
            return f"({left} * {right})", left_scale * right_scale
        scale = lcm(left_scale, right_scale)
        return (f"({_rescale(left, left_scale, scale)} {node.op} "
                f"{_rescale(right, right_scale, scale)})"), scale

    def _aggregate(self, node):
        o = self._fresh_loop_var()
        body, scale = self._body(node.expr, lambda name: self._leaf_masked(name, o))
        if node.op == "sum":
            return f"sum({o} in OFFERING)( {body} )", scale
        # An unused offering's masked body is 0; give it a neutral value
        # instead: a bound over *all* offerings (not its own -- e.g. its own
        # waiting time can exceed every used offering's total time).
        p = self._fresh_loop_var()
        lb, ub = self._body_bounds(node.expr, p)
        neutral = (f"min({p} in OFFERING)({lb})" if node.op == "max"
                   else f"max({p} in OFFERING)({ub})")
        return (f"{node.op}({o} in OFFERING)( {body} + ({neutral}) * (1 - bool2int(used[{o}])) )",
                scale)

    def _comparison(self, left_node, comparator, right_node):
        left, left_scale = self.compile_expression(left_node)
        right, right_scale = self.compile_expression(right_node)
        scale = lcm(left_scale, right_scale)
        return (f"{_rescale(left, left_scale, scale)} {COMPARATORS[comparator]} "
                f"{_rescale(right, right_scale, scale)}")

    # -- per-offering constraints -> ALLOWED ------------------------------------

    def _as_filter(self, constraint):
        """If `constraint` only restricts each offering on its own, return
        ('agg', body, comparator, rhs) or ('idx', name, index, comparator, rhs)."""
        left, comparator, right = constraint.left, constraint.comparator, constraint.right
        if self.is_par(left) and not self.is_par(right):
            left, comparator, right = right, FLIPPED[comparator], left
        if not self.is_par(right):
            return None
        if isinstance(left, Aggregate) and (
            (left.op == "max" and comparator in ("<", "<="))
            or (left.op == "min" and comparator in (">", ">="))
        ):
            return ("agg", left.expr, comparator, right)
        if isinstance(left, IndexedVariable) and left.name in SCALES:
            return ("idx", left.name, left.index, comparator, right)
        return None

    def _filter_condition(self, filt):
        if filt[0] == "agg":
            _, body_node, comparator, rhs = filt
            body, scale = self._body(body_node, lambda name: self._leaf_par(name, "o", "k"))
        else:
            _, name, _, comparator, rhs = filt
            body, scale = self._leaf_par(name, "o", "k"), SCALES[name]
        rhs_text, rhs_scale = self.compile_expression(rhs)
        common = lcm(scale, rhs_scale)
        return (f"{_rescale(body, scale, common)} {COMPARATORS[comparator]} "
                f"{_rescale(rhs_text, rhs_scale, common)}")

    def _allowed(self, filters):
        agg = [self._filter_condition(f) for f in filters if f[0] == "agg"]
        idx = [f"(o != {_index(f[2])} \\/ {self._filter_condition(f)})"
               for f in filters if f[0] == "idx"]
        conditions = []
        if agg:
            conditions.append("(k = 0 \\/ (" + " /\\ ".join(agg) + "))")
        conditions.extend(idx)
        return (
            "array[OFFERING] of set of int: ALLOWED =\n"
            "  [ { k | k in 0..N where " + "\n      /\\ ".join(conditions) + " }\n"
            "  | o in OFFERING ];\n"
            "constraint forall(o in OFFERING)( s_units[o] in ALLOWED[o] );"
        )

    # -- whole spec -------------------------------------------------------------

    def compile_spec(self, spec):
        filters, lines = [], []
        for c in spec.constraints:
            filt = self._as_filter(c)
            if filt is not None:
                filters.append(filt)
            else:
                lines.append(f"constraint {self._comparison(c.left, c.comparator, c.right)};")
        if spec.objective is not None:
            text, scale = self.compile_expression(spec.objective)
            lines.append(f"% qos_objective = objective * {scale}")
            lines.append(f"var int: qos_objective = {text};")
            lines.append("solve minimize qos_objective;")
        head = []
        if filters:
            head.append(self._allowed(filters))
        head.extend(DECLARATIONS[name] for name in DECLARATIONS if name in self.needed)
        return "\n".join(head + lines)


def _index(index):
    if isinstance(index, int):
        return f"to_enum(OFFERING, {index})"
    return index  # backend_name: an OFFERING enum literal, used verbatim


def compile_spec_text(text):
    """Parse a QoS spec document and return the MiniZinc source fragment to
    append after model/model.mzn."""
    spec = parse_spec(text)
    return IntCompiler(spec.weights).compile_spec(spec)
