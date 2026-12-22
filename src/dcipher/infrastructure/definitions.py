"""Reading of definitions.yaml, checked entry by entry."""

import hashlib
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import yaml

from ..domain.signals.definitions import (
    OBD_CURRENT_DATA,
    RESPONSE_IDS,
    UDS_READ_DID,
    Broadcast,
    Definitions,
    Derived,
    EngineGate,
    Signal,
)
from ..domain.signals.formula import BYTE_NAMES, Formula, FormulaError
from ..domain.signals.whitelist import ForbiddenRequest, check_request, check_tx_id


class DefinitionError(ValueError):
    """Invalid definitions file."""


class EntryFields:
    """The checked fields of one mapping of the file; `where` names it in the errors."""

    def __init__(self, entry: dict[str, Any], where: str) -> None:
        self._entry = entry
        self._where = where

    def integer(self, key: str, low: int, high: int) -> int:
        """Integer between `low` and `high`, required."""
        value = self._entry.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
            raise DefinitionError(f"{self._where}: '{key}' must be an integer between {low:#x} and {high:#x}")
        return value

    def positive(self, key: str, default: float) -> float:
        """Number above zero."""
        value = self._entry.get(key, default)
        if not isinstance(value, int | float) or isinstance(value, bool) or value <= 0:
            raise DefinitionError(f"{self._where}: '{key}' must be a number > 0")
        return float(value)

    def not_negative(self, key: str) -> float:
        """Number, zero if absent."""
        value = self._entry.get(key, 0.0)
        if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
            raise DefinitionError(f"{self._where}: '{key}' must be a number >= 0")
        return float(value)

    def flag(self, key: str) -> bool:
        """Boolean, true if absent."""
        value = self._entry.get(key, True)
        if not isinstance(value, bool):
            raise DefinitionError(f"{self._where}: '{key}' must be true or false")
        return value

    def text(self, key: str, default: str = "") -> str:
        """Text as written."""
        return str(self._entry.get(key, default))

    def formula(self) -> Formula:
        """The `formula` field, required."""
        text = self._entry.get("formula")
        if not isinstance(text, str):
            raise DefinitionError(f"{self._where}: missing formula")
        try:
            return Formula(text)
        except FormulaError as exc:
            raise DefinitionError(f"{self._where}: {exc}") from exc

    def byte_formula(self, nbytes: int) -> Formula:
        """The `formula` field, over the first `nbytes` data bytes."""
        formula = self.formula()
        allowed = set(BYTE_NAMES[:nbytes])
        if not formula.names <= allowed:
            unknown = sorted(formula.names - allowed)
            raise DefinitionError(f"{self._where}: variables {unknown} outside the {nbytes} bytes")
        return formula


# Safe loader, with libyaml when PyYAML was built with it: much faster than the pure-Python parser.
YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


class DefinitionsParser:
    """Turns the text of the definitions file into checked `Definitions`."""

    def parse(self, text: str) -> Definitions:
        """Definitions from YAML text; DefinitionError if anything is invalid."""
        document = self._document(text)
        version = document.get("version")
        if not isinstance(version, str | int):
            raise DefinitionError("'version' missing")
        tx_id, rx_id, padding = self._calculator(document.get("ecu") or {})
        signals = tuple(self._signal(entry, i) for i, entry in enumerate(document.get("signals") or []))
        by_request = self._by_request(signals)
        # Before derived signals: a derived signal can read a broadcast frame.
        broadcast = tuple(self._broadcast(entry, i) for i, entry in enumerate(document.get("broadcast") or []))
        names = [*(signal.name for signal in signals), *(entry.name for entry in broadcast)]
        derived = self._derived(document.get("derived") or [], names)
        names += [entry.name for entry in derived]
        if len(set(names)) != len(names):
            raise DefinitionError("duplicate signal names")
        poll = document.get("poll") or {}
        timing = EntryFields(poll, "poll")
        return Definitions(
            version=str(version),
            sha256=hashlib.sha256(text.encode()).hexdigest(),
            tx_id=tx_id,
            rx_id=rx_id,
            padding=padding,
            min_interval=timing.positive("min_interval", 0.05),
            timeout=timing.positive("timeout", 0.2),
            signals=signals,
            derived=derived,
            broadcast=broadcast,
            engine=self._engine_gate(poll.get("engine")),
            _by_key=by_request,
            _by_can_id=self._by_can_id(broadcast),
        )

    @staticmethod
    def _document(text: str) -> dict[str, Any]:
        try:
            document = yaml.load(text, Loader=YAML_LOADER)
        except yaml.YAMLError as exc:
            raise DefinitionError(f"invalid YAML: {exc}") from exc
        if not isinstance(document, dict):
            raise DefinitionError("the file must be a YAML mapping")
        return document

    @staticmethod
    def _calculator(entry: dict[str, Any]) -> tuple[int, int, int | None]:
        """Request identifier, answer identifier and padding of the engine computer."""
        fields = EntryFields(entry, "ecu")
        tx_id = fields.integer("tx_id", 0, 0x7FF)
        try:
            check_tx_id(tx_id)
        except ForbiddenRequest as exc:
            raise DefinitionError(f"ecu: {exc}") from exc
        rx_id = fields.integer("rx_id", RESPONSE_IDS.start, RESPONSE_IDS.stop - 1)
        padding = None if entry.get("padding") is None else fields.integer("padding", 0, 0xFF)
        return tx_id, rx_id, padding

    @staticmethod
    def _engine_gate(entry: Any) -> EngineGate | None:
        if entry is None:
            return None
        if not isinstance(entry, dict):
            raise DefinitionError("poll.engine: must be a mapping")
        fields = EntryFields(entry, "poll.engine")
        first_byte = fields.integer("first_byte", 0, 7)
        nbytes = fields.integer("bytes", 1, min(4, 8 - first_byte))  # the board reads 32 bits at most
        can_id = fields.integer("can_id", 0, 0x7FF)
        return EngineGate(can_id, first_byte, nbytes, fields.integer("min_raw", 0, (1 << 8 * nbytes) - 1))

    @staticmethod
    def _name(entry: dict[str, Any], error: str) -> str:
        name = entry.get("name")
        if not isinstance(name, str) or not name.isidentifier():
            raise DefinitionError(error)
        return name

    def _signal(self, entry: dict[str, Any], index: int) -> Signal:
        name = self._name(entry, f"signal #{index + 1}: 'name' must be an identifier (letters, digits, _)")
        where = f"signal {name}"
        fields = EntryFields(entry, where)
        if ("obd_pid" in entry) == ("uds_did" in entry):
            raise DefinitionError(f"{where}: give obd_pid OR uds_did")
        if "obd_pid" in entry:
            service, ident = OBD_CURRENT_DATA, fields.integer("obd_pid", 0x01, 0xFF)
            if ident % 0x20 == 0:
                raise DefinitionError(f"{where}: PID 0x{ident:02X} is a supported-PIDs mask")
        else:
            service, ident = UDS_READ_DID, fields.integer("uds_did", 0x0000, 0xFFFF)
        nbytes = fields.integer("bytes", 1, 8)
        signal = Signal(
            name=name,
            label=fields.text("label", name),
            unit=fields.text("unit"),
            service=service,
            ident=ident,
            nbytes=nbytes,
            formula=fields.byte_formula(nbytes),
            period=fields.positive("period", 1.0),
            status=fields.text("status"),
            poll=fields.flag("poll"),
        )
        try:
            check_request(signal.request)
        except ForbiddenRequest as exc:  # pragma: no cover - services fixed above
            raise DefinitionError(f"{where}: {exc}") from exc
        return signal

    def _broadcast(self, entry: dict[str, Any], index: int) -> Broadcast:
        name = self._name(entry, f"broadcast frame #{index + 1}: 'name' invalid")
        where = f"broadcast frame {name}"
        fields = EntryFields(entry, where)
        can_id = fields.integer("can_id", 0, 0x7FF)
        if can_id in RESPONSE_IDS:
            raise DefinitionError(f"{where}: 0x{can_id:03X} is reserved for diagnostic responses")
        nbytes = fields.integer("bytes", 1, 8)
        return Broadcast(
            name=name,
            label=fields.text("label", name),
            unit=fields.text("unit"),
            can_id=can_id,
            nbytes=nbytes,
            formula=fields.byte_formula(nbytes),
            status=fields.text("status"),
            min_period=fields.not_negative("min_period"),
        )

    def _derived(self, entries: Sequence[dict[str, Any]], names: Sequence[str]) -> tuple[Derived, ...]:
        """The derived signals; each one can read those of `names` and the derived ones before it."""
        known = set(names)
        found: list[Derived] = []
        for index, entry in enumerate(entries):
            name = self._name(entry, f"derived #{index + 1}: 'name' invalid")
            fields = EntryFields(entry, f"derived {name}")
            formula = fields.formula()
            if unknown := formula.names - known:
                raise DefinitionError(f"derived {name}: unknown signals {sorted(unknown)}")
            trigger = entry.get("trigger") or []
            if not isinstance(trigger, list) or not set(trigger) <= formula.names:
                raise DefinitionError(f"derived {name}: 'trigger' must list signals of its formula")
            label, unit, status = fields.text("label", name), fields.text("unit"), fields.text("status")
            found.append(Derived(name, label, unit, formula, status, frozenset(trigger)))
            known.add(name)
        return tuple(found)

    @staticmethod
    def _by_request(signals: Sequence[Signal]) -> dict[tuple[int, int], Signal]:
        found: dict[tuple[int, int], Signal] = {}
        for signal in signals:
            first = found.setdefault((signal.service, signal.ident), signal)
            if first is not signal:
                raise DefinitionError(f"signal {signal.name}: source already used by {first.name}")
        return found

    @staticmethod
    def _by_can_id(broadcast: Sequence[Broadcast]) -> dict[int, tuple[Broadcast, ...]]:
        found: dict[int, tuple[Broadcast, ...]] = {}
        for entry in broadcast:
            found[entry.can_id] = (*found.get(entry.can_id, ()), entry)
        return found


class DefinitionsFile:
    """Reads definitions.yaml."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def read(self) -> Definitions:
        """The definitions; DefinitionError if the file is invalid."""
        return DefinitionsParser().parse(self._path.read_text(encoding="utf-8"))
