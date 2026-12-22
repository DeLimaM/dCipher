"""The catalogue: one quantity = one measure, its sources, its unit, its colour, its scale."""

from ..trip.recorded_signal import RecordedSignal
from .counter_flow import L100_SIGNAL, LH_PER_CPS, QTY_SIGNAL, RATE_SIGNAL
from .measure import Measure
from .measure_source import MeasureSource

# Metric horsepower (735.5 W), the one on the engine data sheet: 66 kW = 90. The imperial hp (745.7 W) would give 88.
KW_TO_METRIC_HP = 1.35962
# Computed by the dashboard from the fuel counter: in no definition, listed in each trip's catalogue.
COMPUTED_SIGNALS = (
    RecordedSignal(RATE_SIGNAL, "Fuel counter rate", "counts/s", "computed"),
    RecordedSignal(L100_SIGNAL, "Consumption from the fuel counter", "L/100km", "computed"),
    RecordedSignal(QTY_SIGNAL, "Injected quantity from the fuel counter", "mg/stroke", "computed"),
)
SWITCH_VALUES = (1, 2)  # Renault two-bit switch: 1 = no, 2 = yes
TANK_INVALID = (127,)  # seven bits all set
ECO_OFF_SCALE = (125, 126, 127)  # codes above the 0-100 scale of the scores

# Signals of Renault's CAN list and other broadcast frames.
GROUPED: tuple[Measure, ...] = (
    Measure.of(
        "Chassis", "steering_angle", "Steering wheel angle (left +)", "neutral", "°", 0, "steering_angle", form="signed"
    ),
    Measure.of("Chassis", "steering_rate", "Steering wheel speed", "neutral", "°/s", 0, "steering_rate", form="signed"),
    Measure.of("Chassis", "yaw_rate", "Yaw rate", "neutral", "°/s", 1, "yaw_rate", form="signed"),
    Measure.of("Chassis", "brake_vacuum", "Brake servo vacuum", "pressure", "bar", 2, "brake_vacuum_kpa", factor=0.01),
    Measure.of("Chassis", "wheel_fl", "Wheel front left", "speed", "rpm", 0, "wheel_fl"),
    Measure.of("Chassis", "wheel_fr", "Wheel front right", "speed", "rpm", 0, "wheel_fr"),
    Measure.of("Chassis", "wheel_rl", "Wheel rear left", "speed", "rpm", 0, "wheel_rl"),
    Measure.of("Chassis", "wheel_rr", "Wheel rear right", "speed", "rpm", 0, "wheel_rr"),
    Measure.of("Engine", "requested_torque", "Requested torque", "power", "Nm", 0, "requested_torque", form="signed"),
    Measure.of("Engine", "friction_torque", "Engine friction torque", "power", "Nm", 0, "friction_torque"),
    Measure.of(
        "Pedals", "powertrain_setpoint", "Powertrain setpoint", "pedal", "%", 0, "powertrain_setpoint", scale=(0, 100)
    ),
    Measure.of("Engine", "idle_target", "Idle speed target", "rpm", "rpm", 0, "idle_target"),
    Measure.of("Temperatures", "engine_air_temp", "Engine air temperature", "temperature", "°C", 0, "engine_air_temp"),
    Measure.of("Engine", "ac_pressure", "A/C high pressure", "pressure", "bar", 1, "ac_pressure", form="cloud"),
    Measure.of(
        "Electrical", "alternator_setpoint", "Alternator voltage request", "neutral", "V", 2, "alternator_setpoint"
    ),
    Measure.of("Electrical", "battery_current", "Battery current", "neutral", "A", 0, "battery_current", form="signed"),
    Measure.of("Electrical", "alternator_current", "Alternator current", "neutral", "A", 0, "alternator_current"),
    Measure.of("Electrical", "alternator_load", "Alternator load", "pedal", "%", 0, "alternator_load", scale=(0, 100)),
    Measure.of("Electrical", "battery_soc", "Battery state of charge", "neutral", "%", 0, "battery_soc"),
    Measure.of("Electrical", "aux_power", "Accessory electrical power", "neutral", "W", 0, "aux_power_w"),
    Measure.of(
        "Trip computer",
        "fuel_tank",
        "Fuel in tank (displayed)",
        "fuel",
        "L",
        0,
        "fuel_level_l",
        form="step",
        skip=TANK_INVALID,
    ),
    Measure.of("Trip computer", "oil_drain", "Distance to oil change", "neutral", "km", 0, "oil_drain_km", form="step"),
    Measure.of("Trip computer", "trip_km", "Trip distance", "neutral", "km", 1, "trip_km", form="step"),
    Measure.of("Trip computer", "trip_fuel", "Trip fuel", "fuel", "L", 1, "trip_fuel_l", form="step"),
    Measure.of("Trip computer", "trip_l100", "Trip average consumption", "fuel", "L/100 km", 1, "trip_l100"),
    Measure.of("Trip computer", "trip_avg_speed", "Trip average speed", "speed", "km/h", 1, "trip_avg_speed"),
    Measure.of("Eco coaching", "eco_meter", "Econometer", "neutral", "%", 0, "eco_meter", skip=ECO_OFF_SCALE),
    Measure.of(
        "Eco coaching", "eco_accel", "Eco score: acceleration", "neutral", "%", 0, "eco_accel", skip=ECO_OFF_SCALE
    ),
    Measure.of(
        "Eco coaching", "eco_fluency", "Eco score: anticipation", "neutral", "%", 0, "eco_fluency", skip=ECO_OFF_SCALE
    ),
    Measure.of("Eco coaching", "eco_gear", "Eco score: gear shifts", "neutral", "%", 0, "eco_gear", skip=ECO_OFF_SCALE),
)


NO_YES = {1: "No", 2: "Yes"}
CLOSED_OPEN = {1: "Closed", 2: "Open"}
OFF_ON = {0: "Off", 1: "On"}

STATES: tuple[Measure, ...] = (
    Measure.state_of("reverse", "Reverse gear", "reverse_gear", {1: "No", 2: "Engaged"}, (2,)),
    Measure.state_of("neutral_gear", "Neutral", "neutral", {1: "In gear", 2: "Neutral"}, (2,)),
    Measure.state_of("clutch_touch", "Clutch touched", "clutch_touch", NO_YES, (2,)),
    Measure.state_of("shift", "Gear shift indicator", "shift_indicator", {1: "Up", 2: "Down", 3: "None"}, (1, 2)),
    Measure.state_of("brake_switch", "Brake pedal switch", "brake_switch", {0: "Released", 1: "Pressed"}, (1,)),
    Measure.state_of("handbrake", "Handbrake", "handbrake", {1: "Released", 2: "Applied"}, (2,)),
    Measure.state_of("kickdown", "Kick-down", "kickdown", OFF_ON, (1,)),
    Measure.state_of("abs", "ABS regulating", "abs_active", {0: "No", 1: "Active"}, (1,)),
    Measure.state_of(
        "engine_status", "Engine status", "engine_status", {0: "Stopped", 2: "Running", 3: "Driven"}, (3,)
    ),
    Measure.state_of(
        "vehicle_state",
        "Vehicle state",
        "vehicle_state",
        {3: "Battery", 4: "Accessory", 5: "Ignition", 6: "Starting", 7: "Engine running"},
        (6,),
    ),
    Measure.state_of("blinker", "Indicator stalk", "blinker_command", {0: "Off", 1: "Left", 2: "Right"}, (1, 2)),
    Measure.state_of(
        "indicator_lamps",
        "Indicator lamps",
        "blinker_lamps",
        {0: "Off", 1: "Left", 2: "Right", 3: "Hazard"},
        (1, 2, 3),
    ),
    Measure.state_of("low_beam", "Low beam", "low_beam", OFF_ON, (1,)),
    Measure.state_of("high_beam", "High beam", "high_beam", OFF_ON, (1,)),
    Measure.state_of("position_lights", "Position lights", "position_lights", OFF_ON, (1,)),
    Measure.state_of("front_fog", "Front fog lights", "front_fog", OFF_ON, (1,)),
    Measure.state_of("rear_fog", "Rear fog light", "rear_fog", OFF_ON, (1,)),
    Measure.state_of("driver_door", "Driver door", "driver_door", CLOSED_OPEN, (2,)),
    Measure.state_of("passenger_door", "Passenger door", "passenger_door", CLOSED_OPEN, (2,)),
    Measure.state_of("rear_left_door", "Rear left door", "rear_left_door", CLOSED_OPEN, (2,)),
    Measure.state_of("rear_right_door", "Rear right door", "rear_right_door", CLOSED_OPEN, (2,)),
    Measure.state_of("tailgate", "Tailgate", "tailgate", CLOSED_OPEN, (2,)),
    Measure.state_of("hood", "Bonnet", "hood", {1: "Open", 2: "Closed"}, (1,)),
    Measure.state_of("locked_outside", "Locked from outside", "locked_outside", {0: "No", 1: "Locked"}, (1,)),
    Measure.state_of(
        "driver_door_locked", "Driver door lock", "driver_door_locked", {0: "Unlocked", 1: "Locked"}, (1,)
    ),
    Measure.state_of(
        "belt_driver", "Driver seatbelt reminder", "belt_driver", {0: "Off", 1: "Warning", 2: "Warning"}, (1, 2)
    ),
    Measure.state_of(
        "belt_passenger",
        "Passenger seatbelt reminder",
        "belt_passenger",
        {0: "Off", 1: "Warning", 2: "Warning"},
        (1, 2),
    ),
    Measure.state_of("rear_defrost", "Rear window defrost", "rear_defrost", OFF_ON, (1,)),
    Measure.state_of("front_defrost", "Windscreen defrost", "front_defrost", OFF_ON, (1,)),
    Measure.state_of("ac_request", "A/C requested", "ac_request", {0: "No", 1: "Requested"}, (1,)),
    Measure.state_of("ac_compressor", "A/C compressor clutch", "ac_compressor", {0: "Off", 1: "Engaged"}, (1,)),
    Measure.state_of(
        "engine_fan", "Engine fan request", "engine_fan", {0: "Off", 1: "Low", 2: "Mid", 3: "High"}, (1, 2, 3)
    ),
    Measure.state_of("washer", "Windscreen washer", "washer", {1: "No", 2: "Washing"}, (2,)),
    # Cluster telltales.
    Measure.state_of("mil", "Engine malfunction lamp", "mil_lamp", {0: "Off", 3: "On"}, (3,)),
    Measure.state_of("preheat", "Diesel preheating lamp", "preheat_lamp", OFF_ON, (1,)),
    Measure.state_of("coolant_warning", "Coolant temperature warning", "coolant_warning", OFF_ON, (1,)),
    Measure.state_of("dpf_warning", "Particulate filter warning", "dpf_warning", {0: "Off", 1: "Clogged"}, (1,)),
    Measure.state_of("oil_warning", "Oil pressure warning", "oil_pressure_warning", OFF_ON, (1,)),
    Measure.state_of("lamp_check", "Cluster lamp check", "lamp_check", {0: "No", 1: "In progress"}, (1,)),
    Measure.state_of("airbag", "Airbag fault lamp", "airbag_lamp", {0: "Off", 1: "Fault", 2: "Fault"}, (1, 2)),
    Measure.state_of("abs_fault", "ABS fault", "abs_fault", {0: "No", 1: "Fault"}, (1,)),
    Measure.state_of("esp_fault", "ESC fault", "esp_fault", {0: "No", 1: "Fault"}, (1,)),
    Measure.state_of(
        "battery_warning",
        "Battery warning",
        "battery_warning",
        {0: "Off", 1: "Check", 2: "Red alert", 3: "Check + red"},
        (1, 2, 3),
    ),
    Measure.state_of(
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
MEASURES: tuple[Measure, ...] = (
    Measure(
        id="speed",
        group="Driving",
        title="Speed",
        kind="speed",
        unit="km/h",
        digits=0,
        scale=(0, 100),
        smooth=True,
        sources=(
            MeasureSource("speed_can"),
            MeasureSource("speed_displayed"),
        ),
    ),
    Measure(
        id="rpm",
        group="Driving",
        title="Engine speed",
        kind="rpm",
        unit="rpm",
        digits=0,
        scale=(0, 3500),
        smooth=True,
        sources=(MeasureSource("rpm_can"),),
    ),
    Measure(
        id="power",
        form="signed",
        group="Driving",
        title="Power (estimated)",
        short="Power",
        kind="power",
        unit="hp",
        digits=0,
        scale=(-20, 90),
        smooth=True,
        sources=(MeasureSource("power_kw", factor=KW_TO_METRIC_HP),),
    ),
    Measure(
        id="torque",
        form="signed",
        group="Driving",
        title="Torque",
        kind="power",
        unit="Nm",
        digits=0,
        scale=(-50, 220),
        smooth=True,
        sources=(MeasureSource("torque_can"),),
    ),
    Measure(
        id="pedal",
        group="Pedals",
        title="Accelerator pedal",
        short="Accelerator",
        kind="pedal",
        unit="%",
        digits=0,
        scale=(0, 100),
        sources=(MeasureSource("pedal_pct"),),
    ),
    Measure(
        id="load",
        group="Pedals",
        title="Engine load",
        short="Load",
        kind="pedal",
        unit="%",
        digits=0,
        scale=(0, 100),
        sources=(
            MeasureSource("load_can"),
            MeasureSource("load"),
        ),
    ),
    # Raw brake pressure brought to % by ÷ 2, capped at 100; the title flags the provisional scale.
    Measure(
        id="brake",
        group="Pedals",
        title="Brake pedal (scale assumed)",
        short="Brake",
        kind="pedal",
        unit="%",
        digits=0,
        scale=(0, 100),
        cap=100,
        sources=(MeasureSource("brake_pressure", factor=0.5),),
    ),
    # Floor switch of the pedal: 0 % released, 100 % pressed to the floor, nothing in between.
    Measure(
        id="clutch",
        form="switch",
        group="Pedals",
        title="Clutch pedal (floor switch)",
        short="Clutch",
        kind="pedal",
        unit="%",
        digits=0,
        scale=(0, 100),
        sources=(MeasureSource("clutch_full", factor=100, offset=-100, valid=SWITCH_VALUES),),
    ),
    Measure(
        id="boost",
        form="ref",
        ref="boost_sp",
        group="Engine",
        title="Boost pressure",
        short="Boost",
        kind="pressure",
        unit="bar",
        digits=2,
        scale=(-0.2, 1.6),
        sources=(
            MeasureSource("boost_rel_bar"),
            MeasureSource("boost_kpa", factor=0.01),
        ),
        smooth=True,
    ),
    Measure(
        id="boost_sp",
        group="Engine",
        title="Boost target",
        short="Target",
        kind="pressure",
        unit="bar",
        digits=2,
        scale=(-0.2, 1.6),
        sources=(MeasureSource("boost_sp_rel_bar"),),
        smooth=True,
    ),
    Measure(
        id="rail",
        group="Engine",
        title="Rail pressure",
        short="Rail",
        kind="pressure",
        unit="bar",
        digits=0,
        scale=(0, 1600),
        sources=(MeasureSource("rail_kpa", factor=0.01),),
    ),
    Measure(
        id="baro",
        group="Engine",
        title="Barometric pressure",
        short="Baro",
        kind="pressure",
        unit="bar",
        digits=2,
        sources=(MeasureSource("baro_kpa", factor=0.01),),
    ),
    Measure(
        id="maf",
        group="Engine",
        title="Air flow",
        kind="neutral",
        unit="g/s",
        digits=1,
        scale=(0, 90),
        sources=(MeasureSource("maf"),),
    ),
    Measure(
        id="fuel_lh",
        group="Fuel",
        title="Fuel flow",
        kind="fuel",
        unit="L/h",
        digits=1,
        scale=(0, 20),
        sources=(
            MeasureSource(RATE_SIGNAL, factor=LH_PER_CPS),
            MeasureSource("fuel_inj_lh"),
            MeasureSource("fuel_rate"),
        ),
    ),
    Measure(
        id="fuel_l100",
        form="cloud",
        group="Fuel",
        title="Instant consumption",
        short="Consumption",
        kind="fuel",
        unit="L/100 km",
        digits=1,
        scale=(0, 20),
        clip=True,
        sources=(
            MeasureSource(L100_SIGNAL),
            MeasureSource("fuel_inj_l100"),
            MeasureSource("fuel_l100"),
        ),
    ),
    Measure(
        id="fuel_qty",
        group="Fuel",
        title="Injected quantity",
        short="Injected",
        kind="fuel",
        unit="mg/stroke",
        digits=1,
        scale=(0, 45),
        sources=(
            MeasureSource("fuel_qty_mg"),
            MeasureSource(QTY_SIGNAL),
        ),
    ),
    Measure(
        id="coolant",
        group="Temperatures",
        title="Coolant temperature",
        short="Coolant",
        kind="temperature",
        unit="°C",
        digits=0,
        scale=(0, 110),
        warn=105,
        crit=115,
        # 0x5DA sends 0xFF (215 °C) at key-on and now and then.
        sources=(MeasureSource("coolant_can", skip=(215,)),),
    ),
    Measure(
        id="intake",
        group="Temperatures",
        title="Intake air temperature",
        short="Intake air",
        kind="temperature",
        unit="°C",
        digits=0,
        scale=(0, 50),
        sources=(MeasureSource("intake_temp"),),
    ),
    Measure(
        id="ambient",
        group="Temperatures",
        title="Ambient temperature",
        short="Ambient",
        kind="temperature",
        unit="°C",
        digits=0,
        sources=(MeasureSource("ambient_can"),),
    ),
    Measure(
        id="battery",
        form="ref",
        ref="alternator_setpoint",
        group="Electrical",
        title="Battery voltage",
        short="Battery",
        kind="neutral",
        unit="V",
        digits=1,
        scale=(11, 15.5),
        low=11.8,
        sources=(
            MeasureSource("battery_bcm"),
            MeasureSource("battery"),
        ),
    ),
    Measure(
        id="odometer",
        form="step",
        group="Trip computer",
        title="Odometer",
        kind="neutral",
        unit="km",
        digits=1,
        sources=(MeasureSource("odometer"),),
    ),
    Measure(
        id="soot",
        form="step",
        group="Engine",
        title="DPF soot",
        kind="neutral",
        unit="g",
        digits=2,
        sources=(MeasureSource("soot_g"),),
    ),
    Measure(
        id="lat_g",
        form="signed",
        group="Chassis",
        title="Lateral acceleration",
        short="Lateral",
        kind="neutral",
        unit="g",
        digits=2,
        scale=(-0.7, 0.7),
        smooth=True,
        sources=(MeasureSource("lat_g"),),
    ),
    Measure(
        id="long_g",
        form="signed",
        group="Chassis",
        title="Longitudinal acceleration",
        short="Longitudinal",
        kind="neutral",
        unit="g",
        digits=2,
        scale=(-0.4, 0.4),
        smooth=True,
        sources=(MeasureSource("long_g"),),
    ),
    Measure(
        id="eco",
        group="States",
        title="Eco mode",
        short="Mode",
        kind="neutral",
        unit="",
        digits=0,
        state=True,
        labels={1: "Eco", 2: "Normal"},
        sources=(MeasureSource("eco_mode", valid=(1, 2)),),
    ),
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
MEASURES = tuple(sorted(MEASURES, key=lambda m: GROUPS.index(m.group)))


MEASURE_BY_ID = {m.id: m for m in MEASURES}


# Raw values that carry a state, per signal: the others (unavailable, invalid) do not show the field is filled.
VALID_RAW = {
    source.signal: source.valid for m in reversed(MEASURES) for source in m.sources if source.valid is not None
}


# Signals recorded but only visible in diagnostics: duplicates, raw values, refuted ones.
DIAGNOSTIC_ONLY = frozenset(
    {
        "boost_mbar",
        "boost_sp_hpa",
        "fuel_counter",
        "fuel_low",  # a bus bit that is not the state of the cluster's lamp
        "map_kpa",
        "map_max_kpa",
        "map_mbar",
        "regen_ok",
        "vehicle_minutes",
    }
)
