"""Formulas and numbers in the form the board computes."""

import ast
import math
from collections.abc import Mapping


class LiveTableError(ValueError):
    """Table the board must not receive."""


MAX_EXACT_INT = 2**53  # integers the board keeps exact in a double


class TableNumber:
    """Writes the numbers of the table so that the board reads back exactly the same ones."""

    @staticmethod
    def text(value: object) -> str:
        """A constant as Python wrote it: an int without a dot, a float by its repr (read back exactly by strtod)."""
        if isinstance(value, int) and not isinstance(value, bool):
            if abs(value) >= MAX_EXACT_INT:
                raise LiveTableError(f"constant {value} (not exact in a double)")
            return str(value)
        if not isinstance(value, float) or not math.isfinite(value):
            raise LiveTableError(f"constant {value!r}")
        return repr(value)


BINARY_TOKENS = {
    ast.Add: "+",
    ast.Sub: "-",
    ast.Mult: "*",
    ast.Div: "/",
    ast.FloorDiv: "//",
    ast.Mod: "%",
    ast.BitAnd: "&",
    ast.BitOr: "|",
    ast.BitXor: "^",
    ast.LShift: "<<",
    ast.RShift: ">>",
}
BYTE_NAMES = "ABCDEFGH"
MAX_STACK = 16  # LIVE_MAX_STACK


class RpnFormula:
    """A formula in postfix form: its operands, then the operation.

    `positions`: place in the table of the signals a derived signal reads; None: the variables are data bytes.
    """

    def __init__(self, text: str, positions: Mapping[str, int] | None = None) -> None:
        self._text = text
        self._positions = positions
        self.tokens: list[str] = []
        self._walk(ast.parse(text, mode="eval").body)
        self._check_stack()

    def __str__(self) -> str:
        return " ".join(self.tokens)

    @property
    def constants(self) -> int:
        """Number of constants of the formula."""
        return sum(1 for token in self.tokens if token[0].isdigit())

    def _walk(self, node: ast.AST) -> None:
        if isinstance(node, ast.Constant):
            self.tokens.append(TableNumber.text(node.value))
        elif isinstance(node, ast.Name):
            self.tokens.append(self._variable(node.id))
        elif isinstance(node, ast.BinOp) and type(node.op) in BINARY_TOKENS:
            self._walk(node.left)
            self._walk(node.right)
            self.tokens.append(BINARY_TOKENS[type(node.op)])
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub | ast.UAdd):
            self._walk(node.operand)
            if isinstance(node.op, ast.USub):
                self.tokens.append("neg")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            for argument in node.args:
                self._walk(argument)
            self.tokens.append(self._function(node.func.id, len(node.args)))
        else:
            raise LiveTableError(f"{type(node).__name__} not handled by the board, in {self._text!r}")

    def _variable(self, name: str) -> str:
        if self._positions is None:
            if name not in BYTE_NAMES:
                raise LiveTableError(f"variable {name} in {self._text!r}")
            return name
        if name not in self._positions:
            raise LiveTableError(f"signal {name} missing from the table, in {self._text!r}")
        return f"#{self._positions[name]}"

    def _function(self, name: str, arguments: int) -> str:
        if name == "abs" and arguments == 1:
            return "abs"
        if name in ("min", "max") and 2 <= arguments <= 9:
            return f"{name}{arguments}"
        raise LiveTableError(f"{name}() with {arguments} arguments in {self._text!r}")

    def _check_stack(self) -> None:
        depth = 0
        for token in self.tokens:
            if token in ("neg", "abs"):
                continue
            if token in BINARY_TOKENS.values():
                depth -= 1
            elif token[:3] in ("min", "max"):
                depth -= int(token[3]) - 1
            else:
                depth += 1
            if depth > MAX_STACK:
                raise LiveTableError(f"more than {MAX_STACK} values on the stack for {self._text!r}")
