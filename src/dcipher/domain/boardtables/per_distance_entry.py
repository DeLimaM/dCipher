"""The quantity per distance in the board's decoding table."""

from dataclasses import dataclass

from .flow import Flow
from .table_number import TableNumber


@dataclass(frozen=True)
class PerDistanceEntry:
    """The computation of a `Flow`'s quantity per distance; `rate`, `speed`: places of its inputs in the table."""

    flow: Flow
    rate: int
    speed: int

    @property
    def name(self) -> str:
        """Name of the signal."""
        return self.flow.per

    def _numbers(self) -> dict[str, float]:
        return {name: float(getattr(self.flow, name)) for name in ("factor", "scale", "min_speed")}

    def to_json(self) -> dict[str, object]:
        """The entry in the JSON form of the table."""
        return {"kind": "per", "name": self.name, "rate": self.rate, "speed": self.speed, **self._numbers()}

    def to_text(self) -> str:
        """The entry in the text form of the table."""
        numbers = " ".join(map(TableNumber.text, self._numbers().values()))
        return f"per {self.name} {self.rate} {self.speed} {numbers}"
