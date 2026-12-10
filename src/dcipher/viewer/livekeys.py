"""The values of the MediaNav dashboard (`medianav/src/values.h`), drawn from the catalogue for the board's table.

Each key of `dash.exe` is shown as a measure of the catalogue (`measures.py`): its sources in order, their factors,
offsets, `valid` and `skip` values, its decimals and its cap, so that the board shows what the NAS dashboard shows.
A few keys have no measure and show a raw signal. The keys stay those of `values.h`; a test checks the two lists.
"""

from __future__ import annotations

from ..core.livetable import Output, Source
from .measures import COMPUTED_SIGNALS, MEASURE_BY_ID

# Dashboard key → catalogue measure, in the order of VALUE_LIST; the link_* values come from the sender, not from the
# table. None: the raw signal of the same name, with the decimals of RAW_DIGITS (none by default), for keys no
# measure carries as the dashboard labels
# them (`regen_ok` is diagnostic only; the `brake` measure is the pressure brought to %, the page shows it raw; the
# `fuel_lh` measure starts with a counter rate the table does not compute).
KEYS: dict[str, str | None] = {
    "fuel_l100": "fuel_l100",
    "boost_rel_bar": "boost",
    "boost_sp_rel_bar": "boost_sp",
    "power_kw": "power",
    "torque_can": "torque",
    "fuel_inj_lh": None,
    "coolant_can": "coolant",
    "speed_can": "speed",
    "intake_temp": "intake",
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


# Decimals of a raw signal, when not 0.
RAW_DIGITS: dict[str, int] = {"fuel_inj_lh": 1}


def measure_output(key: str, measure: dict) -> Output:
    """A catalogue measure as a dashboard value under `key`."""
    sources = tuple(
        Source(
            src["s"],
            factor=src.get("k", 1.0),
            offset=src.get("b", 0.0),
            valid=tuple(src.get("valid", ())),
            skip=tuple(src.get("skip", ())),
        )
        for src in measure["sources"]
        if src["s"] not in COMPUTED_SIGNALS  # the dashboard's own, from the 66A counter: the board has no such signal
    )
    return Output(key, measure["digits"], sources, measure.get("cap"))


def dashboard_outputs() -> list[Output]:
    """The board's outputs, in the order of the dashboard's keys."""
    return [
        Output(key, RAW_DIGITS.get(key, 0), (Source(key),))
        if measure is None
        else measure_output(key, MEASURE_BY_ID[measure])
        for key, measure in KEYS.items()
    ]
