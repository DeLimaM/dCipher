"""Safe evaluation of the formulas in the definitions file (no eval).

Accepted grammar: numbers, variables (A, B, … or signal names),
+ - * / // % **, &, |, ^, <<, >>, parentheses, unary minus, min(), max(), abs().
"""

from __future__ import annotations

import ast
import operator
from collections.abc import Callable, Mapping
from typing import cast

_BINOPS: dict[type, Callable[[float, float], float]] = {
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
_UNARY: dict[type, Callable[[float], float]] = {ast.USub: operator.neg, ast.UAdd: operator.pos}
_FUNCS: dict[str, Callable[..., float]] = {"min": min, "max": max, "abs": abs}


class FormulaError(ValueError):
    """Invalid formula or unknown variable."""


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
        self._fn = self._compile(self._body)

    def _check(self, node: ast.AST, names: set[str]) -> None:
        if isinstance(node, ast.Constant):
            if not isinstance(node.value, int | float) or isinstance(node.value, bool):
                raise FormulaError(f"non-numeric constant in {self.text!r}")
        elif isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
            self._check(node.left, names)
            self._check(node.right, names)
        elif isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
            self._check(node.operand, names)
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in _FUNCS
            and not node.keywords
        ):
            for arg in node.args:
                self._check(arg, names)
        else:
            raise FormulaError(f"forbidden element ({type(node).__name__}) in {self.text!r}")

    def __call__(self, variables: Mapping[str, float]) -> float:
        """The formula's value for these variables; FormulaError if one is missing."""
        try:
            return float(self._fn(variables))
        except KeyError:
            missing = sorted(self.names - variables.keys())
            raise FormulaError(f"missing variables {missing} for {self.text!r}") from None

    @staticmethod
    def _compile(node: ast.AST) -> Callable[[Mapping[str, float]], float]:
        """The checked tree turned into nested closures: no tree walk on each answer."""
        if isinstance(node, ast.Constant):
            value = cast(float, node.value)  # int or float, checked by _check
            return lambda v: value
        if isinstance(node, ast.Name):
            return operator.itemgetter(node.id)
        if isinstance(node, ast.BinOp):
            op, left, right = _BINOPS[type(node.op)], Formula._compile(node.left), Formula._compile(node.right)
            return lambda v: op(left(v), right(v))
        if isinstance(node, ast.UnaryOp):
            unary, operand = _UNARY[type(node.op)], Formula._compile(node.operand)
            return lambda v: unary(operand(v))
        assert isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        func, args = _FUNCS[node.func.id], [Formula._compile(a) for a in node.args]
        return lambda v: func(*[a(v) for a in args])


_LETTERS = tuple(chr(ord("A") + i) for i in range(26))


def byte_variables(data: bytes) -> dict[str, float]:
    """Data bytes → variables A, B, C… (SAE J1979 convention)."""
    return dict(zip(_LETTERS, data, strict=False))
