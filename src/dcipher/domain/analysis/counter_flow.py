"""What the fuel counter gives: rate, consumption, injected quantity."""

from array import array
from collections import deque
from collections.abc import Iterable

from .counter_rate import ML_PER_COUNT, CounterRate
from .trip_series import Samples, TripSeries

RATE_SIGNAL = "fuel_rate_cps"
L100_SIGNAL = "fuel_counter_l100"
QTY_SIGNAL = "fuel_counter_mg"
LH_PER_CPS = ML_PER_COUNT * 3.6
DIESEL_MG_PER_ML = 830.0  # 0.83 kg/L, as in the injected-flow formulas of definitions.yaml
# 4 cylinders, 4 strokes: one injection per cylinder every two turns, rpm / 30 injections a second.
MG_PER_STROKE = ML_PER_COUNT * DIESEL_MG_PER_ML * 30


class CounterFlow:
    """Fuel counter, vehicle speed and engine speed, read in time order, into the counter rate and what it gives.

    Over the window of each rate point: the consumption is the rate over the mean speed, left out below MIN_KMH
    (standing still, litres per 100 km mean nothing); the injected quantity is the rate over the mean engine speed,
    left out below MIN_RPM (engine stopped, no injection to share it out).
    """

    MIN_KMH = 5.0
    MIN_RPM = 300.0
    KEPT_S = 30.0
    INPUTS = ("fuel_counter", "speed_can", "rpm_can")

    def __init__(self) -> None:
        self._rate = CounterRate()
        self._speeds: deque[tuple[float, float]] = deque()
        self._rpms: deque[tuple[float, float]] = deque()

    @classmethod
    def over(cls, rows: Iterable[tuple[float, str, float]]) -> Samples:
        """The computed series of a trip, from its samples (time, signal, value) in time order."""
        flow = cls()
        out: dict[str, tuple[array[float], array[float]]] = {}
        for ts, name, value in rows:
            for signal, t, v in flow.feed(ts, name, value):
                entry = out.setdefault(signal, TripSeries.empty_curve())
                entry[0].append(t)
                entry[1].append(v)
        return {**out}

    def feed(self, ts: float, name: str, value: float) -> list[tuple[str, float, float]]:
        """Computed points (signal, time, value) completed by one sample of any signal."""
        if name in ("speed_can", "rpm_can"):
            kept = self._speeds if name == "speed_can" else self._rpms
            kept.append((ts, value))
            while ts - kept[0][0] > self.KEPT_S:
                kept.popleft()
            return []
        if name != "fuel_counter":
            return []
        out: list[tuple[str, float, float]] = []
        for t, cps in self._rate.feed(ts, value):
            out.append((RATE_SIGNAL, t, cps))
            start, end = t - CounterRate.WINDOW / 2, t + CounterRate.WINDOW / 2
            speed = self._mean(self._speeds, start, end)
            if speed is not None and speed >= self.MIN_KMH:
                out.append((L100_SIGNAL, t, cps * LH_PER_CPS * 100 / speed))
            rpm = self._mean(self._rpms, start, end)
            if rpm is not None and rpm >= self.MIN_RPM:
                out.append((QTY_SIGNAL, t, cps * MG_PER_STROKE / rpm))
        return out

    @staticmethod
    def _mean(kept: deque[tuple[float, float]], start: float, end: float) -> float | None:
        values = [v for t, v in kept if start <= t <= end]
        return sum(values) / len(values) if values else None
