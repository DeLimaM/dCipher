"""Where a measure finds its value."""

from dataclasses import dataclass


@dataclass(frozen=True)
class MeasureSource:
    """A recorded signal that gives a measure: raw value × `factor` + `offset`.

    `valid`: the only raw values kept (two-bit switches: 0 and 3 mean "unavailable" and "invalid"), the others are
    skipped as if not received. `skip`: raw values skipped the same way (a byte at 0xFF, out of the physical range).
    """

    signal: str
    factor: float = 1.0
    offset: float = 0.0
    valid: tuple[int, ...] | None = None
    skip: tuple[int, ...] = ()

    def to_json(self) -> dict[str, object]:
        """The form the browser reads: what differs from a plain signal."""
        form: dict[str, object] = {"s": self.signal}
        if self.factor != 1.0:
            form["k"] = self.factor
        if self.offset:
            form["b"] = self.offset
        if self.valid is not None:
            form["valid"] = self.valid
        if self.skip:
            form["skip"] = self.skip
        return form
