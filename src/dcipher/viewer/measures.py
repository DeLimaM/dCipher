"""The catalogue: one quantity = one measure, its sources, its unit, its colour, its scale."""

from __future__ import annotations

from typing import Any

# Metric horsepower (735.5 W), the one on the engine data sheet: 66 kW = 90. The imperial hp (745.7 W) would give 88.
KW_TO_METRIC_HP = 1.35962


RATE_SIGNAL = "fuel_rate_cps"


COUNTER_ML_PER_COUNT = 0.081  # 66A, calibrated on the trip_fuel_l ticks


COUNTER_LH_PER_CPS = COUNTER_ML_PER_COUNT * 3.6


RATE_LABEL = {"name": RATE_SIGNAL, "label": "Fuel counter rate", "unit": "counts/s", "source": "computed"}


SWITCH_VALUES = (1, 2)  # Renault two-bit switch: 1 = no, 2 = yes


def _m(group: str, ident: str, title: str, kind: str, unit: str, digits: int, signal: str, **extra: Any) -> dict:
    source = {"s": signal, **({"k": extra.pop("k")} if "k" in extra else {})}
    return {
        "id": ident,
        "title": title,
        "type": kind,
        "unit": unit,
        "digits": digits,
        "group": group,
        "sources": [source],
        **extra,
    }


# Signals of Renault's CAN list and other broadcast frames, below the main grid of the Measures page.
GROUPED: tuple[dict[str, Any], ...] = (
    _m("Chassis", "steering_angle", "Steering wheel angle (left +)", "neutral", "°", 0, "steering_angle"),
    _m("Chassis", "steering_rate", "Steering wheel speed", "neutral", "°/s", 0, "steering_rate"),
    _m("Chassis", "yaw_rate", "Yaw rate", "neutral", "°/s", 1, "yaw_rate"),
    _m("Chassis", "brake_vacuum", "Brake servo vacuum", "pressure", "bar", 2, "brake_vacuum_kpa", k=0.01),
    _m("Chassis", "wheel_fl", "Wheel front left", "speed", "rpm", 0, "wheel_fl"),
    _m("Chassis", "wheel_fr", "Wheel front right", "speed", "rpm", 0, "wheel_fr"),
    _m("Chassis", "wheel_rl", "Wheel rear left", "speed", "rpm", 0, "wheel_rl"),
    _m("Chassis", "wheel_rr", "Wheel rear right", "speed", "rpm", 0, "wheel_rr"),
    _m("Engine", "requested_torque", "Requested torque", "power", "Nm", 0, "requested_torque"),
    _m("Engine", "friction_torque", "Engine friction torque", "power", "Nm", 0, "friction_torque"),
    _m("Engine", "powertrain_setpoint", "Powertrain setpoint", "pedal", "%", 0, "powertrain_setpoint", range=(0, 100)),
    _m("Engine", "idle_target", "Idle speed target", "rpm", "rpm", 0, "idle_target"),
    _m("Engine", "engine_air_temp", "Engine air temperature", "temperature", "°C", 0, "engine_air_temp"),
    _m("Engine", "ac_pressure", "A/C high pressure", "pressure", "bar", 1, "ac_pressure"),
    _m("Electrical", "alternator_setpoint", "Alternator voltage request", "neutral", "V", 2, "alternator_setpoint"),
    _m("Electrical", "battery_current", "Battery current", "neutral", "A", 0, "battery_current"),
    _m("Electrical", "alternator_current", "Alternator current", "neutral", "A", 0, "alternator_current"),
    _m("Electrical", "alternator_load", "Alternator load", "pedal", "%", 0, "alternator_load", range=(0, 100)),
    _m("Electrical", "battery_soc", "Battery state of charge", "neutral", "%", 0, "battery_soc"),
    _m("Electrical", "aux_power", "Accessory electrical power", "neutral", "W", 0, "aux_power_w"),
    _m("Trip computer", "fuel_tank", "Fuel in tank (displayed)", "fuel", "L", 0, "fuel_level_l"),
    _m("Trip computer", "oil_drain", "Distance to oil change", "neutral", "km", 0, "oil_drain_km"),
    _m("Trip computer", "trip_km", "Trip distance", "neutral", "km", 1, "trip_km"),
    _m("Trip computer", "trip_fuel", "Trip fuel", "fuel", "L", 1, "trip_fuel_l"),
    _m("Trip computer", "trip_l100", "Trip average consumption", "fuel", "L/100 km", 1, "trip_l100"),
    _m("Trip computer", "trip_avg_speed", "Trip average speed", "speed", "km/h", 1, "trip_avg_speed"),
    _m("Eco coaching", "eco_meter", "Econometer", "neutral", "%", 0, "eco_meter"),
    _m("Eco coaching", "eco_accel", "Eco score: acceleration", "neutral", "%", 0, "eco_accel"),
    _m("Eco coaching", "eco_fluency", "Eco score: anticipation", "neutral", "%", 0, "eco_fluency"),
    _m("Eco coaching", "eco_gear", "Eco score: gear shifts", "neutral", "%", 0, "eco_gear"),
)


def _s(ident: str, title: str, signal: str, labels: dict[int, str], on: tuple[int, ...]) -> dict:
    """A state shown as text; `on`: raw values that stand out (pressed, open, on). Unlabelled values: unknown."""
    return {
        "id": ident,
        "title": title,
        "type": "neutral",
        "unit": "",
        "digits": 0,
        "group": "States",
        "state": True,
        "labels": labels,
        "on": list(on),
        "sources": [{"s": signal, "valid": tuple(labels)}],
    }


NO_YES = {1: "No", 2: "Yes"}
CLOSED_OPEN = {1: "Closed", 2: "Open"}
OFF_ON = {0: "Off", 1: "On"}

STATES: tuple[dict[str, Any], ...] = (
    _s("reverse", "Reverse gear", "reverse_gear", {1: "No", 2: "Engaged"}, (2,)),
    _s("neutral_gear", "Neutral", "neutral", {1: "In gear", 2: "Neutral"}, (2,)),
    _s("clutch_touch", "Clutch touched", "clutch_touch", NO_YES, (2,)),
    _s("shift", "Gear shift indicator", "shift_indicator", {1: "Up", 2: "Down", 3: "None"}, (1, 2)),
    _s("brake_switch", "Brake pedal switch", "brake_switch", {0: "Released", 1: "Pressed"}, (1,)),
    _s("handbrake", "Handbrake", "handbrake", {1: "Released", 2: "Applied"}, (2,)),
    _s("kickdown", "Kick-down", "kickdown", OFF_ON, (1,)),
    _s("abs", "ABS regulating", "abs_active", {0: "No", 1: "Active"}, (1,)),
    _s("engine_status", "Engine status", "engine_status", {0: "Stopped", 2: "Running", 3: "Driven"}, (3,)),
    _s(
        "vehicle_state",
        "Vehicle state",
        "vehicle_state",
        {3: "Battery", 4: "Accessory", 5: "Ignition", 6: "Starting", 7: "Engine running"},
        (6,),
    ),
    _s("blinker", "Indicator stalk", "blinker_command", {0: "Off", 1: "Left", 2: "Right"}, (1, 2)),
    _s("low_beam", "Low beam", "low_beam", OFF_ON, (1,)),
    _s("high_beam", "High beam", "high_beam", OFF_ON, (1,)),
    _s("position_lights", "Position lights", "position_lights", OFF_ON, (1,)),
    _s("front_fog", "Front fog lights", "front_fog", OFF_ON, (1,)),
    _s("rear_fog", "Rear fog light", "rear_fog", OFF_ON, (1,)),
    _s("driver_door", "Driver door", "driver_door", CLOSED_OPEN, (2,)),
    _s("passenger_door", "Passenger door", "passenger_door", CLOSED_OPEN, (2,)),
    _s("rear_left_door", "Rear left door", "rear_left_door", CLOSED_OPEN, (2,)),
    _s("rear_right_door", "Rear right door", "rear_right_door", CLOSED_OPEN, (2,)),
    _s("tailgate", "Tailgate", "tailgate", CLOSED_OPEN, (2,)),
    _s("hood", "Bonnet", "hood", {1: "Open", 2: "Closed"}, (1,)),
    _s("locked_outside", "Locked from outside", "locked_outside", {0: "No", 1: "Locked"}, (1,)),
    _s("driver_door_locked", "Driver door lock", "driver_door_locked", {0: "Unlocked", 1: "Locked"}, (1,)),
    _s("belt_driver", "Driver seatbelt reminder", "belt_driver", {0: "Off", 1: "Warning", 2: "Warning"}, (1, 2)),
    _s(
        "belt_passenger",
        "Passenger seatbelt reminder",
        "belt_passenger",
        {0: "Off", 1: "Warning", 2: "Warning"},
        (1, 2),
    ),
    _s("fuel_low", "Low fuel warning", "fuel_low", {0: "No", 1: "Low"}, (1,)),
    _s("rear_defrost", "Rear window defrost", "rear_defrost", OFF_ON, (1,)),
    _s("front_defrost", "Windscreen defrost", "front_defrost", OFF_ON, (1,)),
    _s("ac_request", "A/C requested", "ac_request", {0: "No", 1: "Requested"}, (1,)),
    _s("ac_compressor", "A/C compressor clutch", "ac_compressor", {0: "Off", 1: "Engaged"}, (1,)),
    _s("engine_fan", "Engine fan request", "engine_fan", {0: "Off", 1: "Low", 2: "Mid", 3: "High"}, (1, 2, 3)),
    _s("washer", "Windscreen washer", "washer", {1: "No", 2: "Washing"}, (2,)),
    _s("rear_wiper", "Rear wiper", "rear_wiper", {1: "On", 2: "Off"}, (1,)),
)


# One physical quantity = one measure, one unit, one colour (its type). Sources are tried in order: the first one
# present in the session gives the value. Everything else (duplicates, raw values) is only seen in diagnostics.
# `range`: scale of the curves, widened to the trip values unless `clip` (instantaneous consumption: spikes when
# stopped); without it, the scale follows the values. `cap`: ceiling applied after the source factor.
# Source: `k` factor, then `b` offset; `valid`: the only raw values kept (two-bit switches: 0 and 3 mean
# "unavailable" and "invalid"), the others are skipped as if not received.
# `group`: section of the Measures page below the main grid; none = main grid (and dashboard).
# `state`: shown as text, `labels` gives the text of each raw value.
MEASURES: tuple[dict[str, Any], ...] = (
    {
        "id": "speed",
        "title": "Speed",
        "type": "speed",
        "unit": "km/h",
        "digits": 0,
        "range": (0, 100),
        "sources": [{"s": "speed"}, {"s": "speed_can"}, {"s": "speed_displayed"}],
    },
    {
        "id": "rpm",
        "title": "Engine speed",
        "type": "rpm",
        "unit": "rpm",
        "digits": 0,
        "range": (0, 3500),
        "sources": [{"s": "rpm"}, {"s": "rpm_can"}, {"s": "rpm_ddt"}],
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
    # Floor switch of the pedal: 0 % released, 100 % pressed to the floor, nothing in between.
    {
        "id": "clutch",
        "title": "Clutch pedal (floor switch)",
        "short": "Clutch",
        "type": "pedal",
        "unit": "%",
        "digits": 0,
        "range": (0, 100),
        "sources": [{"s": "clutch_full", "k": 100, "b": -100, "valid": SWITCH_VALUES}],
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
        "sources": [{"s": "battery"}, {"s": "battery_bcm"}],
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
        "labels": {1: "Eco", 2: "Normal"},
        "sources": [{"s": "eco_mode"}],
    },
    *GROUPED,
    *STATES,
)


MEASURE_BY_ID = {m["id"]: m for m in MEASURES}


# Signals recorded but only visible in diagnostics: duplicates, raw values, refuted ones.
DIAGNOSTIC_ONLY = frozenset(
    {
        "boost_mbar",
        "boost_sp_hpa",
        "fuel_counter",
        "fuel_level",
        "map_kpa",
        "map_max_kpa",
        "map_mbar",
        "oil_pid",
        "oil_temp",
        "pedal",
        "regen_ok",
        "vehicle_minutes",
    }
)


Series = dict[str, tuple[list[float], list[float]]]


def source_series(source: dict[str, Any], series: Series) -> tuple[list[float], list[float]]:
    """Samples of a source, without the raw values outside `valid`."""
    entry = series.get(source["s"], ([], []))
    ts, vs = entry
    valid = source.get("valid")
    if valid is None or all(v in valid for v in vs):
        return entry
    kept = [(t, v) for t, v in zip(ts, vs, strict=True) if v in valid]
    return [t for t, _ in kept], [v for _, v in kept]


def source_of(measure: dict[str, Any], series: Series) -> dict[str, Any] | None:
    """The source giving this measure's value in this session: the first one present."""
    return next((src for src in measure["sources"] if source_series(src, series)[0]), None)


def scaled(measure: dict[str, Any], source: dict[str, Any], value: float) -> float:
    """Raw value of the source brought to the measure's unit: factor, offset, then optional ceiling."""
    value = value * source.get("k", 1.0) + source.get("b", 0.0)
    cap = measure.get("cap")
    return min(value, cap) if cap is not None else value
