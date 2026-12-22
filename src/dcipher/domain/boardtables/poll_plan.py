"""The board's poll list, drawn from definitions.yaml and served by the NAS (`GET /api/poll`).

The board keeps it until the next one: changing the requests no longer requires flashing. Each request goes through
the whitelist again here (`PollRequest`); the board applies its own, fixed in the firmware, whatever the NAS says.
The limits match the firmware's (`tripcore.h`): a list the board would refuse is never served.
"""

import hashlib
import json
import re
from dataclasses import dataclass
from functools import cached_property
from typing import Self

from ..signals.definitions import OBD_CURRENT_DATA, UDS_READ_DID, Definitions, EngineGate, Signal
from ..signals.whitelist import ForbiddenRequest, check_request, check_tx_id


class PollPlanError(ValueError):
    """Poll list the board must not receive."""


PERIOD_MAX_MS = 0xFFFF  # 16-bit period in the board's table
SINGLE_FRAME_MAX = 7  # bytes of an answer in one CAN frame: the board reads no longer one (`tc_poll_response`)
POLL_SERVICES = (OBD_CURRENT_DATA, UDS_READ_DID)  # the board only sends these two request forms


@dataclass(frozen=True)
class PollRequest:
    """One request the board repeats to the engine computer."""

    name: str
    service: int
    ident: int
    period_ms: int

    @classmethod
    def of(cls, signal: Signal, min_interval_ms: int) -> Self:
        """The request that reads `signal`; PollPlanError if the board would refuse it or the whitelist forbids it."""
        if signal.service not in POLL_SERVICES:
            raise PollPlanError(f"{signal.name}: service 0x{signal.service:02X} not polled by the card")
        try:
            check_request(signal.request)
        except ForbiddenRequest as exc:
            raise PollPlanError(f"{signal.name}: {exc}") from exc
        answer = len(signal.request) + signal.nbytes  # service and identifier echoed, then the value
        if answer > SINGLE_FRAME_MAX:
            raise PollPlanError(f"{signal.name}: answer of {answer} bytes (> {SINGLE_FRAME_MAX}, one CAN frame)")
        period_ms = round(signal.period * 1000)
        if not min_interval_ms <= period_ms <= PERIOD_MAX_MS:
            raise PollPlanError(f"{signal.name}: period {period_ms} ms outside {min_interval_ms}..{PERIOD_MAX_MS}")
        return cls(signal.name, signal.service, signal.ident, period_ms)

    def to_json(self) -> dict[str, object]:
        """The request in the JSON form of the list."""
        return {"name": self.name, "service": self.service, "ident": self.ident, "period_ms": self.period_ms}

    def to_text(self) -> str:
        """The request in the text form of the list."""
        width = 4 if self.service == UDS_READ_DID else 2
        return f"req {self.service:02X} {self.ident:0{width}X} {self.period_ms}"


POLL_MAX = 48  # TC_POLL_MAX
MIN_INTERVAL_MS = 50  # TC_POLL_MIN_INTERVAL_MS: the board never polls faster
TIMEOUT_MAX_MS = 0xFFFF
RX_IDS = (0x7E8, 0x7EF)  # answers the board accepts
PLAN_MAX_TEXT = 4096  # TC_POLL_PLAN_MAX_TEXT: room reserved by the board to keep the list
VERSION_TEXT = re.compile(r"[A-Za-z0-9._:-]{1,23}")  # a single word, shorter than TC_POLL_VERSION_SIZE
TEXT_FORMAT = "dcipher-poll 1"


@dataclass(frozen=True)
class PollPlan:
    """The requests the board repeats to the engine computer, with their timing."""

    version: str
    defs_sha256: str
    tx_id: int
    rx_id: int
    padding: int | None
    min_interval_ms: int
    timeout_ms: int
    engine: EngineGate
    requests: tuple[PollRequest, ...]

    @classmethod
    def of(cls, defs: Definitions) -> Self:
        """The list drawn from the definitions; PollPlanError if the board would refuse it."""
        cls._check_identifiers(defs)
        if len(defs.polled) > POLL_MAX:
            raise PollPlanError(f"{len(defs.polled)} requests (> {POLL_MAX})")
        min_interval_ms = round(defs.min_interval * 1000)
        if min_interval_ms < MIN_INTERVAL_MS:
            raise PollPlanError(f"min_interval {min_interval_ms} ms (< {MIN_INTERVAL_MS})")
        timeout_ms = round(defs.timeout * 1000)
        if not 1 <= timeout_ms <= TIMEOUT_MAX_MS:
            raise PollPlanError(f"timeout {timeout_ms} ms outside 1..{TIMEOUT_MAX_MS}")
        requests = tuple(PollRequest.of(signal, min_interval_ms) for signal in defs.polled)
        if defs.engine is None:
            raise PollPlanError("poll.engine missing: the card polls only with the engine running")
        if not VERSION_TEXT.fullmatch(defs.version):
            raise PollPlanError(f"version {defs.version!r}: one word of 1 to 23 characters [A-Za-z0-9._:-]")
        plan = cls(
            version=defs.version,
            defs_sha256=defs.sha256,
            tx_id=defs.tx_id,
            rx_id=defs.rx_id,
            padding=defs.padding,
            min_interval_ms=min_interval_ms,
            timeout_ms=timeout_ms,
            engine=defs.engine,
            requests=requests,
        )
        if len(plan.to_text().encode()) > PLAN_MAX_TEXT:
            raise PollPlanError(f"text form over {PLAN_MAX_TEXT} bytes")
        return plan

    @staticmethod
    def _check_identifiers(defs: Definitions) -> None:
        try:
            check_tx_id(defs.tx_id)
        except ForbiddenRequest as exc:
            raise PollPlanError(str(exc)) from exc
        if not RX_IDS[0] <= defs.rx_id <= RX_IDS[1]:
            raise PollPlanError(f"rx_id 0x{defs.rx_id:03X} outside 0x{RX_IDS[0]:03X}..0x{RX_IDS[1]:03X}")

    @cached_property
    def etag(self) -> str:
        """Hash of the list, so that it is only sent again when it changes."""
        # Without defs_sha256: a comment changed in the file does not make the board reload.
        content = {key: value for key, value in self._content().items() if key != "defs_sha256"}
        canonical = json.dumps(content, sort_keys=True, separators=(",", ":")).encode()
        return hashlib.sha256(canonical).hexdigest()[:16]

    def _content(self) -> dict[str, object]:
        return {
            "version": self.version,
            "defs_sha256": self.defs_sha256,
            "ecu": {"tx_id": self.tx_id, "rx_id": self.rx_id, "padding": self.padding},
            "min_interval_ms": self.min_interval_ms,
            "timeout_ms": self.timeout_ms,
            "engine": {
                "can_id": self.engine.can_id,
                "first_byte": self.engine.first_byte,
                "bytes": self.engine.nbytes,
                "min_raw": self.engine.min_raw,
            },
            "requests": [request.to_json() for request in self.requests],
        }

    def to_json(self) -> dict[str, object]:
        """The list, ready to serve as JSON."""
        return {**self._content(), "etag": self.etag}

    def to_text(self) -> str:
        """The same list in the text format read by the board (`tc_poll_plan_parse`, `tripcore.h`): one directive per
        line, numbers in hexadecimal without prefix for identifiers, in decimal for durations and thresholds."""
        engine = self.engine
        padding = "-" if self.padding is None else f"{self.padding:02X}"
        lines = [
            TEXT_FORMAT,
            f"etag {self.etag}",
            f"version {self.version}",
            f"ecu {self.tx_id:03X} {self.rx_id:03X} {padding}",
            f"timing {self.min_interval_ms} {self.timeout_ms}",
            f"engine {engine.can_id:03X} {engine.first_byte} {engine.nbytes} {engine.min_raw}",
            *(request.to_text() for request in self.requests),
            f"end {len(self.requests)}",
        ]
        return "\n".join(lines) + "\n"
