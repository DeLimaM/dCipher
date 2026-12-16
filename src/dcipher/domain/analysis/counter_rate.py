"""The fuel counter broadcast in frame 66A, and its rate."""

from collections import deque
from itertools import pairwise

ML_PER_COUNT = 0.080  # 66A FuelConsumption: 80 mm³ per count in Renault's CAN list
COUNTER_MODULO = 256
COUNTER_MAX_STEP = 64  # larger jump: counter reset, not fuel


class CounterRate:
    """Converts the fuel counter (modulo 256, seen on changes) into smoothed counts/s.

    Each point is the mean over the last WINDOW seconds, dated at the middle of that window. After a fuel cut-off the
    window restarts at the first change, so points stay in time order behind the zeros of the cut-off.
    """

    WINDOW = 2.0
    MIN_SPAN = 0.5  # shorter window after a start or a cut-off: too few counts for a rate
    EMIT_EVERY = 1.0
    GAP = 2.0  # no change for this long: fuel cut off, zero flow
    RESTART = 0.1  # age given to the window at the first change after a cut-off

    def __init__(self) -> None:
        self._previous: tuple[float, float] | None = None
        self._since = 0.0
        self._steps: deque[tuple[float, float]] = deque()
        self._last_emit = float("-inf")

    def feed(self, ts: float, value: float) -> list[tuple[float, float]]:
        """Points of the rate completed by one counter reading."""
        out: list[tuple[float, float]] = []
        if self._previous is None:
            self._previous = (ts, value)
            self._since = ts
            return out
        last_ts, last_value = self._previous
        self._previous = (ts, value)
        if ts - last_ts > self.GAP:
            out += [(last_ts + 1.0, 0.0), (ts - self.RESTART, 0.0)]
            self._steps.clear()
            self._since = ts - self.RESTART
        step = (value - last_value) % COUNTER_MODULO
        if step <= COUNTER_MAX_STEP:
            self._steps.append((ts, step))
        while self._steps and ts - self._steps[0][0] >= self.WINDOW:
            self._steps.popleft()
        span = min(self.WINDOW, ts - self._since)
        if span >= self.MIN_SPAN and ts - self._last_emit >= self.EMIT_EVERY:
            out.append((ts - span / 2, sum(s for _, s in self._steps) / span))
            self._last_emit = ts
        return out

    @staticmethod
    def total(values: list[float]) -> float:
        """Total count over the readings, wraps included, jumps too large left out."""
        steps = ((b - a) % COUNTER_MODULO for a, b in pairwise(values))
        return sum(step for step in steps if step <= COUNTER_MAX_STEP)
