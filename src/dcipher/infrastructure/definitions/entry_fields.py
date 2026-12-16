"""Reading of one entry of the definitions file."""

from typing import Any

from ...domain.signals.formula import BYTE_NAMES, Formula
from ...domain.signals.formula_error import FormulaError
from .definition_error import DefinitionError


class EntryFields:
    """The checked fields of one mapping of the file; `where` names it in the errors."""

    def __init__(self, entry: dict[str, Any], where: str) -> None:
        self._entry = entry
        self._where = where

    def integer(self, key: str, low: int, high: int) -> int:
        """Integer between `low` and `high`, required."""
        value = self._entry.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
            raise DefinitionError(f"{self._where}: '{key}' must be an integer between {low:#x} and {high:#x}")
        return value

    def positive(self, key: str, default: float) -> float:
        """Number above zero."""
        value = self._entry.get(key, default)
        if not isinstance(value, int | float) or isinstance(value, bool) or value <= 0:
            raise DefinitionError(f"{self._where}: '{key}' must be a number > 0")
        return float(value)

    def not_negative(self, key: str) -> float:
        """Number, zero if absent."""
        value = self._entry.get(key, 0.0)
        if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
            raise DefinitionError(f"{self._where}: '{key}' must be a number >= 0")
        return float(value)

    def flag(self, key: str) -> bool:
        """Boolean, true if absent."""
        value = self._entry.get(key, True)
        if not isinstance(value, bool):
            raise DefinitionError(f"{self._where}: '{key}' must be true or false")
        return value

    def text(self, key: str, default: str = "") -> str:
        """Text as written."""
        return str(self._entry.get(key, default))

    def formula(self) -> Formula:
        """The `formula` field, required."""
        text = self._entry.get("formula")
        if not isinstance(text, str):
            raise DefinitionError(f"{self._where}: missing formula")
        try:
            return Formula(text)
        except FormulaError as exc:
            raise DefinitionError(f"{self._where}: {exc}") from exc

    def byte_formula(self, nbytes: int) -> Formula:
        """The `formula` field, over the first `nbytes` data bytes."""
        formula = self.formula()
        allowed = set(BYTE_NAMES[:nbytes])
        if not formula.names <= allowed:
            unknown = sorted(formula.names - allowed)
            raise DefinitionError(f"{self._where}: variables {unknown} outside the {nbytes} bytes")
        return formula
