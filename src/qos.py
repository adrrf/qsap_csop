"""Parser and MiniZinc compiler for the Quantum QoS Specification Language.

Grammar (informal EBNF, from Listing IV.4):

    statement    ::= constraint | objective
    constraint   ::= expression comparator expression
    objective    ::= expression
    expression   ::= term { operator term }
    term         ::= aggregate | idx_variable | variable | number
                    | "(" expression ")"
    aggregate    ::= ("sum" | "max" | "min") "(" expression ")"
    idx_variable ::= variable "[" index "]"
    variable     ::= "shots" | "used" | "cost" | "execution_time"
                    | "waiting_time" | "fidelity" | "total_shots"
                    | weight_name
    index        ::= integer | backend_name
    operator     ::= "+" | "-" | "*" | "/" | "**"
    comparator   ::= "<" | ">" | "<=" | ">=" | "==" | "!="

A spec document is three optional sections -- "weights:", "constraints:" and
"objective:" -- each a header line followed by its statements. Weights are
`name = number` assignments; constraints and the objective are expressions
in the grammar above. A statement may wrap across physical lines as long as
its parentheses stay unbalanced until the wrap is closed.
"""

import re
from dataclasses import dataclass, field

# DSL variable -> (fixed-point MiniZinc array name, scale). All per-offering
# quantities are kept as fixed-point ints in the model (see model.mzn's "QOS
# LANGUAGE VARIABLES" section) so that `where y[o]=1`-filtered sum/max/min --
# how an aggregate excludes offerings that received no shots -- is reliable;
# the equivalent filter on a var float array is not, on this Gecode build.
# These scales must match model.mzn's FID_SCALE/MONEY_SCALE/TIME_SCALE.
FID_SCALE = 1_000_000
MONEY_SCALE = 1_000
TIME_SCALE = 1_000

PER_OFFERING_VARIABLES = {
    "shots": ("s", 1),
    "used": ("y", 1),
    "cost": ("cost_int", MONEY_SCALE),
    "execution_time": ("exec_time_int", TIME_SCALE),
    "waiting_time": ("waiting_time_i", TIME_SCALE),
    "fidelity": ("fidelity_int", FID_SCALE),
}
SCALAR_VARIABLES = {"total_shots": "total_shots"}

COMPARATOR_TO_MZN = {
    "<": "<",
    ">": ">",
    "<=": "<=",
    ">=": ">=",
    "==": "=",
    "!=": "!=",
}


class QosSyntaxError(ValueError):
    pass


# -----------------------------------------------------------------------------
# AST
# -----------------------------------------------------------------------------


@dataclass
class Number:
    value: float


@dataclass
class Variable:
    name: str


@dataclass
class IndexedVariable:
    name: str
    index: "int | str"


@dataclass
class Aggregate:
    op: str  # "sum" | "max" | "min"
    expr: object


@dataclass
class UnaryOp:
    op: str  # "-"
    expr: object


@dataclass
class BinOp:
    op: str  # "+" | "-" | "*" | "/" | "**"
    left: object
    right: object


@dataclass
class Constraint:
    left: object
    comparator: str
    right: object


@dataclass
class Spec:
    weights: dict = field(default_factory=dict)
    constraints: list = field(default_factory=list)
    objective: object = None


# -----------------------------------------------------------------------------
# LEXER
# -----------------------------------------------------------------------------

_TOKEN_SPEC = [
    ("NUMBER", r"\d+\.\d+|\d+"),
    ("STRING", r"'[^']*'|\"[^\"]*\""),
    ("IDENT", r"[A-Za-z_][A-Za-z0-9_]*"),
    ("POW", r"\*\*"),
    ("LE", r"<="),
    ("GE", r">="),
    ("EQ", r"==|="),
    ("NE", r"!="),
    ("LT", r"<"),
    ("GT", r">"),
    ("PLUS", r"\+"),
    ("MINUS", r"-"),
    ("STAR", r"\*"),
    ("SLASH", r"/"),
    ("LPAREN", r"\("),
    ("RPAREN", r"\)"),
    ("LBRACKET", r"\["),
    ("RBRACKET", r"\]"),
    ("SKIP", r"[ \t\n]+"),
]
_TOKEN_RE = re.compile(
    "|".join(f"(?P<{name}>{pattern})" for name, pattern in _TOKEN_SPEC)
)


@dataclass
class Token:
    kind: str
    text: str


def tokenize(text):
    tokens = []
    pos = 0
    while pos < len(text):
        match = _TOKEN_RE.match(text, pos)
        if not match:
            raise QosSyntaxError(f"unexpected character {text[pos]!r} at position {pos}")
        kind = match.lastgroup
        if kind != "SKIP":
            tokens.append(Token(kind, match.group()))
        pos = match.end()
    tokens.append(Token("EOF", ""))
    return tokens


# -----------------------------------------------------------------------------
# EXPRESSION PARSER  (precedence climbing: ** > unary- > * / > + -)
# -----------------------------------------------------------------------------


class ExpressionParser:
    def __init__(self, tokens):
        self.tokens = tokens
        self.pos = 0

    def _peek(self):
        return self.tokens[self.pos]

    def _advance(self):
        token = self.tokens[self.pos]
        self.pos += 1
        return token

    def _expect(self, kind):
        token = self._peek()
        if token.kind != kind:
            raise QosSyntaxError(f"expected {kind}, got {token.kind} {token.text!r}")
        return self._advance()

    def parse_expression(self):
        expr = self._parse_additive()
        if self._peek().kind != "EOF":
            raise QosSyntaxError(f"unexpected trailing token {self._peek().text!r}")
        return expr

    def _parse_additive(self):
        left = self._parse_multiplicative()
        while self._peek().kind in ("PLUS", "MINUS"):
            op = self._advance().text
            right = self._parse_multiplicative()
            left = BinOp(op, left, right)
        return left

    def _parse_multiplicative(self):
        left = self._parse_unary()
        while self._peek().kind in ("STAR", "SLASH"):
            op = self._advance().text
            right = self._parse_unary()
            left = BinOp(op, left, right)
        return left

    def _parse_unary(self):
        if self._peek().kind == "MINUS":
            self._advance()
            return UnaryOp("-", self._parse_unary())
        return self._parse_power()

    def _parse_power(self):
        base = self._parse_primary()
        if self._peek().kind == "POW":
            self._advance()
            exponent = self._parse_unary()  # right-associative
            return BinOp("**", base, exponent)
        return base

    def _parse_primary(self):
        token = self._peek()

        if token.kind == "NUMBER":
            self._advance()
            return Number(float(token.text))

        if token.kind == "LPAREN":
            self._advance()
            expr = self._parse_additive()
            self._expect("RPAREN")
            return expr

        if token.kind == "IDENT":
            name = self._advance().text
            if name in ("sum", "max", "min") and self._peek().kind == "LPAREN":
                self._advance()
                inner = self._parse_additive()
                self._expect("RPAREN")
                return Aggregate(name, inner)
            if self._peek().kind == "LBRACKET":
                self._advance()
                index = self._parse_index()
                self._expect("RBRACKET")
                return IndexedVariable(name, index)
            return Variable(name)

        raise QosSyntaxError(f"unexpected token {token.kind} {token.text!r}")

    def _parse_index(self):
        token = self._peek()
        if token.kind == "NUMBER":
            self._advance()
            return int(token.text)
        if token.kind == "STRING":
            self._advance()
            return token.text[1:-1]
        if token.kind == "IDENT":
            self._advance()
            return token.text
        raise QosSyntaxError(f"invalid index {token.text!r}")


def parse_expression(text):
    return ExpressionParser(tokenize(text)).parse_expression()


def parse_constraint(text):
    tokens = tokenize(text)
    # Split on the first top-level comparator: constraints never nest one
    # (comparators don't appear inside expressions), so the first occurrence
    # is unambiguous.
    comparator_kinds = {"LT", "GT", "LE", "GE", "EQ", "NE"}
    for i, token in enumerate(tokens):
        if token.kind in comparator_kinds:
            left = ExpressionParser(tokens[:i] + [Token("EOF", "")]).parse_expression()
            right = ExpressionParser(tokens[i + 1 :]).parse_expression()
            return Constraint(left, token.text, right)
    raise QosSyntaxError(f"constraint has no comparator: {text!r}")


# -----------------------------------------------------------------------------
# SPEC (SECTIONED DOCUMENT) PARSER
# -----------------------------------------------------------------------------

_SECTION_HEADERS = {"weights:", "constraints:", "objective:"}


def _split_sections(text):
    sections = {}
    current = None
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.lower() in _SECTION_HEADERS:
            current = line.lower()[:-1]
            sections[current] = []
            continue
        if current is None:
            raise QosSyntaxError(f"content before any section header: {line!r}")
        sections[current].append(line)
    return sections


def _join_statements(lines):
    """Join wrapped lines into whole statements using paren-balance: a
    statement ends once its parentheses close, since every wrap in this
    language happens inside an unclosed aggregate call."""
    statements = []
    buffer = []
    balance = 0
    for line in lines:
        buffer.append(line)
        balance += line.count("(") - line.count(")")
        if balance <= 0:
            statements.append(" ".join(buffer))
            buffer = []
            balance = 0
    if buffer:
        statements.append(" ".join(buffer))
    return statements


def parse_spec(text):
    sections = _split_sections(text)
    spec = Spec()

    for line in sections.get("weights", []):
        name, _, value = line.partition("=")
        name = name.strip()
        if not name or not value:
            raise QosSyntaxError(f"invalid weight assignment: {line!r}")
        spec.weights[name] = float(value.strip())

    for statement in _join_statements(sections.get("constraints", [])):
        spec.constraints.append(parse_constraint(statement))

    objective_lines = sections.get("objective", [])
    if objective_lines:
        spec.objective = parse_expression(" ".join(objective_lines))

    return spec


# -----------------------------------------------------------------------------
# COMPILER: AST -> MiniZinc source
# -----------------------------------------------------------------------------


class QosCompileError(ValueError):
    pass


def _format_number(value):
    return repr(float(value))


def _compile_index(index):
    if isinstance(index, int):
        return f"to_enum(OFFERING, {index})"
    return index  # backend_name: an OFFERING enum literal, used verbatim


# Natural-unit (lower, upper) PAR bound for one offering's value of a
# per-offering DSL variable, as MiniZinc float-expression text. `index_expr`
# is either a loop variable name (inside an aggregate) or a concrete OFFERING
# literal (a plain idx_variable pick) -- only waiting_time's bound actually
# depends on it, since it's a plain per-offering parameter, not a shot-count
# table lookup.
def _natural_bound(name, index_expr):
    if name == "shots":
        return "0.0", "int2float(S)"
    if name == "used":
        return "0.0", "1.0"
    if name == "cost":
        return "0.0", f"(int2float(COST_UB) / {_format_number(MONEY_SCALE)})"
    if name == "execution_time":
        return "0.0", f"(int2float(EXEC_TIME_UB) / {_format_number(TIME_SCALE)})"
    if name == "waiting_time":
        return "0.0", f"(int2float(waiting_time_i[{index_expr}]) / {_format_number(TIME_SCALE)})"
    if name == "fidelity":
        return "0.0", "1.0"
    raise QosCompileError(f"no natural bound known for '{name}'")


class Compiler:
    """Compiles a QoS AST to MiniZinc source.

    Two contexts, each with its own compile method, and each returning a
    natural-unit PAR (lower, upper) bound alongside the compiled text --
    `solve minimize`/`maximize` on this Gecode build needs every var float
    it touches, objective included, to carry an explicit, reasonably tight
    bound, or its search can fail to find any solution at all (empirically
    confirmed: this isn't about correctness, a too-wide bound reproduces the
    same failure -- the bound must actually be close to the true range):
      - top level (compile_expression): natural units (floats), used outside
        any aggregate -- comparator/objective operands, weight-scaled sums of
        already-reduced aggregates, and idx_variable single-offering picks.
      - aggregate body (compile_body/bound_body): fixed-point ints for one
        offering, keyed by that offering's generator variable -- see
        _compile_aggregate.
    """

    def __init__(self, weights):
        self.weights = weights
        self._gensym_counter = 0

    def _fresh_loop_var(self):
        self._gensym_counter += 1
        return "o" if self._gensym_counter == 1 else f"o{self._gensym_counter}"

    # -- top level (natural units): returns (text, lower_bound, upper_bound) --

    def compile_expression(self, node):
        if isinstance(node, Number):
            text = _format_number(node.value)
            return text, text, text

        if isinstance(node, Variable):
            if node.name in self.weights:
                text = _format_number(self.weights[node.name])
                return text, text, text
            if node.name in SCALAR_VARIABLES:
                text = SCALAR_VARIABLES[node.name]
                bound = f"int2float({text})"
                return text, bound, bound
            if node.name in PER_OFFERING_VARIABLES:
                raise QosCompileError(
                    f"'{node.name}' is per-offering; wrap it in sum/max/min "
                    f"or index it, e.g. {node.name}['backend_name']"
                )
            raise QosCompileError(f"unknown variable or weight: {node.name!r}")

        if isinstance(node, IndexedVariable):
            if node.name not in PER_OFFERING_VARIABLES:
                raise QosCompileError(f"'{node.name}' cannot be indexed")
            arr, scale = PER_OFFERING_VARIABLES[node.name]
            index_expr = _compile_index(node.index)
            picked = f"{arr}[{index_expr}]"
            text = self._to_natural_units(picked, scale)
            lb, ub = _natural_bound(node.name, index_expr)
            return text, lb, ub

        if isinstance(node, Aggregate):
            return self._compile_aggregate(node)

        if isinstance(node, UnaryOp):
            text, lb, ub = self.compile_expression(node.expr)
            return f"(-{text})", f"(-({ub}))", f"(-({lb}))"

        if isinstance(node, BinOp):
            return self._compile_binop(node)

        raise QosCompileError(f"unsupported AST node: {node!r}")

    def _compile_binop(self, node):
        left_text, left_lb, left_ub = self.compile_expression(node.left)
        right_text, right_lb, right_ub = self.compile_expression(node.right)

        if node.op == "+":
            text = f"({left_text} + {right_text})"
            return text, f"({left_lb} + {right_lb})", f"({left_ub} + {right_ub})"

        if node.op == "-":
            text = f"({left_text} - {right_text})"
            return text, f"({left_lb} - {right_ub})", f"({left_ub} - {right_lb})"

        if node.op == "*":
            text = f"({left_text} * {right_text})"
            corners = [
                f"({left_lb} * {right_lb})", f"({left_lb} * {right_ub})",
                f"({left_ub} * {right_lb})", f"({left_ub} * {right_ub})",
            ]
            return text, f"min([{', '.join(corners)}])", f"max([{', '.join(corners)}])"

        if node.op in ("/", "**") and isinstance(node.left, Number) and isinstance(node.right, Number):
            value = (
                node.left.value / node.right.value if node.op == "/"
                else node.left.value ** node.right.value
            )
            text = _format_number(value)
            return text, text, text

        raise QosCompileError(
            f"'{node.op}' with a non-literal operand is not supported at the "
            "top level (only +, -, * of per-offering aggregates/weights are)"
        )

    @staticmethod
    def _to_natural_units(int_expr, scale):
        if scale == 1:
            return f"int2float({int_expr})"
        return f"(int2float({int_expr}) / {_format_number(scale)})"

    def _compile_aggregate(self, node):
        # Aggregates range only over offerings actually receiving shots: an
        # unused offering's "shots" is 0, but e.g. its waiting_time is a
        # backend constant that would otherwise pollute min/max with
        # backends that were never selected -- so the reduction is filtered
        # by `where y[o]=1`. That filter is only reliable for var int
        # bodies on this Gecode build (var float triggers a broken
        # if-then-else decomposition), which is why the aggregate body is
        # compiled in fixed-point int space via compile_body, converting to
        # a natural-unit float only after the reduction.
        loop_var = self._fresh_loop_var()
        body, scale = self.compile_body(node.expr, loop_var)
        reduced = f"{node.op}({loop_var} in OFFERING where y[{loop_var}] = 1)( {body} )"
        text = self._to_natural_units(reduced, scale)

        _, inner_ub = self.bound_body(node.expr, loop_var)
        agg_fn = "sum" if node.op == "sum" else "max"  # safe (loose) bound for min too
        ub = f"{agg_fn}({loop_var} in OFFERING)( {inner_ub} )"
        return text, "0.0", ub

    # -- aggregate body (fixed-point int, one offering = loop_var) ------

    def compile_body(self, node, loop_var):
        """Compile a per-offering expression for use inside an aggregate.
        Returns (mzn_int_expr, scale). Only "+"/"-" between same-scale
        operands are supported here (the only combinations the QoS
        scenarios this compiler targets require); anything else raises.
        """
        if isinstance(node, Variable):
            if node.name in PER_OFFERING_VARIABLES:
                arr, scale = PER_OFFERING_VARIABLES[node.name]
                return f"{arr}[{loop_var}]", scale
            raise QosCompileError(
                f"'{node.name}' cannot be used inside an aggregate"
            )

        if isinstance(node, UnaryOp):
            text, scale = self.compile_body(node.expr, loop_var)
            return f"(-{text})", scale

        if isinstance(node, BinOp) and node.op in ("+", "-"):
            left_text, left_scale = self.compile_body(node.left, loop_var)
            right_text, right_scale = self.compile_body(node.right, loop_var)
            if left_scale != right_scale:
                raise QosCompileError(
                    "cannot combine values of different units inside an "
                    f"aggregate (e.g. {node.left!r} with {node.right!r})"
                )
            return f"({left_text} {node.op} {right_text})", left_scale

        raise QosCompileError(
            f"unsupported expression inside an aggregate: {node!r} "
            "(only +/- of same-unit per-offering variables is supported)"
        )

    def bound_body(self, node, loop_var):
        """Natural-unit (lower, upper) PAR bound for compile_body's result,
        as a function of the same loop_var (mirrors compile_body's cases)."""
        if isinstance(node, Variable):
            if node.name in PER_OFFERING_VARIABLES:
                return _natural_bound(node.name, loop_var)
            raise QosCompileError(f"'{node.name}' cannot be used inside an aggregate")

        if isinstance(node, UnaryOp):
            lb, ub = self.bound_body(node.expr, loop_var)
            return f"(-({ub}))", f"(-({lb}))"

        if isinstance(node, BinOp) and node.op in ("+", "-"):
            left_lb, left_ub = self.bound_body(node.left, loop_var)
            right_lb, right_ub = self.bound_body(node.right, loop_var)
            if node.op == "+":
                return f"({left_lb} + {right_lb})", f"({left_ub} + {right_ub})"
            return f"({left_lb} - {right_ub})", f"({left_ub} - {right_lb})"

        raise QosCompileError(f"unsupported expression inside an aggregate: {node!r}")

    def compile_constraint(self, constraint):
        left, _, _ = self.compile_expression(constraint.left)
        right, _, _ = self.compile_expression(constraint.right)
        comparator = COMPARATOR_TO_MZN[constraint.comparator]
        return f"constraint {left} {comparator} {right};"

    def compile_spec(self, spec):
        # QQSpec objectives are always minimised (scenario 2 achieves
        # maximising spend by minimising its negation: -sum(cost)).
        lines = [self.compile_constraint(c) for c in spec.constraints]
        if spec.objective is not None:
            text, lb, ub = self.compile_expression(spec.objective)
            # A bare `solve minimize <expr>;` can fail to find *any* solution
            # on this Gecode build unless the objective has an explicit,
            # tight bound -- see the Compiler docstring.
            lines.append(f"var ({lb})..({ub}): qos_objective;")
            lines.append(f"constraint qos_objective = {text};")
            lines.append("solve minimize qos_objective;")
        return "\n".join(lines)


def compile_spec_text(text):
    """Parse a QoS spec document and return the MiniZinc source fragment
    (constraints + a `solve minimize ...;`) to append after model.mzn."""
    spec = parse_spec(text)
    return Compiler(spec.weights).compile_spec(spec)
