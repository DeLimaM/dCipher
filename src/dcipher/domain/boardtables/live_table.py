"""The board's live decoding table, drawn from definitions.yaml (format in firmware/components/livecore/livecore.h).

The table lets the board decode the bus for the MediaNav dashboard with the NAS decoder's meaning (`Decoder`): it
holds the signals needed and their formulas in postfix form, and the values shown with their sources. A source works
as a source of the NAS catalogue (`measure_catalog`): factor then offset, `valid` and `skip` raw values, a cap on
the output. A counter flow (`Flow`) turns a counter into a rate and the rate into a quantity per distance, as the NAS
dashboard does (`CounterFlow`) but live: from what has been received so far.
"""

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import Self

from ..signals.broadcast import Broadcast
from ..signals.definitions import Definitions
from ..signals.derived import Derived
from ..signals.signal import Signal
from .broadcast_entry import BroadcastEntry
from .derived_entry import DerivedEntry
from .flow import Flow
from .live_table_error import LiveTableError
from .output import Output
from .per_distance_entry import PerDistanceEntry
from .polled_entry import PolledEntry
from .rate_entry import RateEntry
from .rpn_formula import RpnFormula
from .signal_dependencies import SignalDependencies

TEXT_FORMAT = "dcipher-decode 1"
# Limits of the board's table (livecore.h): a table it would refuse is never served.
# Limits of the board's table (livecore.h): a table it would refuse is never served.
MAX_SIGNALS = 160  # LIVE_MAX_SIGNALS
MAX_TOKENS = 2048  # LIVE_MAX_TOKENS
MAX_CONSTS = 384  # LIVE_MAX_CONSTS
MAX_OUTPUTS = 28  # LIVE_MAX_OUTPUTS
MAX_TRIGGERS = 4  # LIVE_MAX_TRIGGERS
NAME_SIZE = 24  # LIVE_NAME_SIZE, terminating NUL included

FormulaEntry = PolledEntry | BroadcastEntry | DerivedEntry
Entry = FormulaEntry | RateEntry | PerDistanceEntry


@dataclass(frozen=True)
class LiveTable:
    """The decoding of the values the MediaNav dashboard shows, as the board does it."""

    version: str
    entries: tuple[Entry, ...]
    outputs: tuple[Output, ...]

    @classmethod
    def of(cls, defs: Definitions, outputs: Sequence[Output], flow: Flow | None = None) -> Self:
        """The table that gives `outputs`; LiveTableError if the board would refuse it. The flow's entries come last,
        and only when some output reads them."""
        if not 1 <= len(outputs) <= MAX_OUTPUTS:
            raise LiveTableError(f"{len(outputs)} outputs (1..{MAX_OUTPUTS})")
        used = SignalDependencies(defs, flow).of([source.signal for output in outputs for source in output.sources])
        every: list[Signal | Broadcast | Derived] = [*defs.signals, *defs.broadcast, *defs.derived]
        signals = [signal for signal in every if signal.name in used]
        names = [signal.name for signal in signals]
        read_flow = flow if flow is not None and {flow.rate, flow.per} & used else None
        if read_flow is not None:
            names += [read_flow.rate, read_flow.per]
        if len(names) > MAX_SIGNALS:
            raise LiveTableError(f"{len(names)} signals (> {MAX_SIGNALS})")
        for name in names:
            if len(name.encode()) >= NAME_SIZE or not name.isidentifier():
                raise LiveTableError(f"signal name {name!r}")
        positions = {name: position for position, name in enumerate(names)}
        formulas = [cls._entry(signal, positions) for signal in signals]
        entries: list[Entry] = [*formulas]
        if read_flow is not None:
            entries += cls._flow_entries(read_flow, defs, positions)
        for output in outputs:
            output.check()
        cls._check_size(formulas)
        table = cls(defs.version, tuple(entries), tuple(outputs))
        table.to_text()  # every number is one the text can carry exactly, or LiveTableError
        return table

    @staticmethod
    def _entry(signal: Signal | Broadcast | Derived, positions: Mapping[str, int]) -> FormulaEntry:
        if isinstance(signal, Derived):
            triggers = tuple(sorted(positions[trigger] for trigger in signal.triggers))
            if len(triggers) > MAX_TRIGGERS:
                raise LiveTableError(f"{signal.name}: {len(triggers)} triggers (> {MAX_TRIGGERS})")
            return DerivedEntry(signal.name, triggers, RpnFormula(signal.formula.text, positions))
        formula = RpnFormula(signal.formula.text)  # bytes within `nbytes`: checked when the definitions are read
        if isinstance(signal, Signal):
            return PolledEntry(signal, formula)
        return BroadcastEntry(signal, formula)

    @staticmethod
    def _flow_entries(flow: Flow, defs: Definitions, positions: Mapping[str, int]) -> list[Entry]:
        flow.check(defs)
        rate = RateEntry(flow, counter=positions[flow.counter])
        return [rate, PerDistanceEntry(flow, rate=positions[flow.rate], speed=positions[flow.speed])]

    @staticmethod
    def _check_size(entries: Sequence[FormulaEntry]) -> None:
        tokens = sum(len(entry.formula.tokens) for entry in entries)
        constants = sum(entry.formula.constants for entry in entries)
        if tokens > MAX_TOKENS or constants > MAX_CONSTS:
            raise LiveTableError(f"{tokens} tokens, {constants} constants (limits {MAX_TOKENS}, {MAX_CONSTS})")

    @cached_property
    def _positions(self) -> dict[str, int]:
        return {entry.name: position for position, entry in enumerate(self.entries)}

    def _content(self) -> dict[str, object]:
        return {
            "version": self.version,
            "signals": [entry.to_json() for entry in self.entries],
            "outputs": [output.to_json(self._positions) for output in self.outputs],
        }

    @cached_property
    def etag(self) -> str:
        """Hash of the table, so that the board only takes it again when it changes."""
        canonical = json.dumps(self._content(), sort_keys=True, separators=(",", ":")).encode()
        return hashlib.sha256(canonical).hexdigest()[:16]

    def to_json(self) -> dict[str, object]:
        """The table, ready to serve as JSON."""
        return {**self._content(), "etag": self.etag}

    def to_text(self) -> str:
        """The same table in the text format read by the board (`live_table_parse`)."""
        lines = [
            TEXT_FORMAT,
            f"etag {self.etag}",
            f"version {self.version}",
            f"signals {len(self.entries)}",
            *(entry.to_text() for entry in self.entries),
            *(output.to_text(self._positions) for output in self.outputs),
            f"end {len(self.outputs)}",
        ]
        return "\n".join(lines) + "\n"
