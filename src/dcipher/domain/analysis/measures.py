"""What the dashboard shows: quantities, their sources in a trip."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MeasureSource:
    """A recorded signal that gives a measure: raw value × `factor` + `offset`.

    `valid`: the only raw values kept (two-bit switches: 0 and 3 mean "unavailable" and "invalid"), the others are
    skipped as if not received. `skip`: raw values skipped the same way (a byte at 0xFF, out of the physical range).
    `rest`: raw values up to this one read as 0, for a sensor whose last step flickers at rest.
    """

    signal: str
    factor: float = 1.0
    offset: float = 0.0
    valid: tuple[int, ...] | None = None
    skip: tuple[float, ...] = ()
    rest: float | None = None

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
        if self.rest is not None:
            form["rest"] = self.rest
        return form


# What the browser reads under another name, or only when it is set.
OPTIONAL_FIELDS = {
    "short": "short",
    "counter": "counter",
    "ref": "ref",
    "scale": "range",
    "clip": "clip",
    "cap": "cap",
    "smooth": "smooth",
    "warn": "warn",
    "crit": "crit",
    "low": "low",
    "state": "state",
    "labels": "labels",
    "on": "on",
}


@dataclass(frozen=True)
class Measure:
    """One physical quantity: one unit, one colour (its `kind`).

    Sources are tried in order: the first one present in the trip gives the value. Broadcast frames come first when they
    carry the same quantity: they arrive far more often than a polled PID.

    - `group`: section of the Measures page (`GROUPS` gives their order).
    - `scale`: scale of the curves, widened to the trip values unless `clip` (instantaneous consumption: spikes when
      stopped); without it, the scale follows the values. `cap`: ceiling applied after the source factor.
    - `smooth`: continuous quantity, interpolated between two close samples on the gauges during playback.
    - `steady`: counted in the statistics without what shakes the car (`TripSeries.counted`): a pothole is no record.
    - `state`: shown as text, `labels` gives the text of each raw value, `on` those that stand out.
    - `counter`: moves little and slowly, shown by its change over the trip. `ref`: the setpoint shown with the measure.
    - `warn`, `crit`, `low`: values from which the gauge changes colour.
    """

    id: str
    title: str
    kind: str
    unit: str
    digits: int
    group: str
    sources: tuple[MeasureSource, ...]
    short: str | None = None
    counter: bool = False
    ref: str | None = None
    scale: tuple[float, float] | None = None
    clip: bool = False
    cap: float | None = None
    smooth: bool = False
    steady: bool = False
    warn: float | None = None
    crit: float | None = None
    low: float | None = None
    state: bool = False
    labels: dict[int, str] | None = None
    on: tuple[int, ...] | None = None

    @classmethod
    def of(
        cls,
        group: str,
        ident: str,
        title: str,
        kind: str,
        unit: str,
        digits: int,
        signal: str,
        *,
        factor: float = 1.0,
        offset: float = 0.0,
        counter: bool = False,
        scale: tuple[float, float] | None = None,
        skip: tuple[float, ...] = (),
    ) -> Measure:
        """A measure given by a single signal; `skip`: its raw values that are not a measurement."""
        source = MeasureSource(signal, factor=factor, offset=offset, skip=skip)
        return cls(ident, title, kind, unit, digits, group, (source,), counter=counter, scale=scale)

    @classmethod
    def state_of(cls, ident: str, title: str, signal: str, labels: dict[int, str], on: tuple[int, ...]) -> Measure:
        """A state shown as text; `on`: raw values that stand out (pressed, open, on). Unlabelled values: unknown."""
        source = MeasureSource(signal, valid=tuple(labels))
        return cls(ident, title, "neutral", "", 0, "States", (source,), state=True, labels=labels, on=on)

    def scaled(self, source: MeasureSource, value: float) -> float:
        """Raw value of the source brought to the measure's unit: factor, offset, then optional ceiling."""
        value = value * source.factor + source.offset
        return min(value, self.cap) if self.cap is not None else value

    def to_json(self) -> dict[str, object]:
        """The form the browser reads: fields that are not set are left out."""
        form: dict[str, object] = {
            "id": self.id,
            "title": self.title,
            "type": self.kind,
            "unit": self.unit,
            "digits": self.digits,
            "group": self.group,
            "sources": [source.to_json() for source in self.sources],
        }
        for field, name in OPTIONAL_FIELDS.items():
            value = getattr(self, field)
            if value is not None and value is not False:
                form[name] = value
        return form
