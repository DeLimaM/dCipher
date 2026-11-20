"""Decoding of diagnostic answers into samples and events.

OBD/UDS answers describe themselves (service + PID/identifier):
no need to pair request and answer. The same decoder is used live and
to redecode a raw capture.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .definitions import OBD_CURRENT_DATA, UDS_READ_DID, Definitions
from .formula import FormulaError, byte_variables
from .identification import OBD_TEXT_INFOTYPES, UDS_ID_RANGE, render

NRC_RESPONSE_PENDING = 0x78
SUPPORTED_PID_MASKS = frozenset(range(0x00, 0x100, 0x20))


@dataclass(frozen=True)
class Sample:
    """One decoded value of a signal at time `ts`."""

    ts: float
    signal: str
    value: float


@dataclass(frozen=True)
class Event:
    """Something other than a value: fault codes, identification, negative or unknown answers, formula errors."""

    ts: float
    kind: str
    detail: str


def supported_pids(base: int, mask: bytes) -> list[int]:
    """4-byte mask from the answer to PID `base` → supported PIDs."""
    bits = int.from_bytes(mask[:4], "big")
    return [base + i + 1 for i in range(32) if bits & (1 << (31 - i))]


def format_dtc(a: int, b: int) -> str:
    """OBD fault code (P0123 form) from its two bytes."""
    return f"{'PCBU'[a >> 6]}{(a >> 4) & 0x3}{a & 0xF:X}{b:02X}"


class Decoder:
    """Diagnostic answers and broadcast frames turned into samples and events."""

    def __init__(self, defs: Definitions) -> None:
        self.defs = defs
        self.latest: dict[str, float] = {}
        self._broadcast_seen: set[str] = set()
        self._broadcast_at: dict[str, float] = {}

    def decode_broadcast(self, ts: float, can_id: int, data: bytes) -> tuple[list[Sample], list[Event]]:
        """Broadcast frame → sample on each value change only."""
        samples: list[Sample] = []
        events: list[Event] = []
        for b in self.defs.broadcast_for(can_id):
            if len(data) < b.nbytes:
                if b.name not in self._broadcast_seen:  # once: these frames arrive continuously
                    self._broadcast_seen.add(b.name)
                    events.append(Event(ts, "truncated", f"{b.name}: {data.hex()}"))
                continue
            if ts - self._broadcast_at.get(b.name, -math.inf) < b.min_period:
                continue
            value = b.formula(byte_variables(data[: b.nbytes]))
            if self.latest.get(b.name) != value:
                self.latest[b.name] = value
                self._broadcast_at[b.name] = ts
                samples.append(Sample(ts, b.name, value))
        if samples:
            samples.extend(self._derived(ts, {s.signal for s in samples}))
        return samples, events

    def decode(self, ts: float, payload: bytes) -> tuple[list[Sample], list[Event]]:
        """Samples and events of one diagnostic answer (`payload`, service byte first)."""
        samples: list[Sample] = []
        events: list[Event] = []
        if not payload:
            return samples, events
        sid = payload[0]
        if sid == OBD_CURRENT_DATA + 0x40:
            self._mode01(ts, payload, samples, events)
        elif sid == UDS_READ_DID + 0x40:
            self._uds22(ts, payload, samples, events)
        elif sid == 0x49:
            self._mode09(ts, payload, events)
        elif sid == 0x43:
            self._mode03(ts, payload, events)
        elif sid == 0x59:
            events.append(Event(ts, "uds_dtc", payload.hex()))
        elif sid == 0x7F:
            if len(payload) >= 3 and payload[2] != NRC_RESPONSE_PENDING:
                events.append(Event(ts, "negative_response", f"service=0x{payload[1]:02X} nrc=0x{payload[2]:02X}"))
        else:
            events.append(Event(ts, "unknown_response", payload.hex()))
        if samples:
            samples.extend(self._derived(ts, {s.signal for s in samples}))
        return samples, events

    def _apply(
        self, ts: float, service: int, ident: int, data: bytes, *, samples: list[Sample], events: list[Event]
    ) -> int | None:
        """Decodes a signal; returns the number of bytes consumed, None if unknown."""
        signal = self.defs.signal_for(service, ident)
        if signal is None:
            return None
        if len(data) < signal.nbytes:
            events.append(Event(ts, "truncated", f"{signal.name}: {data.hex()}"))
            return None
        try:
            value = signal.formula(byte_variables(data[: signal.nbytes]))
        except (FormulaError, ZeroDivisionError, OverflowError) as exc:
            events.append(Event(ts, "formula_error", f"{signal.name}: {exc}"))
            return signal.nbytes
        self.latest[signal.name] = value
        samples.append(Sample(ts, signal.name, value))
        return signal.nbytes

    def _mode01(self, ts: float, p: bytes, samples: list[Sample], events: list[Event]) -> None:
        pos = 1
        while pos < len(p):
            pid = p[pos]
            data = p[pos + 1 :]
            if pid in SUPPORTED_PID_MASKS:
                if len(data) < 4:
                    events.append(Event(ts, "truncated", f"01 {pid:02X}: {data.hex()}"))
                    return
                pids = supported_pids(pid, data)
                events.append(Event(ts, "supported_pids", f"{pid:02X}:" + ",".join(f"{x:02X}" for x in pids)))
                used: int | None = 4
            else:
                used = self._apply(ts, OBD_CURRENT_DATA, pid, data, samples=samples, events=events)
            if used is None:
                if self.defs.signal_for(OBD_CURRENT_DATA, pid) is None:
                    events.append(Event(ts, "unknown_pid", f"{pid:02X}: {data.hex()}"))
                return
            pos += 1 + used

    def _uds22(self, ts: float, p: bytes, samples: list[Sample], events: list[Event]) -> None:
        pos = 1
        while pos + 2 <= len(p):
            did = int.from_bytes(p[pos : pos + 2], "big")
            data = p[pos + 2 :]
            used = self._apply(ts, UDS_READ_DID, did, data, samples=samples, events=events)
            if used is None:
                if self.defs.signal_for(UDS_READ_DID, did) is None:
                    if did in UDS_ID_RANGE:  # identification: a single identifier per answer
                        events.append(Event(ts, "uds_id", f"{did:04X}={render(data)}"))
                    else:
                        events.append(Event(ts, "unknown_did", f"{did:04X}: {data.hex()}"))
                return
            pos += 2 + used

    @staticmethod
    def _mode09(ts: float, p: bytes, events: list[Event]) -> None:
        if len(p) < 2:
            events.append(Event(ts, "truncated", f"09: {p.hex()}"))
            return
        info = p[1]
        if info in OBD_TEXT_INFOTYPES and len(p) >= 3:
            events.append(Event(ts, OBD_TEXT_INFOTYPES[info], render(p[3:])))
        else:
            events.append(Event(ts, f"mode09_{info:02X}", p[2:].hex()))

    @staticmethod
    def _mode03(ts: float, p: bytes, events: list[Event]) -> None:
        count = p[1] if len(p) >= 2 else 0
        codes = [format_dtc(p[i], p[i + 1]) for i in range(2, min(len(p) - 1, 2 + 2 * count), 2)]
        events.append(Event(ts, "dtc", ",".join(codes) if codes else "aucun"))

    def _derived(self, ts: float, updated: set[str]) -> list[Sample]:
        out: list[Sample] = []
        for d in self.defs.derived:
            if d.formula.names & updated and d.formula.names <= self.latest.keys():
                try:
                    value = d.formula(self.latest)
                except (ZeroDivisionError, OverflowError):
                    continue
                self.latest[d.name] = value
                out.append(Sample(ts, d.name, value))
        return out
