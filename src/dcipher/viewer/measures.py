"""The catalogue: one quantity = one measure, its sources, its unit, its colour, its scale."""

from __future__ import annotations

from typing import Any

# Metric horsepower (735.5 W), the one on the engine data sheet: 66 kW = 90. The imperial hp (745.7 W) would give 88.
KW_TO_METRIC_HP = 1.35962


RATE_SIGNAL = "fuel_rate_cps"


COUNTER_L100_SIGNAL = "fuel_counter_l100"


COUNTER_ML_PER_COUNT = 0.080  # 66A FuelConsumption: 80 mm³ per count in Renault's CAN list


COUNTER_LH_PER_CPS = COUNTER_ML_PER_COUNT * 3.6


COUNTER_QTY_SIGNAL = "fuel_counter_mg"


DIESEL_MG_PER_ML = 830.0  # 0.83 kg/L, as in the injected-flow formulas of definitions.yaml


# 4 cylinders, 4 strokes: one injection per cylinder every two turns, rpm / 30 injections a second.
COUNTER_MG_PER_STROKE = COUNTER_ML_PER_COUNT * DIESEL_MG_PER_ML * 30


RATE_LABEL = {"name": RATE_SIGNAL, "label": "Fuel counter rate", "unit": "counts/s", "source": "computed"}


COUNTER_L100_LABEL = {
    "name": COUNTER_L100_SIGNAL,
    "label": "Consumption from the fuel counter",
    "unit": "L/100km",
    "source": "computed",
}


COUNTER_QTY_LABEL = {
    "name": COUNTER_QTY_SIGNAL,
    "label": "Injected quantity from the fuel counter",
    "unit": "mg/stroke",
    "source": "computed",
}


# Computed by the dashboard from the fuel counter: in no definition, listed in each trip's catalogue.
COMPUTED_LABELS = (RATE_LABEL, COUNTER_L100_LABEL, COUNTER_QTY_LABEL)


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


# Signals of Renault's CAN list and other broadcast frames.
GROUPED: tuple[dict[str, Any], ...] = (
    _m(
        "Chassis", "steering_angle", "Steering wheel angle (left +)", "neutral", "°", 0, "steering_angle", form="signed"
    ),
    _m("Chassis", "steering_rate", "Steering wheel speed", "neutral", "°/s", 0, "steering_rate", form="signed"),
    _m("Chassis", "yaw_rate", "Yaw rate", "neutral", "°/s", 1, "yaw_rate", form="signed"),
    _m("Chassis", "brake_vacuum", "Brake servo vacuum", "pressure", "bar", 2, "brake_vacuum_kpa", k=0.01),
    _m("Chassis", "wheel_fl", "Wheel front left", "speed", "rpm", 0, "wheel_fl"),
    _m("Chassis", "wheel_fr", "Wheel front right", "speed", "rpm", 0, "wheel_fr"),
    _m("Chassis", "wheel_rl", "Wheel rear left", "speed", "rpm", 0, "wheel_rl"),
    _m("Chassis", "wheel_rr", "Wheel rear right", "speed", "rpm", 0, "wheel_rr"),
    _m("Engine", "requested_torque", "Requested torque", "power", "Nm", 0, "requested_torque", form="signed"),
    _m("Engine", "friction_torque", "Engine friction torque", "power", "Nm", 0, "friction_torque"),
    _m("Pedals", "powertrain_setpoint", "Powertrain setpoint", "pedal", "%", 0, "powertrain_setpoint", range=(0, 100)),
    _m("Engine", "idle_target", "Idle speed target", "rpm", "rpm", 0, "idle_target"),
    _m("Temperatures", "engine_air_temp", "Engine air temperature", "temperature", "°C", 0, "engine_air_temp"),
    _m("Engine", "ac_pressure", "A/C high pressure", "pressure", "bar", 1, "ac_pressure", form="cloud"),
    _m("Electrical", "alternator_setpoint", "Alternator voltage request", "neutral", "V", 2, "alternator_setpoint"),
    _m("Electrical", "battery_current", "Battery current", "neutral", "A", 0, "battery_current", form="signed"),
    _m("Electrical", "alternator_current", "Alternator current", "neutral", "A", 0, "alternator_current"),
    _m("Electrical", "alternator_load", "Alternator load", "pedal", "%", 0, "alternator_load", range=(0, 100)),
    _m("Electrical", "battery_soc", "Battery state of charge", "neutral", "%", 0, "battery_soc"),
    _m("Electrical", "aux_power", "Accessory electrical power", "neutral", "W", 0, "aux_power_w"),
    _m("Trip computer", "fuel_tank", "Fuel in tank (displayed)", "fuel", "L", 0, "fuel_level_l", form="step"),
    _m("Trip computer", "oil_drain", "Distance to oil change", "neutral", "km", 0, "oil_drain_km", form="step"),
    _m("Trip computer", "trip_km", "Trip distance", "neutral", "km", 1, "trip_km", form="step"),
    _m("Trip computer", "trip_fuel", "Trip fuel", "fuel", "L", 1, "trip_fuel_l", form="step"),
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
    _s(
        "indicator_lamps",
        "Indicator lamps",
        "blinker_lamps",
        {0: "Off", 1: "Left", 2: "Right", 3: "Hazard"},
        (1, 2, 3),
    ),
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
    # Cluster telltales.
    _s("mil", "Engine malfunction lamp", "mil_lamp", {0: "Off", 3: "On"}, (3,)),
    _s("preheat", "Diesel preheating lamp", "preheat_lamp", OFF_ON, (1,)),
    _s("coolant_warning", "Coolant temperature warning", "coolant_warning", OFF_ON, (1,)),
    _s("dpf_warning", "Particulate filter warning", "dpf_warning", {0: "Off", 1: "Clogged"}, (1,)),
    _s("oil_warning", "Oil pressure warning", "oil_pressure_warning", OFF_ON, (1,)),
    _s("lamp_check", "Cluster lamp check", "lamp_check", {0: "No", 1: "In progress"}, (1,)),
    _s("airbag", "Airbag fault lamp", "airbag_lamp", {0: "Off", 1: "Fault", 2: "Fault"}, (1, 2)),
    _s("abs_fault", "ABS fault", "abs_fault", {0: "No", 1: "Fault"}, (1,)),
    _s("esp_fault", "ESC fault", "esp_fault", {0: "No", 1: "Fault"}, (1,)),
    _s(
        "battery_warning",
        "Battery warning",
        "battery_warning",
        {0: "Off", 1: "Check", 2: "Red alert", 3: "Check + red"},
        (1, 2, 3),
    ),
    _s(
        "vehicle_warning",
        "Vehicle warning",
        "vehicle_warning",
        {0: "Off", 1: "Service", 2: "Stop", 3: "Service + stop"},
        (1, 2, 3),
    ),
)


# One physical quantity = one measure, one unit, one colour (its type). Sources are tried in order: the first one
# present in the session gives the value. Broadcast frames come first when they carry the same quantity: they arrive
# far more often than a polled PID. Everything else (duplicates, raw values) is only seen in diagnostics.
# `range`: scale of the curves, widened to the trip values unless `clip` (instantaneous consumption: spikes when
# stopped); without it, the scale follows the values. `cap`: ceiling applied after the source factor.
# `smooth`: continuous quantity, interpolated between two close samples on the gauges during playback.
# Source: `k` factor, then `b` offset; `valid`: the only raw values kept (two-bit switches: 0 and 3 mean
# "unavailable" and "invalid"), the others are skipped as if not received; `skip`: raw values skipped the same way
# (a byte at 0xFF, out of the physical range).
# `group`: section of the Measures page (`GROUPS` gives their order).
# `state`: shown as text, `labels` gives the text of each raw value.
# `form`: how the curve is drawn, after the nature of the signal (`FORMS`); a plain area when absent. `ref`: the
# setpoint drawn against the measure in the "ref" form.
FORMS = frozenset(
    {
        "signed",  # around zero, the negative part hatched
        "ref",  # actual against its setpoint (`ref`), the gap hatched while the actual lags below
        "switch",  # all or nothing: filled while on, like a bar code
        "step",  # slow counter: scale fitted to the window, change over the window
        "cloud",  # noisy: samples as dots, median line
    }
)
MEASURES: tuple[dict[str, Any], ...] = (
    {
        "id": "speed",
        "group": "Driving",
        "title": "Speed",
        "type": "speed",
        "unit": "km/h",
        "digits": 0,
        "range": (0, 100),
        "smooth": True,
        "sources": [{"s": "speed_can"}, {"s": "speed_displayed"}],
    },
    {
        "id": "rpm",
        "group": "Driving",
        "title": "Engine speed",
        "type": "rpm",
        "unit": "rpm",
        "digits": 0,
        "range": (0, 3500),
        "smooth": True,
        "sources": [{"s": "rpm_can"}],
    },
    {
        "id": "power",
        "form": "signed",
        "group": "Driving",
        "title": "Power (estimated)",
        "short": "Power",
        "type": "power",
        "unit": "hp",
        "digits": 0,
        "range": (-20, 90),
        "smooth": True,
        "sources": [{"s": "power_kw", "k": KW_TO_METRIC_HP}],
    },
    {
        "id": "torque",
        "form": "signed",
        "group": "Driving",
        "title": "Torque",
        "type": "power",
        "unit": "Nm",
        "digits": 0,
        "range": (-50, 220),
        "smooth": True,
        "sources": [{"s": "torque_can"}],
    },
    {
        "id": "pedal",
        "group": "Pedals",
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
        "group": "Pedals",
        "title": "Engine load",
        "short": "Load",
        "type": "pedal",
        "unit": "%",
        "digits": 0,
        "range": (0, 100),
        "sources": [{"s": "load_can"}, {"s": "load"}],
    },
    # Raw brake pressure brought to % by ÷ 2, capped at 100; the title flags the provisional scale.
    {
        "id": "brake",
        "group": "Pedals",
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
        "form": "switch",
        "group": "Pedals",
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
        "form": "ref",
        "ref": "boost_sp",
        "group": "Engine",
        "title": "Boost pressure",
        "short": "Boost",
        "type": "pressure",
        "unit": "bar",
        "digits": 2,
        "range": (-0.2, 1.6),
        "sources": [{"s": "boost_rel_bar"}, {"s": "boost_kpa", "k": 0.01}],
        "smooth": True,
    },
    {
        "id": "boost_sp",
        "group": "Engine",
        "title": "Boost target",
        "short": "Target",
        "type": "pressure",
        "unit": "bar",
        "digits": 2,
        "range": (-0.2, 1.6),
        "sources": [{"s": "boost_sp_rel_bar"}],
        "smooth": True,
    },
    {
        "id": "rail",
        "group": "Engine",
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
        "group": "Engine",
        "title": "Barometric pressure",
        "short": "Baro",
        "type": "pressure",
        "unit": "bar",
        "digits": 2,
        "sources": [{"s": "baro_kpa", "k": 0.01}],
    },
    {
        "id": "maf",
        "group": "Engine",
        "title": "Air flow",
        "type": "neutral",
        "unit": "g/s",
        "digits": 1,
        "range": (0, 90),
        "sources": [{"s": "maf"}],
    },
    {
        "id": "fuel_lh",
        "group": "Fuel",
        "title": "Fuel flow",
        "type": "fuel",
        "unit": "L/h",
        "digits": 1,
        "range": (0, 20),
        "sources": [{"s": RATE_SIGNAL, "k": COUNTER_LH_PER_CPS}, {"s": "fuel_inj_lh"}, {"s": "fuel_rate"}],
    },
    {
        "id": "fuel_l100",
        "form": "cloud",
        "group": "Fuel",
        "title": "Instant consumption",
        "short": "Consumption",
        "type": "fuel",
        "unit": "L/100 km",
        "digits": 1,
        "range": (0, 20),
        "clip": True,
        "sources": [{"s": COUNTER_L100_SIGNAL}, {"s": "fuel_inj_l100"}, {"s": "fuel_l100"}],
    },
    {
        "id": "fuel_qty",
        "group": "Fuel",
        "title": "Injected quantity",
        "short": "Injected",
        "type": "fuel",
        "unit": "mg/stroke",
        "digits": 1,
        "range": (0, 45),
        "sources": [{"s": "fuel_qty_mg"}, {"s": COUNTER_QTY_SIGNAL}],
    },
    {
        "id": "coolant",
        "group": "Temperatures",
        "title": "Coolant temperature",
        "short": "Coolant",
        "type": "temperature",
        "unit": "°C",
        "digits": 0,
        "range": (0, 110),
        "warn": 105,
        "crit": 115,
        # 0x5DA sends 0xFF (215 °C) at key-on and now and then.
        "sources": [{"s": "coolant_can", "skip": (215,)}],
    },
    {
        "id": "intake",
        "group": "Temperatures",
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
        "group": "Temperatures",
        "title": "Ambient temperature",
        "short": "Ambient",
        "type": "temperature",
        "unit": "°C",
        "digits": 0,
        "sources": [{"s": "ambient_can"}],
    },
    {
        "id": "battery",
        "form": "ref",
        "ref": "alternator_setpoint",
        "group": "Electrical",
        "title": "Battery voltage",
        "short": "Battery",
        "type": "neutral",
        "unit": "V",
        "digits": 1,
        "range": (11, 15.5),
        "low": 11.8,
        "sources": [{"s": "battery_bcm"}, {"s": "battery"}],
    },
    {
        "id": "odometer",
        "form": "step",
        "group": "Trip computer",
        "title": "Odometer",
        "type": "neutral",
        "unit": "km",
        "digits": 1,
        "sources": [{"s": "odometer"}],
    },
    {
        "id": "soot",
        "form": "step",
        "group": "Engine",
        "title": "DPF soot",
        "type": "neutral",
        "unit": "g",
        "digits": 2,
        "sources": [{"s": "soot_g"}],
    },
    {
        "id": "lat_g",
        "form": "signed",
        "group": "Chassis",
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
        "form": "signed",
        "group": "Chassis",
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
        "group": "States",
        "title": "Eco mode",
        "short": "Mode",
        "type": "neutral",
        "unit": "",
        "digits": 0,
        "state": True,
        "labels": {1: "Eco", 2: "Normal"},
        "sources": [{"s": "eco_mode", "valid": (1, 2)}],
    },
    *GROUPED,
    *STATES,
)


GROUPS = (
    "Driving",
    "Pedals",
    "Engine",
    "Fuel",
    "Temperatures",
    "Chassis",
    "Electrical",
    "Trip computer",
    "Eco coaching",
    "States",
)


# In section order, catalogue order within a section: the Measures page follows it.
MEASURES = tuple(sorted(MEASURES, key=lambda m: GROUPS.index(m["group"])))


MEASURE_BY_ID = {m["id"]: m for m in MEASURES}


# Raw values that carry a state, per signal: the others (unavailable, invalid) do not show the field is filled.
VALID_RAW = {src["s"]: src["valid"] for m in reversed(MEASURES) for src in m["sources"] if "valid" in src}


# Signals recorded but only visible in diagnostics: duplicates, raw values, refuted ones.
DIAGNOSTIC_ONLY = frozenset(
    {
        "boost_mbar",
        "boost_sp_hpa",
        "fuel_counter",
        "map_kpa",
        "map_max_kpa",
        "map_mbar",
        "regen_ok",
        "vehicle_minutes",
    }
)


Series = dict[str, tuple[list[float], list[float]]]


def source_series(source: dict[str, Any], series: Series) -> tuple[list[float], list[float]]:
    """Samples of a source, without the raw values outside `valid` or in `skip`."""
    entry = series.get(source["s"], ([], []))
    ts, vs = entry
    valid, skip = source.get("valid"), source.get("skip", ())
    if all((valid is None or v in valid) and v not in skip for v in vs):
        return entry
    kept = [(t, v) for t, v in zip(ts, vs, strict=True) if (valid is None or v in valid) and v not in skip]
    return [t for t, _ in kept], [v for _, v in kept]


def source_of(measure: dict[str, Any], series: Series) -> dict[str, Any] | None:
    """The source giving this measure's value in this session: the first one present."""
    return next((src for src in measure["sources"] if source_series(src, series)[0]), None)


def scaled(measure: dict[str, Any], source: dict[str, Any], value: float) -> float:
    """Raw value of the source brought to the measure's unit: factor, offset, then optional ceiling."""
    value = value * source.get("k", 1.0) + source.get("b", 0.0)
    cap = measure.get("cap")
    return min(value, cap) if cap is not None else value
