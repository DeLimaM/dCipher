"""A broadcast signal in the board's decoding table."""

from dataclasses import dataclass

from ..signals.broadcast import Broadcast
from .rpn_formula import RpnFormula


@dataclass(frozen=True)
class BroadcastEntry:
    """The decoding of one value of a broadcast frame."""

    signal: Broadcast
    formula: RpnFormula

    @property
    def name(self) -> str:
        """Name of the signal."""
        return self.signal.name

    def to_json(self) -> dict[str, object]:
        """The entry in the JSON form of the table."""
        return {
            "kind": "bc",
            "name": self.signal.name,
            "can_id": self.signal.can_id,
            "bytes": self.signal.nbytes,
            "min_period": float(self.signal.min_period),
            "rpn": self.formula.tokens,
        }

    def to_text(self) -> str:
        """The entry in the text form of the table."""
        signal = self.signal
        return f"bc {signal.name} {signal.can_id:03X} {signal.nbytes} {float(signal.min_period)!r} {self.formula}"
