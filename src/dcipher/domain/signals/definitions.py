"""The signals of the car, as definitions.yaml describes them."""

from dataclasses import dataclass, field

from .formula import Formula

OBD_CURRENT_DATA = 0x01
UDS_READ_DID = 0x22


@dataclass(frozen=True)
class Signal:
    """Polled signal: request, answer bytes and formula."""

    name: str
    label: str
    unit: str
    service: int  # 0x01 (OBD PID) or 0x22 (UDS identifier)
    ident: int
    nbytes: int
    formula: Formula
    period: float
    status: str = ""  # empty: trusted; unseen, unverified, reduced_scale, refuted: see definitions.yaml
    poll: bool = True  # False: decoded (older trips carry its answers), not requested

    @property
    def request(self) -> bytes:
        """Request bytes that read this signal."""
        if self.service == OBD_CURRENT_DATA:
            return bytes([OBD_CURRENT_DATA, self.ident])
        return bytes([UDS_READ_DID, self.ident >> 8, self.ident & 0xFF])


@dataclass(frozen=True)
class Derived:
    """Signal computed from other signals."""

    name: str
    label: str
    unit: str
    formula: Formula
    status: str = ""
    trigger: frozenset[str] = frozenset()  # signals whose arrival recomputes it; empty: any of its inputs

    @property
    def triggers(self) -> frozenset[str]:
        """The signals whose new value recomputes this one."""
        return self.trigger or self.formula.names


@dataclass(frozen=True)
class Broadcast:
    """Value read from a frame broadcast on the bus, without a request."""

    name: str
    label: str
    unit: str
    can_id: int
    nbytes: int
    formula: Formula
    status: str = ""
    min_period: float = 0.0  # seconds between two samples: these frames can arrive at 100 Hz


@dataclass(frozen=True)
class EngineGate:
    """Engine running according to a broadcast frame: big-endian integer of `nbytes` bytes from `first_byte`,
    at least `min_raw`. The board only polls the ECU with the engine running."""

    can_id: int
    first_byte: int
    nbytes: int
    min_raw: int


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
