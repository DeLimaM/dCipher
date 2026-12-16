"""The use of a switch during a trip."""

from itertools import pairwise

from .trip_series import Curve, TripSeries

# Renault 2-bit switch: 1 = released, 2 = pressed; 0 and 3 (unavailable, invalid) are dropped.
SWITCH_OFF, SWITCH_ON = 1, 2


class SwitchPresses:
    """A switch between two instants; None everywhere without its signal."""

    def __init__(self, series: TripSeries, name: str) -> None:
        self._curve = self._known(series.samples[name]) if name in series.samples else None
        self._cap = series.cap(name)

    def count(self, start: float, end: float) -> int | None:
        """Released-to-pressed transitions.

        An on-change switch is sent only when it moves: its state at the start is the last value before.
        """
        if self._curve is None:
            return None
        kept = [(t, v) for t, v in zip(*self._curve, strict=True) if t <= end]
        first = next((k for k, (t, _) in enumerate(kept) if t >= start), len(kept))
        values = [v for _, v in kept[max(first - 1, 0) :]]
        return sum(1 for a, b in pairwise(values) if a == SWITCH_OFF and b == SWITCH_ON)

    def held_s(self, start: float, seconds: int) -> int | None:
        """Seconds spent pressed."""
        if self._curve is None:
            return None
        held = TripSeries.hold(*self._curve, start, seconds, cap=self._cap)
        return sum(1 for v in held if v == SWITCH_ON)

    @staticmethod
    def _known(curve: Curve) -> Curve:
        """The known states, unavailable and invalid ones aside."""
        kept = [(t, v) for t, v in zip(*curve, strict=True) if v in (SWITCH_OFF, SWITCH_ON)]
        return [t for t, _ in kept], [v for _, v in kept]
