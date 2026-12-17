"""One line of the board's poll list."""

from dataclasses import dataclass
from typing import Self

from ..signals.forbidden_request import ForbiddenRequest
from ..signals.signal import OBD_CURRENT_DATA, UDS_READ_DID, Signal
from ..signals.whitelist import check_request
from .poll_plan_error import PollPlanError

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
