"""An asked signal in the board's decoding table."""

from dataclasses import dataclass

from ..signals.signal import UDS_READ_DID, Signal
from .rpn_formula import RpnFormula


@dataclass(frozen=True)
class PolledEntry:
    """The decoding of one diagnostic answer."""

    signal: Signal
    formula: RpnFormula

    @property
    def name(self) -> str:
        """Name of the signal."""
        return self.signal.name

    def to_json(self) -> dict[str, object]:
        """The entry in the JSON form of the table."""
        signal = self.signal
        request = {"service": signal.service, "ident": signal.ident, "bytes": signal.nbytes}
        return {"kind": "sig", "name": signal.name, **request, "rpn": self.formula.tokens}

    def to_text(self) -> str:
        """The entry in the text form of the table."""
        signal = self.signal
        width = 4 if signal.service == UDS_READ_DID else 2
        source = f"{signal.service:02X} {signal.ident:0{width}X} {signal.nbytes}"
        return f"sig {signal.name} {source} {self.formula}"
