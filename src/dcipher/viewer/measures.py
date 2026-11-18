"""The catalogue: one quantity = one measure, its sources, its unit, its colour, its scale."""

from __future__ import annotations

from typing import Any

# Metric horsepower (735.5 W), the one on the engine data sheet: 66 kW = 90. The imperial hp (745.7 W) would give 88.
KW_TO_METRIC_HP = 1.35962


RATE_SIGNAL = "fuel_rate_cps"


COUNTER_ML_PER_COUNT = 0.081  # 66A, calibrated on the trip_fuel_l ticks


COUNTER_LH_PER_CPS = COUNTER_ML_PER_COUNT * 3.6


RATE_LABEL = {"name": RATE_SIGNAL, "label": "Fuel counter rate", "unit": "counts/s", "source": "computed"}


# One physical quantity = one measure, one unit, one colour (its type). Sources are tried in order: the first one
# present in the session gives the value. Everything else (indicators, duplicates) is only seen in diagnostics.
# `range`: scale of the curves, widened to the trip values unless `clip` (instantaneous consumption: spikes when
# stopped); without it, the scale follows the values. `cap`: ceiling applied after the source factor.
MEASURES: tuple[dict[str, Any], ...] = (
    {
        "id": "speed",
        "title": "Speed",
        "type": "speed",
        "unit": "km/h",
        "digits": 0,
        "range": (0, 100),
        "sources": [{"s": "speed"}, {"s": "speed_can"}],
    },
    {
        "id": "rpm",
        "title": "Engine speed",
        "type": "rpm",
        "unit": "rpm",
        "digits": 0,
        "range": (0, 3500),
        "sources": [{"s": "rpm"}, {"s": "rpm_can"}],
    },
    {
        "id": "power",
        "title": "Power (estimated)",
        "short": "Power",
        "type": "power",
        "unit": "hp",
        "digits": 0,
        "range": (-20, 90),
        "sources": [{"s": "power_kw", "k": KW_TO_METRIC_HP}],
    },
    {
        "id": "torque",
        "title": "Torque",
        "type": "power",
        "unit": "Nm",
        "digits": 0,
        "range": (-50, 220),
        "sources": [{"s": "torque_nm"}, {"s": "torque_can"}],
    },
    {
        "id": "pedal",
        "title": "Accelerator pedal",
        "short": "Accelerator",
        "type": "pedal",
        "unit": "%",
        "digits": 0,
        "range": (0, 100),
        "sources": [{"s": "pedal_pct"}],
    },
    {
        "id": "load",
        "title": "Engine load",
        "short": "Load",
        "type": "pedal",
        "unit": "%",
        "digits": 0,
        "range": (0, 100),
        "sources": [{"s": "load"}],
    },
    # Raw brake pressure brought to % by ÷ 2, capped at 100; the title flags the provisional scale.
    {
        "id": "brake",
        "title": "Brake pedal (scale assumed)",
        "short": "Brake",
        "type": "pedal",
        "unit": "%",
        "digits": 0,
        "range": (0, 100),
        "cap": 100,
        "sources": [{"s": "brake_pressure", "k": 0.5}],
    },
    {
        "id": "boost",
        "title": "Boost pressure",
        "short": "Boost",
        "type": "pressure",
        "unit": "bar",
        "digits": 2,
        "range": (-0.2, 1.6),
        "sources": [{"s": "boost_rel_bar"}, {"s": "boost_kpa", "k": 0.01}],
    },
    {
        "id": "boost_sp",
        "title": "Boost target",
        "short": "Target",
        "type": "pressure",
        "unit": "bar",
        "digits": 2,
        "range": (-0.2, 1.6),
        "sources": [{"s": "boost_sp_rel_bar"}],
    },
    {
        "id": "rail",
        "title": "Rail pressure",
        "short": "Rail",
        "type": "pressure",
        "unit": "bar",
        "digits": 0,
        "range": (0, 1600),
        "sources": [{"s": "rail_kpa", "k": 0.01}],
    },
    {
        "id": "baro",
        "title": "Barometric pressure",
        "short": "Baro",
        "type": "pressure",
        "unit": "bar",
        "digits": 2,
        "sources": [{"s": "baro_kpa", "k": 0.01}],
    },
    {
        "id": "maf",
        "title": "Air flow",
        "type": "neutral",
        "unit": "g/s",
        "digits": 1,
        "range": (0, 90),
        "sources": [{"s": "maf"}],
    },
    {
        "id": "fuel_lh",
        "title": "Fuel flow",
        "type": "fuel",
        "unit": "L/h",
        "digits": 1,
        "range": (0, 20),
        "sources": [{"s": "fuel_inj_lh"}, {"s": RATE_SIGNAL, "k": COUNTER_LH_PER_CPS}, {"s": "fuel_rate"}],
    },
    {
        "id": "fuel_l100",
        "title": "Instant consumption",
        "short": "Consumption",
        "type": "fuel",
        "unit": "L/100 km",
        "digits": 1,
        "range": (0, 20),
        "clip": True,
        "sources": [{"s": "fuel_inj_l100"}, {"s": "fuel_l100"}],
    },
    {
        "id": "fuel_qty",
        "title": "Injected quantity",
        "short": "Injected",
        "type": "fuel",
        "unit": "mg/stroke",
        "digits": 1,
        "range": (0, 45),
        "sources": [{"s": "fuel_qty_mg"}],
    },
    {
        "id": "coolant",
        "title": "Coolant temperature",
        "short": "Coolant",
        "type": "temperature",
        "unit": "°C",
        "digits": 0,
        "range": (0, 110),
        "warn": 105,
        "crit": 115,
        "sources": [{"s": "coolant"}, {"s": "coolant_can"}],
    },
    {
        "id": "intake",
        "title": "Intake air temperature",
        "short": "Intake air",
        "type": "temperature",
        "unit": "°C",
        "digits": 0,
        "range": (0, 50),
        "sources": [{"s": "intake_temp"}],
    },
    {
        "id": "ambient",
        "title": "Ambient temperature",
        "short": "Ambient",
        "type": "temperature",
        "unit": "°C",
        "digits": 0,
        "sources": [{"s": "ambient_temp"}, {"s": "ambient_can"}],
    },
    {
        "id": "battery",
        "title": "Battery voltage",
        "short": "Battery",
        "type": "neutral",
        "unit": "V",
        "digits": 1,
        "range": (11, 15.5),
        "low": 11.8,
        "sources": [{"s": "battery"}],
    },
    {
        "id": "odometer",
        "title": "Odometer",
        "type": "neutral",
        "unit": "km",
        "digits": 1,
        "sources": [{"s": "odometer"}],
    },
    {"id": "soot", "title": "DPF soot", "type": "neutral", "unit": "g", "digits": 2, "sources": [{"s": "soot_g"}]},
    {
        "id": "lat_g",
        "title": "Lateral acceleration",
        "short": "Lateral",
        "type": "neutral",
        "unit": "g",
        "digits": 2,
        "range": (-0.7, 0.7),
        "sources": [{"s": "lat_g"}],
    },
    {
        "id": "long_g",
        "title": "Longitudinal acceleration",
        "short": "Longitudinal",
        "type": "neutral",
        "unit": "g",
        "digits": 2,
        "range": (-0.4, 0.4),
        "sources": [{"s": "long_g"}],
    },
    {
        "id": "eco",
        "title": "Eco mode",
        "short": "Mode",
        "type": "neutral",
        "unit": "",
        "digits": 0,
        "state": True,
        "sources": [{"s": "eco_mode"}],
    },
)


MEASURE_BY_ID = {m["id"]: m for m in MEASURES}


# Signals recorded but only visible in diagnostics: duplicates, indicators, constant, refuted or unverified values.
DIAGNOSTIC_ONLY = frozenset(
    {
        "abs_active",
        "ac_compressor",
        "ac_pressure",
        "ac_request",
        "alternator_current",
        "alternator_load",
        "alternator_setpoint",
        "aux_power_w",
        "battery_bcm",
        "battery_current",
        "battery_soc",
        "belt_driver",
        "belt_passenger",
        "blinker_command",
        "boost_mbar",
        "boost_sp_hpa",
        "brake_switch",
        "brake_vacuum_kpa",
        "clutch_full",
        "clutch_touch",
        "driver_door",
        "driver_door_locked",
        "eco_accel",
        "eco_fluency",
        "eco_gear",
        "eco_meter",
        "engine_air_temp",
        "engine_fan",
        "engine_status",
        "friction_torque",
        "front_defrost",
        "front_fog",
        "fuel_counter",
        "fuel_level",
        "fuel_level_l",
        "fuel_low",
        "handbrake",
        "high_beam",
        "hood",
        "idle_target",
        "kickdown",
        "locked_outside",
        "low_beam",
        "map_kpa",
        "map_max_kpa",
        "map_mbar",
        "neutral",
        "oil_drain_km",
        "oil_pid",
        "oil_temp",
        "passenger_door",
        "pedal",
        "position_lights",
        "powertrain_setpoint",
        "rear_defrost",
        "rear_fog",
        "rear_left_door",
        "rear_right_door",
        "rear_wiper",
        "regen_ok",
        "requested_torque",
        "reverse_gear",
        "rpm_ddt",
        "shift_indicator",
        "speed_displayed",
        "steering_angle",
        "steering_rate",
        "tailgate",
        "trip_avg_speed",
        "trip_fuel_l",
        "trip_km",
        "trip_l100",
        "vehicle_minutes",
        "vehicle_state",
        "washer",
        "wheel_fl",
        "wheel_fr",
        "wheel_rl",
        "wheel_rr",
        "yaw_rate",
    }
)


def source_of(measure: dict[str, Any], series: dict[str, tuple[list[float], list[float]]]) -> dict[str, Any] | None:
    """The source giving this measure's value in this session: the first one present."""
    return next((src for src in measure["sources"] if src["s"] in series and series[src["s"]][0]), None)


def scaled(measure: dict[str, Any], source: dict[str, Any], value: float) -> float:
    """Raw value of the source brought to the measure's unit: factor, then optional ceiling."""
    value *= source.get("k", 1.0)
    cap = measure.get("cap")
    return min(value, cap) if cap is not None else value
