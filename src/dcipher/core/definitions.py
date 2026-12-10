"""Loading and validation of the definitions file (definitions.yaml)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .formula import Formula, FormulaError
from .whitelist import ForbiddenRequest, check_request, check_tx_id

OBD_CURRENT_DATA = 0x01
UDS_READ_DID = 0x22
RESPONSE_IDS = range(0x7E8, 0x7F0)
UNSEEN = "unseen"  # status of a field the car has not yet been seen filling
# Safe loader, with libyaml when PyYAML was built with it: much faster than the pure-Python parser.
YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


class DefinitionError(ValueError):
    """Invalid definitions file."""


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
    poll: bool = True  # False: still decoded (older trips carry its answers), no longer requested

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
class EngineGate:
    """Engine running according to a broadcast frame: big-endian integer of `nbytes` bytes from `first_byte`,
    at least `min_raw`. The board only polls the ECU with the engine running."""

    can_id: int
    first_byte: int
    nbytes: int
    min_raw: int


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
        return tuple(s for s in self.signals if s.poll)

    def signal_for(self, service: int, ident: int) -> Signal | None:
        """The polled signal answering this service and identifier, if any."""
        return self._by_key.get((service, ident))

    def broadcast_for(self, can_id: int) -> tuple[Broadcast, ...]:
        """Broadcast signals carried by frame `can_id`."""
        return self._by_can_id.get(can_id, ())

    def statuses(self) -> dict[str, str]:
        """Status of each signal that has one."""
        return {x.name: x.status for x in self.all_entries() if x.status}

    def all_entries(self) -> tuple[Signal | Derived | Broadcast, ...]:
        """Every polled, derived and broadcast signal."""
        return (*self.signals, *self.derived, *self.broadcast)


def _int(entry: dict[str, Any], key: str, lo: int, hi: int, where: str) -> int:
    value = entry.get(key)
    if not isinstance(value, int) or isinstance(value, bool) or not lo <= value <= hi:
        raise DefinitionError(f"{where}: '{key}' must be an integer between {lo:#x} and {hi:#x}")
    return value


def _positive(entry: dict[str, Any], key: str, default: float, where: str) -> float:
    value = entry.get(key, default)
    if not isinstance(value, int | float) or isinstance(value, bool) or value <= 0:
        raise DefinitionError(f"{where}: '{key}' must be a number > 0")
    return float(value)


def _engine_gate(poll: dict[str, Any]) -> EngineGate | None:
    entry = poll.get("engine")
    if entry is None:
        return None
    if not isinstance(entry, dict):
        raise DefinitionError("poll.engine: must be a mapping")
    where = "poll.engine"
    first_byte = _int(entry, "first_byte", 0, 7, where)
    nbytes = _int(entry, "bytes", 1, min(4, 8 - first_byte), where)  # the board reads 32 bits at most
    can_id = _int(entry, "can_id", 0, 0x7FF, where)
    return EngineGate(can_id, first_byte, nbytes, _int(entry, "min_raw", 0, (1 << 8 * nbytes) - 1, where))


def _formula(text: Any, where: str) -> Formula:
    if not isinstance(text, str):
        raise DefinitionError(f"{where}: missing formula")
    try:
        return Formula(text)
    except FormulaError as exc:
        raise DefinitionError(f"{where}: {exc}") from exc


def _flag(entry: dict[str, Any], key: str, where: str) -> bool:
    value = entry.get(key, True)
    if not isinstance(value, bool):
        raise DefinitionError(f"{where}: '{key}' must be true or false")
    return value


def _signal(entry: dict[str, Any], index: int) -> Signal:
    where = f"signal #{index + 1}"
    name = entry.get("name")
    if not isinstance(name, str) or not name.isidentifier():
        raise DefinitionError(f"{where}: 'name' must be an identifier (letters, digits, _)")
    where = f"signal {name}"
    if ("obd_pid" in entry) == ("uds_did" in entry):
        raise DefinitionError(f"{where}: give obd_pid OR uds_did")
    if "obd_pid" in entry:
        service, ident = OBD_CURRENT_DATA, _int(entry, "obd_pid", 0x01, 0xFF, where)
        if ident % 0x20 == 0:
            raise DefinitionError(f"{where}: PID 0x{ident:02X} is a supported-PIDs mask")
    else:
        service, ident = UDS_READ_DID, _int(entry, "uds_did", 0x0000, 0xFFFF, where)
    nbytes = _int(entry, "bytes", 1, 8, where)
    formula = _formula(entry.get("formula"), where)
    allowed = {chr(ord("A") + i) for i in range(nbytes)}
    if not formula.names <= allowed:
        raise DefinitionError(f"{where}: variables {sorted(formula.names - allowed)} outside the {nbytes} bytes")
    signal = Signal(
        name=name,
        label=str(entry.get("label", name)),
        unit=str(entry.get("unit", "")),
        service=service,
        ident=ident,
        nbytes=nbytes,
        formula=formula,
        period=_positive(entry, "period", 1.0, where),
        status=str(entry.get("status", "")),
        poll=_flag(entry, "poll", where),
    )
    try:
        check_request(signal.request)
    except ForbiddenRequest as exc:  # pragma: no cover - services fixed above
        raise DefinitionError(f"{where}: {exc}") from exc
    return signal


def _broadcast_period(entry: dict[str, Any], where: str) -> float:
    period = entry.get("min_period", 0.0)
    if isinstance(period, bool) or not isinstance(period, int | float) or period < 0:
        raise DefinitionError(f"{where}: 'min_period' must be a number >= 0")
    return float(period)


def _broadcast(entry: dict[str, Any], index: int) -> Broadcast:
    where = f"broadcast frame #{index + 1}"
    name = entry.get("name")
    if not isinstance(name, str) or not name.isidentifier():
        raise DefinitionError(f"{where}: 'name' invalid")
    where = f"broadcast frame {name}"
    can_id = _int(entry, "can_id", 0, 0x7FF, where)
    if can_id in RESPONSE_IDS:
        raise DefinitionError(f"{where}: 0x{can_id:03X} is reserved for diagnostic responses")
    nbytes = _int(entry, "bytes", 1, 8, where)
    formula = _formula(entry.get("formula"), where)
    allowed = {chr(ord("A") + i) for i in range(nbytes)}
    if not formula.names <= allowed:
        raise DefinitionError(f"{where}: variables {sorted(formula.names - allowed)} outside the {nbytes} bytes")
    return Broadcast(
        name,
        str(entry.get("label", name)),
        str(entry.get("unit", "")),
        can_id,
        nbytes,
        formula,
        str(entry.get("status", "")),
        _broadcast_period(entry, where),
    )


def parse(text: str) -> Definitions:
    """Definitions from YAML text; DefinitionError if anything is invalid."""
    try:
        doc = yaml.load(text, Loader=YAML_LOADER)
    except yaml.YAMLError as exc:
        raise DefinitionError(f"invalid YAML: {exc}") from exc
    if not isinstance(doc, dict):
        raise DefinitionError("the file must be a YAML mapping")
    version = doc.get("version")
    if not isinstance(version, str | int):
        raise DefinitionError("'version' missing")
    ecu = doc.get("ecu") or {}
    tx_id = _int(ecu, "tx_id", 0, 0x7FF, "ecu")
    try:
        check_tx_id(tx_id)
    except ForbiddenRequest as exc:
        raise DefinitionError(f"ecu: {exc}") from exc
    rx_id = _int(ecu, "rx_id", RESPONSE_IDS.start, RESPONSE_IDS.stop - 1, "ecu")
    padding = ecu.get("padding")
    if padding is not None:
        padding = _int(ecu, "padding", 0, 0xFF, "ecu")
    poll = doc.get("poll") or {}

    signals = tuple(_signal(e, i) for i, e in enumerate(doc.get("signals") or []))
    names = [s.name for s in signals]
    by_key: dict[tuple[int, int], Signal] = {}
    for s in signals:
        if (s.service, s.ident) in by_key:
            raise DefinitionError(f"signal {s.name}: source already used by {by_key[(s.service, s.ident)].name}")
        by_key[(s.service, s.ident)] = s

    # Before derived signals: a derived signal can read a broadcast frame.
    broadcast = tuple(_broadcast(e, i) for i, e in enumerate(doc.get("broadcast") or []))
    names.extend(b.name for b in broadcast)

    derived: list[Derived] = []
    for i, e in enumerate(doc.get("derived") or []):
        name = e.get("name")
        if not isinstance(name, str) or not name.isidentifier():
            raise DefinitionError(f"derived #{i + 1}: 'name' invalid")
        formula = _formula(e.get("formula"), f"derived {name}")
        unknown = formula.names - set(names)
        if unknown:
            raise DefinitionError(f"derived {name}: unknown signals {sorted(unknown)}")
        trigger = e.get("trigger") or []
        if not isinstance(trigger, list) or not set(trigger) <= formula.names:
            raise DefinitionError(f"derived {name}: 'trigger' must list signals of its formula")
        derived.append(
            Derived(
                name,
                str(e.get("label", name)),
                str(e.get("unit", "")),
                formula,
                str(e.get("status", "")),
                frozenset(trigger),
            )
        )
        names.append(name)
    by_can_id: dict[int, tuple[Broadcast, ...]] = {}
    for b in broadcast:
        by_can_id[b.can_id] = (*by_can_id.get(b.can_id, ()), b)
    if len(set(names)) != len(names):
        raise DefinitionError("duplicate signal names")

    return Definitions(
        version=str(version),
        sha256=hashlib.sha256(text.encode()).hexdigest(),
        tx_id=tx_id,
        rx_id=rx_id,
        padding=padding,
        min_interval=_positive(poll, "min_interval", 0.05, "poll"),
        timeout=_positive(poll, "timeout", 0.2, "poll"),
        signals=signals,
        derived=tuple(derived),
        broadcast=broadcast,
        engine=_engine_gate(poll),
        _by_key=by_key,
        _by_can_id=by_can_id,
    )


def load(path: Path) -> Definitions:
    """Definitions from a YAML file."""
    return parse(path.read_text(encoding="utf-8"))
