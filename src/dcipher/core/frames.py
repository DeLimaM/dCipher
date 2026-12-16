"""Bus frames → raw layer and decoded layer. No bus access: also used for received trips and recomputation."""

from __future__ import annotations

from collections.abc import Iterable

from ..domain.signals.decoder import Decoder
from ..domain.signals.definitions import RESPONSE_IDS, Definitions
from ..domain.signals.event import Event
from ..domain.signals.passive_iso_tp import PassiveIsoTp
from .storage import RawFrame, RawLog, SessionDb


class FrameRecorder:
    """Frames of a recording: raw log, broadcast decoding, counters."""

    def __init__(self, defs: Definitions, raw: RawLog | None, db: SessionDb, iface: str) -> None:
        self.raw = raw
        self.db = db
        self.iface = iface
        self.decoder = Decoder(defs)
        self.isotp = PassiveIsoTp(RESPONSE_IDS)
        self.frames = 0
        self.error_frames = 0

    def handle(self, frame: RawFrame) -> None:
        """Logs one received frame and stores what it decodes into."""
        self.frames += 1
        if self.raw is not None:
            self.raw.write(frame)
        if frame.ext or frame.rtr:
            return
        payload = self.isotp.feed(frame.can_id, frame.data)
        if payload is not None:
            self.db.add(*self.decoder.decode(frame.ts, payload))
        self.db.add(*self.decoder.decode_broadcast(frame.ts, frame.can_id, frame.data))

    def add_events(self, events: Iterable[Event]) -> None:
        """Stores events that do not come from a frame."""
        self.db.add((), events)


def print_frame_counts(recorder: FrameRecorder, db: SessionDb) -> None:
    """Prints the counters at the end of a recording."""
    print(f"frames: {recorder.frames}  samples: {db.samples}  events: {db.events}")
    if recorder.error_frames:
        print(f"error frames: {recorder.error_frames}")
