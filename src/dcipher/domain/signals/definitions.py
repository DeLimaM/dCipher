"""The signals of the car, as definitions.yaml describes them."""

from dataclasses import dataclass, field

from .broadcast import Broadcast
from .derived import Derived
from .engine_gate import EngineGate
from .signal import Signal

RESPONSE_IDS = range(0x7E8, 0x7F0)  # CAN identifiers of the diagnostic answers
UNSEEN = "unseen"  # status of a field the car has not yet been seen filling


@dataclass(frozen=True)
class Definitions:
    """Contents of definitions.yaml, checked, with lookups by request and by CAN identifier."""

    version: str
    sha256: str
    tx_id: int
    rx_id: int
    padding: int | None
    min_interval: float
    timeout: float
    signals: tuple[Signal, ...]
    derived: tuple[Derived, ...]
    broadcast: tuple[Broadcast, ...]
    engine: EngineGate | None
    _by_key: dict[tuple[int, int], Signal] = field(repr=False, compare=False)
    _by_can_id: dict[int, tuple[Broadcast, ...]] = field(repr=False, compare=False)

    @property
    def polled(self) -> tuple[Signal, ...]:
        """The signals requested from the ECU: those not marked `poll: false`."""
        return tuple(signal for signal in self.signals if signal.poll)

    def signal_for(self, service: int, ident: int) -> Signal | None:
        """The polled signal answering this service and identifier, if any."""
        return self._by_key.get((service, ident))

    def broadcast_for(self, can_id: int) -> tuple[Broadcast, ...]:
        """Broadcast signals carried by frame `can_id`."""
        return self._by_can_id.get(can_id, ())

    def statuses(self) -> dict[str, str]:
        """Status of each signal that has one."""
        return {entry.name: entry.status for entry in self.all_entries() if entry.status}

    def all_entries(self) -> tuple[Signal | Derived | Broadcast, ...]:
        """Every polled, derived and broadcast signal."""
        return (*self.signals, *self.derived, *self.broadcast)
