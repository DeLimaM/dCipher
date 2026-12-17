"""The g-g diagram: how hard the car turns, brakes and accelerates."""

from __future__ import annotations

import math
from dataclasses import dataclass

from .trip_series import Column

GG_STEP = 0.02  # g per cell


@dataclass(frozen=True)
class GGCloud:
    """Seconds per cell of `step` g (`[lateral, longitudinal, seconds]`), and the radius that holds 95 % of the time."""

    step: float
    cells: list[list[int]]
    p95: float

    @classmethod
    def of(cls, lat: Column, long: Column) -> GGCloud | None:
        """The cloud of two 1 Hz columns, None without any pair."""
        cells: dict[tuple[int, int], int] = {}
        radii = []
        for x, y in zip(lat, long, strict=True):
            if x is None or y is None:
                continue
            key = (round(x / GG_STEP), round(y / GG_STEP))
            cells[key] = cells.get(key, 0) + 1
            radii.append(math.hypot(x, y))
        if not radii:
            return None
        radii.sort()
        p95 = radii[min(int(0.95 * len(radii)), len(radii) - 1)]
        return cls(GG_STEP, [[i, j, n] for (i, j), n in sorted(cells.items())], p95)
