"""How long the values of a signal hold."""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Sequence
from itertools import accumulate
from operator import sub

HOLD_CAP_SECONDS = 30.0  # a value is not extended beyond this: beyond it, nothing is known
SHAPE_SLICES = 24  # the distribution drawn along a range bar: time per slice between the min and the max


class HeldValues:
    """Values and how long each one held: what the time-weighted statistics are made of. Equal values are grouped:
    a signal takes far fewer values than it has samples."""

    def __init__(self, pairs: Iterable[tuple[float, float]]) -> None:
        held: dict[float, float] = {}
        for value, duration in pairs:
            if duration > 0:
                held[value] = held.get(value, 0.0) + duration
        self.pairs = held.items()
        self.total = sum(held.values())

    @classmethod
    def within(
        cls, ts: Sequence[float], vs: Sequence[float], start: float, end: float, cap: float = HOLD_CAP_SECONDS
    ) -> tuple[HeldValues, range]:
        """How long each value is valid within [start, end], and the indices of the samples seen."""
        first = max(bisect_right(ts, start) - 1, 0)
        seen = range(first, max(bisect_right(ts, end), first))  # min and max cover them all, even those without weight
        if not seen:
            return cls([]), seen
        taken = ts[first : seen.stop]
        begins = [max(taken[0], start), *taken[1:]]
        stops = [*taken[1:], end]
        if cap != math.inf:
            stops = [b if b < (limit := t + cap) else limit for t, b in zip(taken, stops, strict=True)]
        # No list of pairs: a long trip has millions, which the garbage collector would walk again and again.
        durations = map(sub, stops, begins)
        return cls(zip(vs[first : seen.stop], durations, strict=True)), seen

    def mean(self) -> float:
        """Time-weighted average."""
        return sum(v * d for v, d in self.pairs) / self.total

    def stddev(self, mean: float) -> float:
        """Time-weighted standard deviation around `mean`."""
        return math.sqrt(sum(d * (v - mean) ** 2 for v, d in self.pairs) / self.total)

    def quantiles(self, *shares: float) -> list[float]:
        """For each share, the value under which that share of the time was spent."""
        ordered = sorted(self.pairs)
        elapsed = list(accumulate(d for _, d in ordered))
        return [ordered[min(bisect_left(elapsed, q * self.total), len(ordered) - 1)][0] for q in shares]

    def shape(self, low: float, high: float, slices: int = SHAPE_SLICES) -> list[float]:
        """Time per equal slice of [low, high]: the shape of the distribution along a range bar."""
        shape = [0.0] * slices
        width = high - low
        for value, duration in self.pairs:
            k = min(max(int((value - low) / width * slices), 0), slices - 1) if width > 0 else 0
            shape[k] += duration
        return [round(v, 1) for v in shape]
