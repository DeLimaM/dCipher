"""What a computed signal needs."""

from collections.abc import Sequence

from ..signals.definitions import Definitions
from .flow import Flow
from .live_table_error import LiveTableError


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
