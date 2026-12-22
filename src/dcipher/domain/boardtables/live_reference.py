"""The board's decoding, in Python: the C core is tested against it."""

import math
from collections import deque
from collections.abc import Sequence

from ..signals.decoder import Decoder
from ..signals.definitions import RESPONSE_IDS, Definitions
from ..signals.isotp import PassiveIsoTp
from .entries import FLOW_RING, Flow, Output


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


class LiveReference:
    """The board's decoding done by the NAS's own code: frames as `FrameRecorder.handle` feeds them."""

    def __init__(self, defs: Definitions, outputs: Sequence[Output], flow: Flow | None = None) -> None:
        self.decoder = Decoder(defs)
        self.isotp = PassiveIsoTp(RESPONSE_IDS)
        self.outputs = tuple(outputs)
        self.flow = None if flow is None else LiveFlow(flow)
        self.kept: dict[tuple[int, int], float] = {}  # (output, source): last raw value the source kept

    def frame(self, ts: float, can_id: int, data: bytes) -> list[tuple[str, float]]:
        """The samples of one frame, in order."""
        found = []
        payload = self.isotp.feed(can_id, data)
        if payload is not None:
            found.extend(self.decoder.decode(ts, payload)[0])
        found.extend(self.decoder.decode_broadcast(ts, can_id, data)[0])
        samples = [(sample.signal, sample.value) for sample in found]
        if self.flow is not None:
            samples += self.flow.feed(ts, samples)
        for name, value in samples:
            for i, output in enumerate(self.outputs):
                for j, source in enumerate(output.sources):
                    if source.signal == name and source.keeps(value):
                        self.kept[i, j] = value
        return samples

    def shown(self) -> list[tuple[str, str]]:
        """The values shown now, in output order, as the board's packet lists them."""
        shown = []
        for i, output in enumerate(self.outputs):
            for j, source in enumerate(output.sources):
                value = self.kept.get((i, j), math.nan) * source.factor + source.offset
                if output.cap is not None:
                    value = min(value, output.cap)
                if math.isfinite(value):  # no value yet, or none that can be written: the next source
                    text = output.written(value)
                    if text is not None:
                        shown.append((output.key, text))
                    break
        return shown
