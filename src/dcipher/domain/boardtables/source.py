"""A signal that gives a value of the MediaNav dashboard."""

from collections.abc import Mapping
from dataclasses import dataclass

from .table_number import TableNumber


@dataclass(frozen=True)
class Source:
    """A signal that gives a shown value: raw value * factor + offset. `valid`: the only raw values kept, all when
    empty; `skip`: raw values dropped. A dropped value counts as not received: the source keeps the previous one."""

    signal: str
    factor: float = 1.0
    offset: float = 0.0
    valid: tuple[float, ...] = ()
    skip: tuple[float, ...] = ()

    def keeps(self, raw: float) -> bool:
        """Whether the source keeps this raw value."""
        return (not self.valid or raw in self.valid) and raw not in self.skip

    def to_json(self, positions: Mapping[str, int]) -> dict[str, object]:
        """The source in the JSON form of the table; `positions`: place of each signal in the table."""
        return {
            "signal": positions[self.signal],
            "factor": self.factor,
            "offset": self.offset,
            "valid": list(self.valid),
            "skip": list(self.skip),
        }

    def to_text(self, positions: Mapping[str, int]) -> str:
        """The source in the text form of the table."""
        words = [str(positions[self.signal]), TableNumber.text(self.factor), TableNumber.text(self.offset)]
        words += [str(len(self.valid)), *map(TableNumber.text, self.valid)]
        words += [str(len(self.skip)), *map(TableNumber.text, self.skip)]
        return " ".join(words)
