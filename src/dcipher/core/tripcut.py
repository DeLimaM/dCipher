"""Where trips start and end: the project's only rule, applied on the NAS, in absolute time.

The board knows nothing about it: it transmits captures. A trip starts at the first engine speed seen and ends when
the engine has stayed off long enough, whether the stop is visible in the frames or the data is missing.
A power cut is therefore not the end of a trip: the next capture continues it if it arrives in time.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import NamedTuple

RPM_CAN_ID = 0x186  # broadcast frame, kept at 10 Hz by the board
RPM_RUNNING = 300.0
CUT_AFTER_S = 120.0  # zero engine speed for 2 min: trip finished (start/stop cuts for less)
TAIL_S = 5.0  # kept after the last engine speed seen: the engine stop stays visible
BACKWARDS_S = 1.0  # time going back more than this: badly dated captures, not stitched together


class Cut(NamedTuple):
    """Start or end of a trip at time `ts`."""

    started: bool  # otherwise: end
    ts: float


@dataclass
class TripCutter:
    """Cuts a stream of frames in absolute time into trips."""

    in_trip: bool = False
    last_engine: float = 0.0
    last_ts: float = 0.0

    def stop(self) -> Cut | None:
        """No more data to wait for, or captures impossible to stitch: the open trip stops there."""
        if not self.in_trip:
            return None
        self.in_trip = False
        return Cut(False, self.last_engine)

    def feed(self, ts: float, can_id: int, data: bytes) -> list[Cut]:
        """Trip starts and ends caused by one frame."""
        cuts = []
        if self.in_trip and (ts - self.last_engine >= CUT_AFTER_S or ts < self.last_ts - BACKWARDS_S):
            ended = self.stop()
            assert ended is not None
            cuts.append(ended)
        self.last_ts = ts
        if can_id == RPM_CAN_ID and len(data) >= 2 and int.from_bytes(data[:2], "big") / 8 >= RPM_RUNNING:
            if not self.in_trip:
                self.in_trip = True
                cuts.append(Cut(True, ts))
            self.last_engine = ts
        return cuts
