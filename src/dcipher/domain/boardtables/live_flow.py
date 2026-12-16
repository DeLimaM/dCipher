"""The board's computation of a flow, in Python."""

import math
from collections import deque
from collections.abc import Sequence

from .flow import FLOW_RING, Flow


class LiveFlow:
    """A `Flow` fed with samples in time order: what the board computes (livecore.c)."""

    def __init__(self, flow: Flow) -> None:
        self.flow = flow
        self._previous: tuple[float, float] | None = None
        self._since = 0.0
        self._last_emit: float | None = None
        self._in_gap = False
        self._steps: deque[tuple[float, float]] = deque(maxlen=FLOW_RING)
        self._speeds: deque[tuple[float, float]] = deque(maxlen=FLOW_RING)

    def feed(self, ts: float, samples: Sequence[tuple[str, float]]) -> list[tuple[str, float]]:
        """The flow's samples after those of one frame at `ts`; NaN: the quantity per distance has no value."""
        out: list[tuple[str, float]] = []
        flow = self.flow
        for name, value in samples:
            if name == flow.speed:
                self._speeds.append((ts, value))
                while ts - self._speeds[0][0] > flow.window:
                    self._speeds.popleft()
            elif name == flow.counter:
                out += self._count(ts, value)
        if self._previous is not None and not self._in_gap and ts - self._previous[0] > flow.gap:
            self._in_gap = True
            out += [(flow.rate, 0.0), (flow.per, self._per(0.0, ts, flow.window))]
        return out

    def _count(self, ts: float, value: float) -> list[tuple[str, float]]:
        flow = self.flow
        if self._previous is None:
            self._previous = (ts, value)
            self._since = ts
            return []
        last_ts, last_value = self._previous
        self._previous = (ts, value)
        self._in_gap = False
        if ts - last_ts > flow.gap:
            self._steps.clear()
            self._since = ts - flow.restart
        step = (value - last_value) % flow.modulo
        if step <= flow.max_step:
            self._steps.append((ts, step))
        while self._steps and ts - self._steps[0][0] >= flow.window:
            self._steps.popleft()
        span = min(flow.window, ts - self._since)
        if span < flow.min_span or (self._last_emit is not None and ts - self._last_emit < flow.emit_every):
            return []
        self._last_emit = ts
        rate = sum(step for _, step in self._steps) / span
        return [(flow.rate, rate), (flow.per, self._per(rate, ts, span))]

    def _per(self, rate: float, ts: float, span: float) -> float:
        speeds = [value for at, value in self._speeds if at >= ts - span]
        mean = sum(speeds) / len(speeds) if speeds else math.nan
        return rate * self.flow.factor * self.flow.scale / mean if mean >= self.flow.min_speed else math.nan
