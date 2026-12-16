"""Periodic polling of the ECU.

The poller decodes nothing: answers are decoded by the recorder, which
listens to the bus. It counts missed answers per signal (rule: raise the
frequency in steps while watching these misses).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from ..domain.signals.decoder import Decoder
from ..domain.signals.definitions import Definitions
from ..domain.signals.event import Event
from ..domain.signals.identification import UDS_ID_RANGE, Identification
from ..domain.signals.signal import OBD_CURRENT_DATA, UDS_READ_DID, Signal

NRC_SERVICE_NOT_SUPPORTED = 0x11
UDS_MAX_SILENT = 3
NRC_REQUEST_OUT_OF_RANGE = 0x31
MAX_OUT_OF_RANGE = 3  # identifier unknown to this ECU: no point insisting


class Requester(Protocol):  # pragma: no cover - interface
    """Sends one diagnostic request and returns the answer."""

    def request(self, payload: bytes, timeout: float) -> bytes | None:
        """The answer to `payload`, or None after `timeout` seconds."""


@dataclass
class SignalStats:
    """Requests and answers of one signal."""

    requests: int = 0
    answers: int = 0
    refused: int = 0

    @property
    def misses(self) -> int:
        """Requests left without an answer."""
        return self.requests - self.answers - self.refused


@dataclass
class PollStats:
    """Statistics of a polling run."""

    per_signal: dict[str, SignalStats] = field(default_factory=dict)
    started: float = 0.0
    ended: float = 0.0

    def rate(self, name: str) -> float:
        """Answers per second obtained for a signal."""
        duration = self.ended - self.started
        s = self.per_signal.get(name)
        return s.answers / duration if s and duration > 0 else 0.0


class Poller:
    """Polls the calculator's signals in turn, each at its own interval."""

    def __init__(
        self,
        defs: Definitions,
        client: Requester,
        *,
        on_event: Callable[[Event], None] = lambda _: None,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.defs = defs
        self.client = client
        self.on_event = on_event
        self.clock = clock
        self.wall = wall
        self.stats = PollStats()
        self.sleep = sleep
        self.supported: set[int] | None = None
        self.identity: Identification | None = None
        self._last_request = float("-inf")

    def _event(self, kind: str, detail: str) -> None:
        self.on_event(Event(self.wall(), kind, detail))

    def _paced(self, payload: bytes) -> bytes | None:
        """Identification request, spaced by at least `min_interval`."""
        wait = self._last_request + self.defs.min_interval - self.clock()
        if wait > 0:
            self.sleep(wait)
        self._last_request = self.clock()
        return self.client.request(payload, self.defs.timeout)

    def _mode09(self, infotype: int) -> str | None:
        resp = self._paced(bytes([0x09, infotype]))
        if resp is None or len(resp) < 3 or resp[0] != 0x49 or resp[1] != infotype:
            self._event("no_answer", f"09 {infotype:02X}")
            return None
        return Identification.render(resp[3:])

    def _supported_pids(self) -> set[int] | None:
        """Masks 0x00, 0x20, … as long as they are chained."""
        supported: set[int] = set()
        base = 0x00
        while base <= 0xE0:
            resp = self._paced(bytes([OBD_CURRENT_DATA, base]))
            if resp is None or len(resp) < 6 or resp[0] != 0x41 or resp[1] != base:
                if base == 0x00:
                    self._event("no_answer", "01 00 (supported PIDs): all signals will be polled")
                    return None
                break
            pids = Decoder.supported_pids(base, resp[2:6])
            supported.update(pids)
            if base + 0x20 not in pids:
                break
            base += 0x20
        return supported

    def _uds_scan(self, ident: Identification) -> None:
        """Reading of ISO 14229 identifiers F180–F19F (service 0x22 only)."""
        silent_in_a_row = 0
        for did in UDS_ID_RANGE:
            resp = self._paced(bytes([UDS_READ_DID, did >> 8, did & 0xFF]))
            if resp is None:
                ident.uds_silent.append(did)
                silent_in_a_row += 1
                if silent_in_a_row >= UDS_MAX_SILENT:
                    ident.uds_stopped = f"{UDS_MAX_SILENT} identifiers silent in a row"
                    break
                continue
            silent_in_a_row = 0
            if resp[0] == 0x7F and len(resp) >= 3:
                ident.uds_refused[did] = resp[2]
                if resp[2] == NRC_SERVICE_NOT_SUPPORTED:
                    ident.uds_stopped = "service 0x22 not supported by the ECU"
                    break
            elif resp[:3] == bytes([UDS_READ_DID + 0x40, did >> 8, did & 0xFF]):
                ident.uds[did] = Identification.render(resp[3:])

    def identify(self, *, uds: bool = True) -> Identification:
        """VIN, calibration, ECU name, supported PIDs, UDS identifiers."""
        ident = Identification()
        ident.vin = self._mode09(0x02)
        ident.calid = self._mode09(0x04)
        ident.ecu_name = self._mode09(0x0A)
        ident.supported_pids = self.supported = self._supported_pids()
        if uds:
            self._uds_scan(ident)
            self._event("uds_scan", ident.summary())
        self.identity = ident
        return ident

    def active_signals(self) -> list[Signal]:
        """Signals to poll: those the calculator does not support are left out, with an event."""
        active = []
        for s in self.defs.polled:
            if s.service == OBD_CURRENT_DATA and self.supported is not None and s.ident not in self.supported:
                self._event("unsupported_signal", f"{s.name} (PID {s.ident:02X})")
                continue
            active.append(s)
        return active

    def run(self, stop: threading.Event, duration: float | None = None) -> PollStats:
        """Polls until `stop` is set or `duration` has elapsed."""
        signals = self.active_signals()
        start = self.clock()
        self.stats.started = start
        for s in signals:
            self.stats.per_signal[s.name] = SignalStats()
        due = {s.name: start for s in signals}
        # the minimum interval also applies between identification and the loop
        last_request = max(self._last_request, start - self.defs.min_interval)
        while signals and not stop.is_set():
            now = self.clock()
            if duration is not None and now - start >= duration:
                break
            signal = min(signals, key=lambda s: due[s.name])
            wait = max(due[signal.name] - now, last_request + self.defs.min_interval - now)
            if wait > 0:
                stop.wait(wait)
                continue
            last_request = now
            stats = self.stats.per_signal[signal.name]
            stats.requests += 1
            response = self.client.request(signal.request, self.defs.timeout)
            if response is None:
                self._event("miss", signal.name)
            elif response[0] == 0x7F:
                nrc = response[2] if len(response) >= 3 else 0
                stats.refused += 1
                self._event("refused", f"{signal.name} nrc=0x{nrc:02X}")
                if nrc == NRC_REQUEST_OUT_OF_RANGE and stats.refused >= MAX_OUT_OF_RANGE:
                    signals.remove(signal)
                    self._event("signal_dropped", signal.name)
                    continue
            else:
                stats.answers += 1
            # no burst to catch up after a delay
            due[signal.name] = max(due[signal.name] + signal.period, self.clock())
        self.stats.ended = self.clock()
        return self.stats
