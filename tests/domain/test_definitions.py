from pathlib import Path
from statistics import median

import pytest

from dcipher.domain.signals.definitions import UDS_READ_DID
from dcipher.domain.signals.formula import byte_variables
from dcipher.infrastructure.definitions import DefinitionError, parse_definitions, read_definitions

SIG_A = "{name: a, obd_pid: 0x0C, bytes: 1, formula: A}"
BASE = """
version: "t1"
ecu: {tx_id: 0x7E0, rx_id: 0x7E8}
"""


def test_project_definitions(defs):
    assert defs.tx_id == 0x7E0 and defs.rx_id == 0x7E8 and defs.padding == 0x55
    names = {s.name for s in defs.signals}
    assert {"map_kpa", "baro_kpa", "fuel_rate", "fuel_qty_mg"} <= names
    # A quantity a broadcast frame carries is not polled as well.
    assert not names & {"rpm", "speed", "coolant", "ambient_temp", "pedal", "fuel_level", "torque_nm", "rpm_ddt"}
    assert {"rpm_can", "speed_can", "coolant_can", "ambient_can", "pedal_pct", "torque_can", "fuel_level_l"} <= {
        b.name for b in defs.broadcast
    }
    assert {d.name for d in defs.derived} == {
        "boost_kpa",
        "boost_rel_bar",
        "boost_sp_rel_bar",
        "fuel_l100",
        "fuel_inj_lh",
        "fuel_inj_l100",
        "power_kw",
        "load_can",
    }
    maf = defs.signal_for(0x01, 0x10)
    assert maf is not None and maf.request == b"\x01\x10"
    assert defs.signal_for(0x01, 0x0C) is None
    assert len(defs.sha256) == 64


def test_uds_signal_and_defaults():
    d = parse_definitions(
        BASE
        + """
signals:
  - {name: inj, uds_did: 0x2001, bytes: 2, formula: "(A*256+B)/100"}
"""
    )
    s = d.signals[0]
    assert s.service == UDS_READ_DID and s.request == b"\x22\x20\x01"
    assert s.period == 1.0 and s.label == "inj" and s.unit == ""
    assert d.padding is None and d.min_interval == 0.05 and d.timeout == 0.2
    assert d.signal_for(0x01, 0x0C) is None


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("[]", "mapping"),
        ("version: [", "invalid YAML"),
        ("ecu: {tx_id: 0x7E0, rx_id: 0x7E8}", "version"),
        ('version: "1"\necu: {tx_id: 0x7E8, rx_id: 0x7E8}', "outside diagnostics"),
        ('version: "1"\necu: {tx_id: 0x7E0, rx_id: 0x123}', "rx_id"),
        ('version: "1"\necu: {tx_id: 0x7E0, rx_id: 0x7E8, padding: 300}', "padding"),
        ('version: "1"\necu: {tx_id: true, rx_id: 0x7E8}', "tx_id"),
        (BASE + "poll: {timeout: 0}", "timeout"),
        (BASE + "signals: [{name: 1x, obd_pid: 0x0C, bytes: 1, formula: A}]", "identifier"),
        (BASE + "signals: [{name: a, bytes: 1, formula: A}]", "OR"),
        (BASE + "signals: [{name: a, obd_pid: 0x0C, uds_did: 1, bytes: 1, formula: A}]", "OR"),
        (BASE + "signals: [{name: a, obd_pid: 0x20, bytes: 4, formula: A}]", "mask"),
        (BASE + "signals: [{name: a, obd_pid: 0x0C, bytes: 9, formula: A}]", "bytes"),
        (BASE + "signals: [{name: a, obd_pid: 0x0C, bytes: 1}]", "missing formula"),
        (BASE + "signals: [{name: a, obd_pid: 0x0C, bytes: 1, formula: 'A +'}]", "syntax"),
        (BASE + "signals: [{name: a, obd_pid: 0x0C, bytes: 1, formula: 'A+B'}]", "outside the 1 bytes"),
        (BASE + "signals: [{name: a, obd_pid: 0x0C, bytes: 1, formula: A, period: -1}]", "period"),
        (BASE + "signals: [{name: a, obd_pid: 0x0C, bytes: 1, formula: A, poll: 0}]", "'poll' must be true or false"),
        (
            BASE + f"signals: [{SIG_A}, {{name: b, obd_pid: 0x0C, bytes: 1, formula: A}}]",
            "already used",
        ),
        (
            BASE + f"signals: [{SIG_A}, {{name: a, obd_pid: 0x0D, bytes: 1, formula: A}}]",
            "duplicate",
        ),
        (BASE + "derived: [{name: 2b, formula: x}]", "derived #1"),
        (BASE + "derived: [{name: b, formula: zz}]", "unknown"),
        (BASE + "derived: [{name: b}]", "missing formula"),
        (BASE + "derived: [{name: b, formula: '1', trigger: [zz]}]", "trigger"),
        (BASE + "derived: [{name: b, formula: '1', trigger: zz}]", "trigger"),
    ],
)
def test_invalid(body, message):
    with pytest.raises(DefinitionError, match=message):
        parse_definitions(body)


def test_python_tags_are_refused():
    with pytest.raises(DefinitionError, match="invalid YAML"):
        parse_definitions("!!python/object/apply:os.getcwd []")


def test_the_real_definitions_read_the_maximum_manifold_pressure():
    """0x4F byte D × 10 kPa: the scale of PID 0x0B."""
    defs = read_definitions(Path(__file__).resolve().parents[2] / "definitions.yaml")
    signal = next(s for s in defs.signals if s.name == "map_max_kpa")
    assert signal.ident == 0x4F
    assert signal.nbytes == 4
    assert signal.formula(byte_variables(bytes([0, 0, 0, 255]))) == 2550


DEFINITIONS = Path(__file__).resolve().parents[2] / "definitions.yaml"


def test_the_real_scale_of_the_manifold_pressure():
    signal = next(s for s in read_definitions(DEFINITIONS).signals if s.name == "map_kpa")
    assert signal.formula(byte_variables(bytes([0x0A]))) == 100
    assert signal.formula(byte_variables(bytes([0x10]))) == 160


@pytest.mark.parametrize(("raw_frame", "expected"), [("0000000000000041", 1), ("0000000000000042", 2)])
def test_eco_mode_is_read_as_in_the_car(raw_frame, expected):
    defs = read_definitions(DEFINITIONS)
    eco = defs.broadcast_for(0x5DE)[0]
    assert eco.name == "eco_mode"
    assert eco.formula(byte_variables(bytes.fromhex(raw_frame))) == expected


BROADCAST_BASE = """
version: "1"
ecu: {tx_id: 0x7E0, rx_id: 0x7E8}
signals:
  - {name: a, obd_pid: 0x0C, bytes: 1, formula: A}
"""


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ("{name: 1x, can_id: 0x100, bytes: 1, formula: A}", "name"),
        ("{name: b, can_id: 0x800, bytes: 1, formula: A}", "can_id"),
        ("{name: b, can_id: 0x7E8, bytes: 1, formula: A}", "reserved"),
        ("{name: b, can_id: 0x100, bytes: 1, formula: B}", "outside the"),
        ("{name: a, can_id: 0x100, bytes: 1, formula: A}", "duplicate"),
    ],
)
def test_invalid_broadcast_frames(line, message):
    with pytest.raises(DefinitionError, match=message):
        parse_definitions(f"{BROADCAST_BASE}broadcast:\n  - {line}\n")


def test_several_values_per_frame_and_an_unknown_identifier():
    defs = parse_definitions(
        f"{BROADCAST_BASE}broadcast:\n"
        "  - {name: b, can_id: 0x100, bytes: 1, formula: A}\n"
        "  - {name: c, can_id: 0x100, bytes: 2, formula: B}\n"
    )
    assert [b.name for b in defs.broadcast_for(0x100)] == ["b", "c"]
    assert defs.broadcast_for(0x101) == ()


def test_a_derived_signal_can_read_a_broadcast_frame():
    defs = parse_definitions(
        f"{BROADCAST_BASE}derived:\n  - {{name: d, formula: b * 2}}\n"
        "broadcast:\n  - {name: b, can_id: 0x100, bytes: 1, formula: A}\n"
    )
    assert defs.derived[0].formula({"b": 3.0}) == 6.0


def test_a_name_shared_by_a_derived_signal_and_a_broadcast_frame_is_refused():
    with pytest.raises(DefinitionError, match="duplicate"):
        parse_definitions(
            f"{BROADCAST_BASE}derived:\n  - {{name: b, formula: a}}\n"
            "broadcast:\n  - {name: b, can_id: 0x100, bytes: 1, formula: A}\n"
        )


# 350 with the engine running, no indicator, every door, the tailgate and the bonnet closed, unlocked.
DOOR_CLOSED_ENGINE = {
    "vehicle_state": 7.0,
    "blinker_command": 0.0,
    "driver_door": 1.0,
    "passenger_door": 1.0,
    "rear_left_door": 1.0,
    "rear_right_door": 1.0,
    "tailgate": 1.0,
    "hood": 2.0,
    "locked_outside": 0.0,
}
# 55D states that stayed off on every trip.
COMFORT_OFF = {
    "driver_door_locked": 0.0,
    "high_beam": 0.0,
    "rear_defrost": 0.0,
    "front_defrost": 0.0,
    "ac_request": 0.0,
    "washer": 1.0,
}


@pytest.mark.parametrize(
    ("can_id", "raw_frame", "expected"),
    [
        (  # dashboard display
            0x646,
            "00410A2881562AA0",
            {"trip_l100": 6.5, "trip_km": 520.0, "trip_fuel_l": 34.2, "trip_avg_speed": 68.2},
        ),
        (0x186, "00002F9320FA22", {"pedal_pct": 100.0, "rpm_can": 0.0, "torque_can": -19.5, "requested_torque": 0.0}),
        (0x186, "00002F93200022", {"pedal_pct": 0.0, "rpm_can": 0.0, "torque_can": -19.5, "requested_torque": 0.0}),
        (
            0x66A,
            "05FE006363C00000",
            {
                "fuel_counter": 99.0,
                "shift_indicator": 3.0,
                "mil_lamp": 0.0,
                "preheat_lamp": 0.0,
                "coolant_warning": 0.0,
                "dpf_warning": 0.0,
            },
        ),
        # Engine malfunction lamp lit at key-on.
        (
            0x66A,
            "18FE000000C00000",
            {
                "fuel_counter": 0.0,
                "shift_indicator": 3.0,
                "mil_lamp": 3.0,
                "preheat_lamp": 0.0,
                "coolant_warning": 0.0,
                "dpf_warning": 0.0,
            },
        ),
        # 12E in a right turn, then braking: lateral, longitudinal and yaw from the ESP sensor
        (0x12E, "B67F9B6A60FFFF00", {"lat_g": -101 * 0.00444, "long_g": -17 * 0.00474, "yaw_rate": -346 * 0.1119}),
        (0x12E, "8A80088100FFFF00", {"lat_g": 8 * 0.00444, "long_g": -61 * 0.00474, "yaw_rate": 16 * 0.1119}),
        (0x352, "5D00003D", {"brake_pressure": 61.0}),
        (0x350, "C753AE5014989485", {"brake_switch": 0.0, "vehicle_minutes": 5_484_112.0, **DOOR_CLOSED_ENGINE}),
        (0x350, "C753AE5314C89485", {"brake_switch": 1.0, "vehicle_minutes": 5_484_115.0, **DOOR_CLOSED_ENGINE}),
    ],
)
def test_broadcast_frames_compared_with_the_car(can_id, raw_frame, expected):
    defs = read_definitions(DEFINITIONS)
    data = bytes.fromhex(raw_frame)
    read_back = {b.name: b.formula(byte_variables(data[: b.nbytes])) for b in defs.broadcast_for(can_id)}
    assert read_back == pytest.approx(expected)


# Frames recorded on the car, expected values from an independent decoder of Renault's CAN-V list.
@pytest.mark.parametrize(
    ("can_id", "raw_frame", "expected"),
    [
        (
            0x0C6,
            "96A181547FECA6E2",
            {"steering_angle": 579.4, "steering_rate": 34.1},
        ),  # largest angle seen, to the left
        (0x0C6, "7C67738A7FEDB6FD", {"steering_angle": -92.0, "steering_rate": -318.9}),
        (0x090, "010005DAF0000000", {"brake_vacuum_kpa": 75.0}),
        (0x18A, "4CF8C826AA040000", {"friction_torque": 26.5, "powertrain_setpoint": 100.0, "kickdown": 1.0}),
        (0x1B0, "0E2C2AC000000000", {"aux_power_w": 560.0, "alternator_setpoint": 11.7, "battery_current": -149.0}),
        (0x1B0, "1D8B55C800000000", {"aux_power_w": 1160.0, "alternator_setpoint": 14.075, "battery_current": 23.0}),
        (
            0x1F6,
            "0060803C00FFFFFE",
            {"ac_pressure": 6.0, "engine_status": 2.0, "ac_compressor": 0.0, "engine_fan": 0.0},
        ),
        (0x217, "FFFF003D62620038", {"speed_displayed": 98.2}),
        (0x242, "8000FFEFFE000D00", {"abs_active": 1.0}),
        (0x29A, "4C284C5A24DA02E5", {"wheel_fl": 0x4C5A * 0.0417, "wheel_fr": 0x4C28 * 0.0417}),
        (0x29C, "4BF04B7FFFFF24D1", {"wheel_rl": 0x4BF0 * 0.0417, "wheel_rr": 0x4B7F * 0.0417}),
        (0x41D, "F120380000000000", {"alternator_current": 112.0}),
        (0x4AC, "83867820A0000000", {"battery_bcm": 14.04, "battery_soc": 97.0}),
        (0x4F8, "661030FFFF03FF00", {"fuel_low": 1.0, "handbrake": 1.0, "lamp_check": 0.0, "airbag_lamp": 0.0}),
        (0x4F8, "581030FFFF03FF00", {"fuel_low": 0.0, "handbrake": 2.0, "lamp_check": 0.0, "airbag_lamp": 0.0}),
        # Cluster lamp check in progress.
        (0x4F8, "481830FFFF03FF00", {"fuel_low": 0.0, "handbrake": 2.0, "lamp_check": 1.0, "airbag_lamp": 0.0}),
        (0x41A, "10100000", {"oil_pressure_warning": 0.0}),
        (0x666, "34000000", {"abs_fault": 0.0, "esp_fault": 0.0}),
        # Reverse with the clutch down, then neutral with the low beam on.
        (
            0x55D,
            "01E5A0C092800000",
            {
                "reverse_gear": 2.0,
                "neutral": 1.0,
                "clutch_full": 2.0,
                "clutch_touch": 2.0,
                "low_beam": 0.0,
                **COMFORT_OFF,
            },
        ),
        (
            0x55D,
            "39D952C091C00000",
            {
                "reverse_gear": 1.0,
                "neutral": 2.0,
                "clutch_full": 1.0,
                "clutch_touch": 1.0,
                "low_beam": 1.0,
                **COMFORT_OFF,
            },
        ),
        (0x5DA, "327700007D340C00", {"coolant_can": 10.0, "idle_target": 952.0, "oil_drain_km": 13324.0}),
        (0x648, "0000005FFC7EC606", {"eco_accel": 95.0, "eco_fluency": 126.0, "eco_gear": 126.0, "eco_meter": 99.0}),
        (0x653, "0050080000000000", {"belt_driver": 1.0, "belt_passenger": 1.0}),
        (0x65C, "66FE000000000000", {"engine_air_temp": 11.0, "alternator_load": 254 * 0.390625}),
        (0x6FB, "0F03FF2000FF0036", {"fuel_level_l": 16.0, "battery_warning": 0.0, "vehicle_warning": 0.0}),
        (0x6FB, "0F03FF1600FF0036", {"fuel_level_l": 11.0, "battery_warning": 0.0, "vehicle_warning": 0.0}),
        # Position lights on, eco mode off; fog lights off, indicators off.
        (
            0x5DE,
            "0400000000000042",
            {"eco_mode": 2.0, "position_lights": 1.0, "front_fog": 0.0, "rear_fog": 0.0, "blinker_lamps": 0.0},
        ),
        # Hazard lights flashing, lamps on; then left, then right only.
        (
            0x5DE,
            "6000000000000042",
            {"eco_mode": 2.0, "position_lights": 0.0, "front_fog": 0.0, "rear_fog": 0.0, "blinker_lamps": 3.0},
        ),
        (
            0x5DE,
            "2600000000000042",
            {"eco_mode": 2.0, "position_lights": 1.0, "front_fog": 0.0, "rear_fog": 0.0, "blinker_lamps": 1.0},
        ),
        (
            0x5DE,
            "4000000000000042",
            {"eco_mode": 2.0, "position_lights": 0.0, "front_fog": 0.0, "rear_fog": 0.0, "blinker_lamps": 2.0},
        ),
    ],
)
def test_the_frames_of_the_renault_table(can_id, raw_frame, expected):
    defs = read_definitions(DEFINITIONS)
    data = bytes.fromhex(raw_frame)
    read_back = {b.name: b.formula(byte_variables(data[: b.nbytes])) for b in defs.broadcast_for(can_id)}
    assert read_back == pytest.approx(expected)


def test_the_statuses_of_the_signals_of_the_renault_table():
    defs = read_definitions(DEFINITIONS)
    statuses = defs.statuses()
    new_names = [b for b in defs.broadcast if b.name in RENAULT_LIST]
    assert len(new_names) == len(RENAULT_LIST) == 62
    assert {b.name for b in new_names if b.name not in statuses} == RENAULT_TRUSTED
    assert {b.name for b in new_names if statuses.get(b.name) == "unseen"} == RENAULT_UNSEEN
    assert {b.name for b in new_names if statuses.get(b.name) == "unverified"} == RENAULT_DOUBTFUL
    assert len(RENAULT_TRUSTED) + len(RENAULT_UNSEEN) + len(RENAULT_DOUBTFUL) == 62
    # A field past the frame length seen on the car would never decode (only a "truncated" event).
    lengths = {0x090: 5, 0x186: 7, 0x18A: 6, 0x1B0: 4, 0x41D: 3, 0x4AC: 5, 0x653: 4, 0x65C: 3}
    assert all(b.nbytes <= lengths.get(b.can_id, 8) for b in new_names)


# Trusted: the car fills the field with values that fit the list.
RENAULT_TRUSTED = frozenset(
    [
        "abs_active",
        "ac_pressure",
        "alternator_current",
        "alternator_load",
        "aux_power_w",
        "battery_current",
        "battery_soc",
        "belt_driver",
        "belt_passenger",
        "blinker_command",
        "blinker_lamps",
        "brake_vacuum_kpa",
        "driver_door",
        "engine_air_temp",
        "engine_status",
        "friction_torque",
        "idle_target",
        "kickdown",
        "powertrain_setpoint",
        "requested_torque",
        "shift_indicator",
        "steering_rate",
        "trip_avg_speed",
        "alternator_setpoint",
        "battery_bcm",
        "clutch_full",
        "clutch_touch",
        "handbrake",
        "low_beam",
        "neutral",
        "oil_drain_km",
        "position_lights",
        "reverse_gear",
        "speed_displayed",
        "steering_angle",
        "vehicle_state",
        "wheel_fl",
        "wheel_fr",
        "wheel_rl",
        "wheel_rr",
    ]
)

# Never seen taking two valid values: the dashboard lifts the status once a session shows it.
RENAULT_UNSEEN = frozenset(
    [
        "ac_compressor",
        "ac_request",
        "driver_door_locked",
        "engine_fan",
        "front_defrost",
        "front_fog",
        "hood",
        "high_beam",
        "locked_outside",
        "passenger_door",
        "rear_defrost",
        "rear_fog",
        "rear_left_door",
        "rear_right_door",
        "tailgate",
        "washer",
    ]
)

# Label or value range in doubt: checked by hand.
RENAULT_DOUBTFUL = frozenset(["eco_accel", "eco_fluency", "eco_gear", "eco_meter", "fuel_level_l", "fuel_low"])

RENAULT_LIST = frozenset(
    [
        "steering_angle",
        "steering_rate",
        "brake_vacuum_kpa",
        "requested_torque",
        "friction_torque",
        "powertrain_setpoint",
        "kickdown",
        "aux_power_w",
        "alternator_setpoint",
        "battery_current",
        "ac_pressure",
        "engine_status",
        "speed_displayed",
        "abs_active",
        "wheel_fl",
        "wheel_fr",
        "wheel_rl",
        "wheel_rr",
        "vehicle_state",
        "blinker_command",
        "driver_door",
        "alternator_current",
        "battery_bcm",
        "battery_soc",
        "fuel_low",
        "handbrake",
        "reverse_gear",
        "neutral",
        "clutch_full",
        "clutch_touch",
        "low_beam",
        "idle_target",
        "oil_drain_km",
        "trip_avg_speed",
        "eco_accel",
        "eco_fluency",
        "eco_gear",
        "eco_meter",
        "belt_driver",
        "belt_passenger",
        "engine_air_temp",
        "alternator_load",
        "shift_indicator",
        "fuel_level_l",
        "passenger_door",
        "rear_left_door",
        "rear_right_door",
        "tailgate",
        "hood",
        "locked_outside",
        "driver_door_locked",
        "high_beam",
        "rear_defrost",
        "front_defrost",
        "ac_request",
        "washer",
        "front_fog",
        "rear_fog",
        "position_lights",
        "blinker_lamps",
        "ac_compressor",
        "engine_fan",
    ]
)


def test_min_period_of_a_broadcast_signal():
    assert read_definitions(DEFINITIONS).broadcast_for(0x354)[0].min_period == 0.035
    with pytest.raises(DefinitionError, match="min_period"):
        parse_definitions(
            f"{BROADCAST_BASE}broadcast:\n  - {{name: b, can_id: 0x100, bytes: 1, formula: A, min_period: -1}}\n"
        )


@pytest.mark.parametrize(
    ("did", "name", "byte_values", "expected"),
    [
        (0x2806, "fuel_qty_mg", "02BC", 7.0),
        (0x2401, "boost_mbar", "03F2", 1010.0),
        (0x2402, "boost_sp_hpa", "0406", 1030.0),
        (0x240B, "map_mbar", "03F2", 1010.0),
        (0x242C, "soot_g", "04D2", 12.34),
        (0x2481, "regen_ok", "07", 7.0),
    ],
)
def test_the_ddt_identifiers(did, name, byte_values, expected):
    signal = read_definitions(DEFINITIONS).signal_for(UDS_READ_DID, did)
    assert signal.name == name
    assert signal.formula(byte_variables(bytes.fromhex(byte_values))) == pytest.approx(expected)


def test_power_computed_from_torque_and_engine_speed():
    derived = {d.name: d for d in read_definitions(DEFINITIONS).derived}
    assert derived["power_kw"].unit == "kW"
    # 220 Nm at 1750 rpm: rated maximum torque of the K9K 90 hp, 40 kW; negative under engine braking.
    assert derived["power_kw"].formula({"torque_can": 220.0, "rpm_can": 1750.0}) == pytest.approx(40.32, abs=0.01)
    assert derived["power_kw"].formula({"torque_can": -20.0, "rpm_can": 2000.0}) == pytest.approx(-4.19, abs=0.01)


def test_consumption_computed_from_the_injected_quantity():
    derived = {d.name: d for d in read_definitions(DEFINITIONS).derived}
    values = {"fuel_qty_mg": 7.0, "rpm_can": 800.0, "speed_can": 50.0}
    assert derived["fuel_inj_lh"].formula(values) == pytest.approx(0.8096, abs=1e-3)
    assert derived["fuel_inj_l100"].formula(values) == pytest.approx(1.619, abs=1e-3)
    assert derived["fuel_inj_lh"].triggers == {"fuel_qty_mg"} and derived["power_kw"].triggers == {
        "torque_can",
        "rpm_can",
    }


# Readings of PID 0x04 on the car (its raw byte) with the engine speed, torque and friction torque the bus carried then:
# drawn at random in each engine speed range, among trips that did not serve to fit the curve.
LOAD_READINGS = [
    (901.5, 4.5, 32.5, 73),
    (902.0, 5.5, 30.0, 70),
    (901.0, 4.0, 28.5, 64),
    (985.0, -8.5, 39.5, 63),
    (1070.5, 41.0, 32.0, 132),
    (1237.0, 49.0, 31.0, 116),
    (1053.5, 3.5, 38.5, 76),
    (1114.5, -3.5, 31.0, 47),
    (1286.0, 24.5, 53.0, 109),
    (1339.0, 122.5, 35.5, 208),
    (1439.5, 47.5, 28.0, 88),
    (1413.5, 35.5, 25.0, 75),
    (1509.0, -27.5, 27.5, 4),
    (1610.5, -5.0, 27.5, 26),
    (1672.0, 70.0, 26.5, 105),
    (1725.5, 7.5, 32.0, 42),
    (1840.0, -37.5, 37.5, 9),
    (1826.0, 28.0, 27.0, 58),
    (1962.5, 46.0, 50.5, 101),
    (1868.0, 4.5, 26.0, 33),
    (2044.0, 21.5, 33.5, 58),
    (2004.5, -28.0, 28.5, 0),
    (2007.5, -32.5, 32.5, 0),
    (2035.0, 119.5, 30.0, 158),
    (2667.5, 82.0, 29.0, 118),
    (2664.5, 101.5, 29.0, 139),
    (2664.0, 91.0, 29.0, 128),
    (3117.0, 192.0, 32.0, 255),
    (3508.5, 72.5, 34.5, 140),
    (4207.0, 144.5, 40.5, 255),
]


def test_the_computed_load_against_the_readings_of_the_engine_computer():
    defs = read_definitions(DEFINITIONS)
    load = next(d for d in defs.derived if d.name == "load_can")
    pid = next(s for s in defs.signals if s.name == "load")
    assert load.triggers == {"torque_can", "friction_torque"} and not pid.poll
    gaps = []
    for rpm, torque, friction, raw in LOAD_READINGS:
        value = load.formula({"rpm_can": rpm, "torque_can": torque, "friction_torque": friction})
        gaps.append(abs(value - pid.formula(byte_variables(bytes([raw])))))
    # points of load: wider for a moment when the torque changes fast, the frames and the answer not being simultaneous
    assert median(gaps) < 0.5 and max(gaps) < 4


def test_the_computed_load_is_bounded_and_zero_with_the_engine_off():
    load = next(d for d in read_definitions(DEFINITIONS).derived if d.name == "load_can").formula
    assert load({"rpm_can": 0.0, "torque_can": -18.5, "friction_torque": 18.5}) == 0
    assert load({"rpm_can": 2000.0, "torque_can": -60.0, "friction_torque": 30.0}) == 0
    assert load({"rpm_can": 2000.0, "torque_can": 300.0, "friction_torque": 30.0}) == 100


def test_the_total_rate_stays_under_the_limit_of_the_poller():
    defs = read_definitions(DEFINITIONS)
    assert sum(1 / s.period for s in defs.polled) < 1 / defs.min_interval


def test_driving_signals_are_recorded_twenty_times_a_second():
    """Recorded just under 50 ms apart, 40 ms for the 25 Hz frames (0x352, 0x354)."""
    periods = {b.name: b.min_period for b in read_definitions(DEFINITIONS).broadcast}
    driving = ["rpm_can", "torque_can", "friction_torque", "requested_torque", "pedal_pct", "powertrain_setpoint"]
    driving += ["lat_g", "long_g", "yaw_rate", "steering_angle", "steering_rate", "battery_current", "speed_displayed"]
    assert {periods[name] for name in driving} == {0.045}
    assert periods["brake_pressure"] == periods["speed_can"] == 0.035


def test_the_odometer_and_the_minute_counter_read_from_a_real_capture(defs):
    def decoded(can_id, name, data):
        signal = next(b for b in defs.broadcast_for(can_id) if b.name == name)
        return signal.formula(byte_variables(bytes.fromhex(data)))

    assert decoded(0x5D7, "odometer", "00000BA6BE800000") == pytest.approx(122173.20)
    assert decoded(0x350, "vehicle_minutes", "C753AE5014989485") == 5_484_112
