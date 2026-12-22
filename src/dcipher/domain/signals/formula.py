"""Safe evaluation of the formulas in the definitions file (no eval).

Accepted grammar: numbers, variables (A, B, … or signal names),
+ - * / // % **, &, |, ^, <<, >>, parentheses, unary minus, min(), max(), abs().
"""

import ast
import operator
from collections.abc import Callable, Mapping
from typing import cast


class FormulaError(ValueError):
    """Invalid formula or unknown variable."""


BINARY_OPERATORS: dict[type, Callable[[float, float], float]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.BitAnd: operator.and_,
    ast.BitOr: operator.or_,
    ast.BitXor: operator.xor,
    ast.LShift: operator.lshift,
    ast.RShift: operator.rshift,
}
UNARY_OPERATORS: dict[type, Callable[[float], float]] = {ast.USub: operator.neg, ast.UAdd: operator.pos}
FUNCTIONS: dict[str, Callable[..., float]] = {"min": min, "max": max, "abs": abs}
BYTE_NAMES = tuple(chr(ord("A") + i) for i in range(26))


class Formula:
    """Formula compiled once, evaluated on each answer."""

    def __init__(self, text: str) -> None:
        self.text = text
        try:
            tree = ast.parse(text, mode="eval")
        except SyntaxError as exc:
            raise FormulaError(f"invalid syntax: {text!r}") from exc
        self._body = tree.body
        self.names: frozenset[str] = frozenset()
        names: set[str] = set()
        self._check(self._body, names)
        self.names = frozenset(names)
        self._evaluate = self._compile(self._body)

    def _check(self, node: ast.AST, names: set[str]) -> None:
        if isinstance(node, ast.Constant):
            if not isinstance(node.value, int | float) or isinstance(node.value, bool):
                raise FormulaError(f"non-numeric constant in {self.text!r}")
        elif isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.BinOp) and type(node.op) in BINARY_OPERATORS:
            self._check(node.left, names)
            self._check(node.right, names)
        elif isinstance(node, ast.UnaryOp) and type(node.op) in UNARY_OPERATORS:
            self._check(node.operand, names)
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in FUNCTIONS
            and not node.keywords
        ):
            for arg in node.args:
                self._check(arg, names)
        else:
            raise FormulaError(f"forbidden element ({type(node).__name__}) in {self.text!r}")

    def __call__(self, variables: Mapping[str, float]) -> float:
        """The formula's value for these variables; FormulaError if one is missing."""
        try:
            return float(self._evaluate(variables))
        except KeyError:
            missing = sorted(self.names - variables.keys())
            raise FormulaError(f"missing variables {missing} for {self.text!r}") from None

    @staticmethod
    def _compile(node: ast.AST) -> Callable[[Mapping[str, float]], float]:
        """The checked tree turned into nested closures: no tree walk on each answer."""
        if isinstance(node, ast.Constant):
            value = cast(float, node.value)  # int or float, checked by _check
            return lambda variables: value
        if isinstance(node, ast.Name):
            return operator.itemgetter(node.id)
        if isinstance(node, ast.BinOp):
            op, left, right = BINARY_OPERATORS[type(node.op)], Formula._compile(node.left), Formula._compile(node.right)
            return lambda variables: op(left(variables), right(variables))
        if isinstance(node, ast.UnaryOp):
            unary, operand = UNARY_OPERATORS[type(node.op)], Formula._compile(node.operand)
            return lambda variables: unary(operand(variables))
        assert isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        func, args = FUNCTIONS[node.func.id], [Formula._compile(arg) for arg in node.args]
        return lambda variables: func(*[arg(variables) for arg in args])

    @staticmethod
    def byte_variables(data: bytes) -> dict[str, float]:
        """Data bytes → variables A, B, C… (SAE J1979 convention)."""
        return dict(zip(BYTE_NAMES, data, strict=False))
