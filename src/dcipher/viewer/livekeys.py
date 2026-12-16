"""The values of the MediaNav dashboard (`medianav/src/values.h`), drawn from the catalogue for the board's table.

Each key of `dash.exe` is shown as a measure of the catalogue (`measures.py`): its sources in order, their factors,
offsets, `valid` and `skip` values, its decimals and its cap, so that the board shows what the NAS dashboard shows.
A few keys have no measure and show a raw signal. The keys stay those of `values.h`; a test checks the two lists.
A source that needs a signal not polled (`poll: false`) is left out: it would never have a value. So is a key left
without any source, which `dash.exe` then shows as "--". The fuel counter rate and the consumption it gives are
computed by the board as the dashboard computes them (`DASHBOARD_FLOW`).
"""

from __future__ import annotations

from typing import Any

from ..domain.boardtables.flow import Flow
from ..domain.boardtables.live_table import LiveTable
from ..domain.boardtables.output import Output
from ..domain.boardtables.signal_dependencies import SignalDependencies
from ..domain.boardtables.source import Source
from ..domain.signals.definitions import Definitions
from .fuelcounter import COUNTER_MAX_STEP, COUNTER_MODULO, CounterFlow, CounterRate
from .measures import COUNTER_L100_SIGNAL, COUNTER_LH_PER_CPS, MEASURE_BY_ID, RATE_SIGNAL

DASHBOARD_FLOW = Flow(
    rate=RATE_SIGNAL,
    per=COUNTER_L100_SIGNAL,
    counter="fuel_counter",
    speed="speed_can",
    modulo=COUNTER_MODULO,
    max_step=COUNTER_MAX_STEP,
    window=CounterRate.WINDOW,
    min_span=CounterRate.MIN_SPAN,
    emit_every=CounterRate.EMIT_EVERY,
    gap=CounterRate.GAP,
    restart=CounterRate.RESTART,
    factor=COUNTER_LH_PER_CPS,
    scale=100,
    min_speed=CounterFlow.MIN_KMH,
)

# Dashboard key → catalogue measure, in the order of VALUE_LIST; the link_* values come from the sender, not from the
# table. None: the raw signal of the same name, without decimals, for keys no
# measure carries as the dashboard labels
# them (`regen_ok` is diagnostic only; the `brake` measure is the pressure brought to %, the page shows it raw).
KEYS: dict[str, str | None] = {
    "fuel_l100": "fuel_l100",
    "boost_rel_bar": "boost",
    "boost_sp_rel_bar": "boost_sp",
    "power_kw": "power",
    "torque_can": "torque",
    "fuel_inj_lh": "fuel_lh",
    "coolant_can": "coolant",
    "speed_can": "speed",
    "intake_temp": "engine_air_temp",  # the bus's sensor: the PID 0x0F one is not polled
    "rail_kpa": "rail",
    "battery": "battery",
    "soot_g": "soot",
    "regen_ok": None,
    "dpf_warning": "dpf_warning",
    "trip_km": "trip_km",
    "trip_l100": "trip_l100",
    "trip_avg_speed": "trip_avg_speed",
    "trip_fuel_l": "trip_fuel",
    "fuel_level_l": "fuel_tank",
    "oil_drain_km": "oil_drain",
    "lat_g": "lat_g",
    "long_g": "long_g",
    "yaw_rate": "yaw_rate",
    "brake_pressure": None,
    "steering_angle": "steering_angle",
}


class DashboardTable:
    """The board's decoding table for the dashboard (`LiveTable`), drawn from the definitions."""

    def __init__(self, defs: Definitions) -> None:
        self.defs = defs
        # Signals that would never have a value on the board: those not polled, and what is computed from them.
        dead = {sig.name for sig in defs.signals if not sig.poll}
        names = {d.name for d in defs.derived} | dead
        dependencies = SignalDependencies(defs, DASHBOARD_FLOW)
        self._dead = {name for name in names if dependencies.of([name]) & dead}

    def _output(self, key: str, measure: dict[str, Any]) -> Output:
        """A catalogue measure as a dashboard value under `key`, without its dead sources."""
        sources = tuple(
            Source(
                src["s"],
                factor=src.get("k", 1.0),
                offset=src.get("b", 0.0),
                valid=tuple(src.get("valid", ())),
                skip=tuple(src.get("skip", ())),
            )
            for src in measure["sources"]
            if src["s"] not in self._dead
        )
        return Output(key, measure["digits"], sources, measure.get("cap"))

    def outputs(self) -> list[Output]:
        """The board's outputs, in the order of the dashboard's keys, without those no source can give (the board
        refuses an output without a source)."""
        raw = {key: {"digits": 0, "sources": [{"s": key}]} for key, ident in KEYS.items() if ident is None}
        outputs = (
            self._output(key, raw[key] if ident is None else MEASURE_BY_ID[ident]) for key, ident in KEYS.items()
        )
        return [output for output in outputs if output.sources]

    def table(self) -> LiveTable:
        """The table served to the board."""
        return LiveTable.of(self.defs, self.outputs(), DASHBOARD_FLOW)
