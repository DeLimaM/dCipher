"""A derived signal in the board's decoding table."""

from dataclasses import dataclass

from .rpn_formula import RpnFormula


@dataclass(frozen=True)
class DerivedEntry:
    """The computation of one signal from others, done when one of its `triggers` (places in the table) arrives."""

    name: str
    triggers: tuple[int, ...]
    formula: RpnFormula

    def to_json(self) -> dict[str, object]:
        """The entry in the JSON form of the table."""
        return {"kind": "der", "name": self.name, "triggers": list(self.triggers), "rpn": self.formula.tokens}

    def to_text(self) -> str:
        """The entry in the text form of the table."""
        triggers = " ".join(map(str, self.triggers))
        return f"der {self.name} {len(self.triggers)} {triggers} {self.formula}"
