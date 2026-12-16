"""The rate of a counter in the board's decoding table."""

from dataclasses import dataclass

from .flow import Flow
from .table_number import TableNumber


@dataclass(frozen=True)
class RateEntry:
    """The computation of a `Flow`'s rate; `counter`: place of the counter in the table."""

    flow: Flow
    counter: int

    @property
    def name(self) -> str:
        """Name of the signal."""
        return self.flow.rate

    def _durations(self) -> dict[str, float]:
        names = ("window", "min_span", "emit_every", "gap", "restart")
        return {name: float(getattr(self.flow, name)) for name in names}

    def to_json(self) -> dict[str, object]:
        """The entry in the JSON form of the table."""
        steps = {"modulo": self.flow.modulo, "max_step": self.flow.max_step}
        return {"kind": "rate", "name": self.name, "counter": self.counter, **steps, **self._durations()}

    def to_text(self) -> str:
        """The entry in the text form of the table."""
        durations = " ".join(map(TableNumber.text, self._durations().values()))
        steps = f"{TableNumber.text(self.flow.modulo)} {TableNumber.text(self.flow.max_step)}"
        return f"rate {self.name} {self.counter} {steps} {durations}"
