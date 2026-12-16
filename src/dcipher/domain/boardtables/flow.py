"""A quantity per distance drawn from a counter."""

from dataclasses import dataclass

from ..signals.definitions import Definitions
from .live_table_error import LiveTableError

FLOW_RING = 64  # LIVE_FLOW_RING: counter steps and speed samples a flow keeps


@dataclass(frozen=True)
class Flow:
    """A counter made into a rate, and the rate into a quantity per distance, from what was received so far.

    `rate`: the counter's steps (modulo `modulo`, a step above `max_step` is a reset, left out) over the last `window`
    seconds, divided by the span covered (`window`, shorter after a start or a pause), given once the span reaches
    `min_span` and at most every `emit_every` seconds. No change for more than `gap` seconds: the rate is 0 at once,
    and the next change starts a new span, as if `restart` seconds old. `per`: rate * factor * scale over the mean of
    the speed samples of the same span, no value (NaN) below `min_speed`."""

    rate: str
    per: str
    counter: str
    speed: str
    modulo: int
    max_step: int
    window: float
    min_span: float
    emit_every: float
    gap: float
    restart: float
    factor: float
    scale: float
    min_speed: float

    def check(self, defs: Definitions) -> None:
        """LiveTableError if the board could not compute this flow from these definitions."""
        broadcast = {entry.name: entry for entry in defs.broadcast}
        speed = broadcast.get(self.speed)
        if speed is None or self.counter not in broadcast:
            raise LiveTableError(f"flow {self.rate}: counter and speed must be broadcast signals")
        if speed.min_period <= 0 or self.window / speed.min_period + 1 > FLOW_RING:
            raise LiveTableError(f"flow {self.per}: {self.speed} can give more than {FLOW_RING} samples per window")
        if not (self.modulo > 0 and 0 <= self.max_step < self.modulo and self.window > 0 and self.gap > 0):
            raise LiveTableError(f"flow {self.rate}: modulo, max_step, window or gap out of range")
