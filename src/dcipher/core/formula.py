"""Évaluation sûre des formules du fichier de définitions (pas d'eval).

Grammaire acceptée : nombres, variables (A, B, … ou noms de signaux),
+ - * / // % **, &, |, ^, <<, >>, parenthèses, moins unaire, min(), max(), abs().
"""

from __future__ import annotations

import ast
import operator
from collections.abc import Callable, Mapping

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
    """Formule invalide ou variable inconnue."""


class Formula:
    """Formule compilée une fois, évaluée à chaque réponse."""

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
        missing = self.names - variables.keys()
        if missing:
            raise FormulaError(f"missing variables {sorted(missing)} for {self.text!r}")
        return float(self._eval(self._body, variables))

    def _eval(self, node: ast.AST, v: Mapping[str, float]) -> float:
        if isinstance(node, ast.Constant):
            return node.value  # type: ignore[no-any-return]
        if isinstance(node, ast.Name):
            return v[node.id]
        if isinstance(node, ast.BinOp):
            return _BINOPS[type(node.op)](self._eval(node.left, v), self._eval(node.right, v))
        if isinstance(node, ast.UnaryOp):
            return _UNARY[type(node.op)](self._eval(node.operand, v))
        assert isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        return _FUNCS[node.func.id](*(self._eval(a, v) for a in node.args))


def byte_variables(data: bytes) -> dict[str, float]:
    """Octets de données → variables A, B, C… (convention SAE J1979)."""
    return {chr(ord("A") + i): b for i, b in enumerate(data[:26])}
