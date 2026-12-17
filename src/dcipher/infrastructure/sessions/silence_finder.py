"""The polling that went silent during a trip."""

from ...domain.trip.silence import DROPPED, PAUSED, UNSENT, Silence
from ...domain.trip.trip_event import POLL_PAUSED, POLL_RESUMED, POLL_SENT_AGAIN, POLL_UNSENT, SIGNAL_DROPPED
from .trip_database import TripDatabase

POLLING_EVENTS = (SIGNAL_DROPPED, POLL_PAUSED, POLL_RESUMED, POLL_UNSENT, POLL_SENT_AGAIN)
UNSENT_MIN_S = 5.0  # a shorter run of requests the board could not send costs a few samples: not reported
REQUEST_LENGTH = 6  # service then identifier on two bytes, in hex: what follows in a detail is not the request


class SilenceFinder:
    """Goes through the polling events of one trip, from its start `t0`.

    A request removed without ever answering is a PID the engine computer does not support: left out.
    """

    def __init__(self, db: TripDatabase, t0: float) -> None:
        self._db = db
        self._t0 = t0
        self._names = {signal.name for signal in db.signals()}
        self._found: list[Silence] = []
        self._paused: dict[str, Silence] = {}  # by request
        self._unsent: Silence | None = None

    def silences(self) -> list[Silence]:
        """The silences, in the order they began."""
        for ts, kind, detail in self._db.events_of(POLLING_EVENTS):
            self._take(ts, kind, detail or "")
        return [silence for silence in self._found if self._is_reported(silence)]

    def _take(self, ts: float, kind: str, detail: str) -> None:
        at = round(ts - self._t0, 1)
        if kind == SIGNAL_DROPPED:
            signal = self._polled_signal(detail)
            if signal is not None and self._db.has_sample_before(signal, ts):
                self._found.append(Silence(DROPPED, detail, signal, at))
        elif kind == POLL_UNSENT:
            self._unsent = Silence(UNSENT, None, None, at)
            self._found.append(self._unsent)
        elif kind == POLL_SENT_AGAIN:
            if self._unsent is not None:
                self._unsent.end = at
                self._unsent = None
        else:
            self._pause_or_resume(at, kind, detail[:REQUEST_LENGTH])

    def _pause_or_resume(self, at: float, kind: str, request: str) -> None:
        if kind == POLL_PAUSED:
            self._paused[request] = Silence(PAUSED, request, self._polled_signal(request), at)
            self._found.append(self._paused[request])
        elif request in self._paused:
            self._paused.pop(request).end = at

    def _polled_signal(self, detail: str) -> str | None:
        """The polled signal an event is about. The board writes the request, the laptop's poller the signal's name."""
        if detail in self._names:
            return detail
        if len(detail) < REQUEST_LENGTH:
            return None
        service, ident = detail[:2].upper(), detail[2:REQUEST_LENGTH].upper()
        return self._db.signal_of_source(f"{service}:{ident[2:] if service == '01' else ident}")  # as SessionDb writes

    @staticmethod
    def _is_reported(silence: Silence) -> bool:
        return silence.kind != UNSENT or silence.end is None or silence.end - silence.start >= UNSENT_MIN_S
