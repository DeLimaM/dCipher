"""The lines of the decoding table."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from ..signals.definitions import UDS_READ_DID, Broadcast, Definitions, Signal
from .rpn import LiveTableError, RpnFormula, TableNumber

FLOW_RING = 64  # LIVE_FLOW_RING: counter steps and speed samples a flow keeps


@dataclass(frozen=True)
class Flow:
    """A counter made into a rate, and the rate into a quantity per distance, from what was received so far.

    `rate`: the counter's steps (modulo `modulo`, a step above `max_step` is a reset, left out) over the last `window`
    seconds, divided by the span covered (`window`, shorter after a start or a pause), given once the span reaches
    `min_span` and at most every `emit_every` seconds. No change for more than `gap` seconds: the rate is 0 at once,
    and the next change starts a new span, as if `restart` seconds old. `per`: rate * factor * scale over the mean of
    the speed samples of the same span, no value (NaN) below `min_speed`."""

    rate: str
    per: str
    counter: str
    speed: str
    modulo: int
    max_step: int
    window: float
    min_span: float
    emit_every: float
    gap: float
    restart: float
    factor: float
    scale: float
    min_speed: float

    def check(self, defs: Definitions) -> None:
        """LiveTableError if the board could not compute this flow from these definitions."""
        broadcast = {entry.name: entry for entry in defs.broadcast}
        speed = broadcast.get(self.speed)
        if speed is None or self.counter not in broadcast:
            raise LiveTableError(f"flow {self.rate}: counter and speed must be broadcast signals")
        if speed.min_period <= 0 or self.window / speed.min_period + 1 > FLOW_RING:
            raise LiveTableError(f"flow {self.per}: {self.speed} can give more than {FLOW_RING} samples per window")
        if not (self.modulo > 0 and 0 <= self.max_step < self.modulo and self.window > 0 and self.gap > 0):
            raise LiveTableError(f"flow {self.rate}: modulo, max_step, window or gap out of range")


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


# Limits of the board's table (livecore.h): a table it would refuse is never served.
MAX_SOURCES = 4  # LIVE_MAX_SOURCES
MAX_FILTER = 8  # LIVE_MAX_FILTER
KEY_SIZE = 20  # LIVE_KEY_SIZE
VALUE_CHARS = 11  # LIVE_VALUE_CHARS
MAX_DIGITS = 6


@dataclass(frozen=True)
class Output:
    """A value shown on the dashboard: its key, decimals, its sources in order, and a ceiling (None: none)."""

    key: str
    digits: int
    sources: tuple[Source, ...]
    cap: float | None = None

    def check(self) -> None:
        """LiveTableError if the board would refuse this output."""
        if len(self.key.encode()) >= KEY_SIZE or not self.key.isidentifier():
            raise LiveTableError(f"key {self.key!r}")
        if not 0 <= self.digits <= MAX_DIGITS or not 1 <= len(self.sources) <= MAX_SOURCES:
            raise LiveTableError(f"{self.key}: {self.digits} digits, {len(self.sources)} sources")
        if any(len(source.valid) > MAX_FILTER or len(source.skip) > MAX_FILTER for source in self.sources):
            raise LiveTableError(f"{self.key}: more than {MAX_FILTER} valid or skipped values")

    def to_json(self, positions: Mapping[str, int]) -> dict[str, object]:
        """The output in the JSON form of the table; `positions`: place of each signal in the table."""
        sources = [source.to_json(positions) for source in self.sources]
        return {"key": self.key, "digits": self.digits, "cap": self.cap, "sources": sources}

    def to_text(self, positions: Mapping[str, int]) -> str:
        """The output in the text form of the table."""
        cap = "-" if self.cap is None else TableNumber.text(self.cap)
        sources = [source.to_text(positions) for source in self.sources]
        return " ".join(["out", self.key, str(self.digits), cap, str(len(self.sources)), *sources])

    def written(self, value: float) -> str | None:
        """A value as the board writes it: `digits` decimals, "-0" written "0", None when it does not fit."""
        text = f"{value:.{self.digits}f}"
        if text.startswith("-") and set(text[1:]) <= {"0", "."}:
            text = text[1:]
        return text if len(text) <= VALUE_CHARS else None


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


class SignalDependencies:
    """Finds the signals each signal is computed from: the inputs of derived signals and of the flow."""

    def __init__(self, defs: Definitions, flow: Flow | None = None) -> None:
        self._inputs = {derived.name: derived.formula.names | derived.triggers for derived in defs.derived}
        if flow is not None:
            self._inputs[flow.rate] = frozenset({flow.counter})
            self._inputs[flow.per] = frozenset({flow.rate, flow.speed})
        self._known = {entry.name for entry in defs.all_entries()} | set(self._inputs)

    def of(self, signals: Sequence[str]) -> set[str]:
        """Every signal these depend on: themselves, and the inputs of the computed ones, recursively."""
        waiting = list(signals)
        found: set[str] = set()
        while waiting:
            name = waiting.pop()
            if name in found:
                continue
            if name not in self._known:
                raise LiveTableError(f"unknown signal {name}")
            found.add(name)
            waiting.extend(self._inputs.get(name, ()))
        return found
