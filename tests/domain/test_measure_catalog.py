"""The measures the pages show, and the signals each one is read from."""

import pytest
from dashdata import T0, measures, table

from dcipher.domain.analysis.fuel import L100_SIGNAL, QTY_SIGNAL, RATE_SIGNAL
from dcipher.domain.analysis.measure_catalog import MEASURE_BY_ID
from dcipher.domain.analysis.measures import MeasureSource
from dcipher.domain.analysis.series import TripSeries
from dcipher.domain.signals.decoder import Decoder


def columns(curve):
    """The times and the values of a curve, as lists."""
    times, values = curve
    return list(times), list(values)


def test_the_injected_quantity_of_the_engine_computer_first_then_the_counter():
    """Trips that polled the ECU keep its reading, sample by sample; the others get the counter's."""
    assert [src["s"] for src in measures.MEASURE_BY_ID["fuel_qty"]["sources"]] == ["fuel_qty_mg", QTY_SIGNAL]


def test_consumption_and_flow_come_from_the_counter_first():
    assert measures.MEASURE_BY_ID["fuel_l100"]["sources"][0]["s"] == L100_SIGNAL
    assert measures.MEASURE_BY_ID["fuel_lh"]["sources"][0]["s"] == RATE_SIGNAL


def test_every_signal_has_its_place_in_the_interface(defs):
    every = {x.name for x in (*defs.signals, *defs.derived, *defs.broadcast)}
    sources = {src["s"] for m in measures.MEASURES for src in m["sources"]}
    assert every - sources - measures.DIAGNOSTIC_ONLY == set()
    computed = {signal.name for signal in measures.COMPUTED_SIGNALS}
    assert every >= measures.DIAGNOSTIC_ONLY and (sources - computed) <= every


def test_every_measure_has_a_known_type_and_a_valid_scale():
    types = {"speed", "rpm", "power", "pedal", "pressure", "fuel", "temperature", "neutral"}
    identifiers = [m["id"] for m in measures.MEASURES]
    assert len(identifiers) == len(set(identifiers))
    for measure in measures.MEASURES:
        assert measure["type"] in types, measure["id"]
        if "range" in measure:
            assert measure["range"][0] < measure["range"][1], measure["id"]
    assert not hasattr(measures, "PANELS") and not hasattr(measures, "COCKPIT")


def test_the_status_of_the_signals_seen_on_the_road(defs):
    statuses = defs.statuses()
    assert statuses["soot_g"] == "unverified" and statuses["regen_ok"] == "unverified"
    valid_ones = ("fuel_qty_mg", "fuel_inj_lh", "torque_nm", "boost_mbar", "fuel_counter", "speed", "lat_g", "long_g")
    for valid in (*valid_ones, "brake_pressure"):  # brake pressure: follows the pedal, labelled test at standstill
        assert valid not in statuses


def test_no_oil_temperature_shown_or_polled(defs):
    """DID 2007 and PID 0x5C both follow the coolant: neither polled nor shown."""
    assert "oil" not in measures.MEASURE_BY_ID
    assert not {"oil_pid", "oil_temp"} & measures.DIAGNOSTIC_ONLY
    assert not {s.ident for s in defs.signals} & {0x5C, 0x2007}
    sources = {s["s"] for m in measures.MEASURES for s in m["sources"]}
    assert not sources & {"oil_pid", "oil_temp"}


def test_accelerations_and_brake():
    assert {"lat_g", "long_g"} <= set(measures.MEASURE_BY_ID)
    brake = measures.MEASURE_BY_ID["brake"]
    # Assumed scale: the raw value divided by two, capped at 100 %.
    assert brake["type"] == "pedal" and brake["unit"] == "%" and brake["cap"] == 100
    assert brake["sources"] == [{"s": "brake_pressure", "k": 0.5, "rest": 1}] and "assumed" in brake["title"]
    measure = MEASURE_BY_ID["brake"]
    assert measure.scaled(measure.sources[0], 80.0) == 40.0
    assert measure.scaled(measure.sources[0], 254.0) == 100
    assert MEASURE_BY_ID["rpm"].scaled(MeasureSource("rpm"), 900.0) == 900.0
    assert {"brake_switch", "yaw_rate"} <= {src["s"] for m in measures.MEASURES for src in m["sources"]}


def test_the_clutch_is_read_from_the_floor_switch():
    clutch = MEASURE_BY_ID["clutch"]
    source = clutch.sources[0]
    assert source.signal == "clutch_full" and "floor switch" in clutch.title and clutch.group == "Pedals"
    assert clutch.scaled(source, 1.0) == 0.0 and clutch.scaled(source, 2.0) == 100.0
    # 3 = invalid on a Renault switch: the sample is skipped, as if not received.
    series = {"clutch_full": ([T0, T0 + 4, T0 + 5, T0 + 10], [1.0, 3.0, 2.0, 1.0])}
    assert columns(TripSeries(series).of_source(source)) == ([T0, T0 + 5, T0 + 10], [1.0, 2.0, 1.0])
    line = table(TripSeries(series, frozenset({"clutch_full"})), T0, T0 + 20)["clutch"]
    assert line["min"] == 0.0 and line["max"] == 100.0 and line["mean"] == pytest.approx(25.0)
    assert line["stddev"] == pytest.approx(43.30, abs=0.01)
    assert TripSeries({"clutch_full": ([T0], [3.0])}).source_of(clutch) is None
    # Without invalid value, the series is the same object: nothing is copied.
    clean = {"clutch_full": ([T0], [2.0])}
    assert TripSeries(clean).of_source(source) is clean["clutch_full"]


def test_the_computed_load_comes_before_that_of_the_engine_computer():
    """Computed from the bus first; the PID for trips without those frames."""
    load = MEASURE_BY_ID["load"]
    read_value, computed = ([T0], [30.0]), ([T0], [31.0])
    assert TripSeries({"load": read_value, "load_can": computed}).source_of(load) == MeasureSource("load_can")
    assert TripSeries({"load": read_value}).source_of(load) == MeasureSource("load")


def test_invalid_tank_and_eco_score_values_are_skipped():
    """127 L and the codes above 100 % are skipped, in the statistics as on the page; 100 % is a score."""
    skipped = {"fuel_tank": ("fuel_level_l", (127,))} | {
        ident: (ident, (125, 126, 127)) for ident in ("eco_meter", "eco_accel", "eco_fluency", "eco_gear")
    }
    for ident, (signal, codes) in skipped.items():
        assert MEASURE_BY_ID[ident].sources == (MeasureSource(signal, skip=codes),)
        values = [*map(float, codes), 49.0, 100.0]
        series = TripSeries({signal: ([T0 + i for i in range(len(values))], values)}, frozenset({signal}))
        row = table(series, T0, T0 + 10)[ident]
        assert (row["min"], row["max"]) == (49.0, 100.0)


def test_the_coolant_skips_the_0xff_byte_of_frame_5da():
    """0x5DA sends 0xFF (215 °C) at key-on and now and then: skipped, in the statistics as on the page."""
    source = MEASURE_BY_ID["coolant"].sources[0]  # the broadcast frame first: refreshed more often than the PID
    series = {"coolant_can": ([T0, T0 + 1, T0 + 5, T0 + 6], [215.0, 50.0, 215.0, 51.0])}
    assert columns(TripSeries(series).of_source(source)) == ([T0 + 1, T0 + 6], [50.0, 51.0])
    line = table(TripSeries(series, frozenset({"coolant_can"})), T0, T0 + 10)["coolant"]
    assert line["max"] == 51.0 and line["min"] == 50.0


def test_duplicates_come_second_and_measures_are_in_groups():
    assert measures.MEASURE_BY_ID["speed"]["sources"][-1] == {"s": "speed_displayed"}
    assert measures.MEASURE_BY_ID["battery"]["sources"][-1] == {"s": "battery"}
    # The broadcast frame first wherever a PID gives the same quantity.
    for measure, raw_frame in [
        ("speed", "speed_can"),
        ("rpm", "rpm_can"),
        ("torque", "torque_can"),
        ("coolant", "coolant_can"),
        ("ambient", "ambient_can"),
        ("battery", "battery_bcm"),
    ]:
        assert measures.MEASURE_BY_ID[measure]["sources"][0]["s"] == raw_frame
    # Every measure has a section, in the order of `GROUPS`; the States section holds the states only.
    groups = [m["group"] for m in measures.MEASURES]
    assert list(dict.fromkeys(groups)) == list(measures.GROUPS)
    assert groups[:4] == ["Driving"] * 4 and measures.MEASURES[0]["id"] == "speed"
    for measure in measures.MEASURES:
        assert (measure["group"] == "States") == bool(measure.get("state")), measure["id"]
        if measure.get("state"):
            assert measure["labels"] and set(measure.get("on", [])) <= set(measure["labels"]), measure["id"]
            # A value without a label (3 = invalid on a switch) is shown as unknown.
            assert measure["sources"][0]["valid"] == tuple(measure["labels"]), measure["id"]
        else:
            assert "labels" not in measure, measure["id"]
    assert measures.MEASURE_BY_ID["eco"]["labels"] == {1: "Eco", 2: "Normal"}
    assert measures.MEASURE_BY_ID["brake_vacuum"]["sources"] == [{"s": "brake_vacuum_kpa", "k": 0.01}]


def test_invalid_ac_and_mean_speed_values_are_skipped(defs):
    """All the bits set: what the definitions make of those frames is skipped, in the statistics as on the page."""
    frames = {"ac_pressure": (0x1F6, "00B041FF00FFFFFE"), "trip_avg_speed": (0x646, "000000000000FFF0")}
    for ident, (can_id, data) in frames.items():
        samples, _ = Decoder(defs).decode_broadcast(T0, can_id, bytes.fromhex(data))
        invalid = next(sample.value for sample in samples if sample.signal == ident)
        series = TripSeries({ident: ([T0, T0 + 1, T0 + 5], [4.5, invalid, 5.0])}, frozenset({ident}))
        row = table(series, T0, T0 + 10)[ident]
        assert (row["min"], row["max"]) == (4.5, 5.0), ident


def test_no_yaw_when_stopped(defs):
    """12E as the car sends it when stopped."""
    samples, _ = Decoder(defs).decode_broadcast(T0, 0x12E, bytes.fromhex("C180027FE0FFFF00"))
    yaw = next(sample.value for sample in samples if sample.signal == "yaw_rate")
    measure = MEASURE_BY_ID["yaw_rate"]
    assert measure.scaled(measure.sources[0], yaw) == pytest.approx(0.0, abs=1e-9)


def test_22bd_is_no_longer_polled(defs):
    assert "eco_request" not in {s.name for s in defs.signals}


def test_the_flow_of_the_counter_in_litres_per_hour():
    source = next(s for s in measures.MEASURE_BY_ID["fuel_lh"]["sources"] if s["s"] == RATE_SIGNAL)
    assert source["k"] == pytest.approx(0.288)


def test_a_measure_takes_its_first_source_present():
    measure = MEASURE_BY_ID["boost"]
    assert TripSeries({"boost_kpa": ([1.0], [50.0])}).source_of(measure).signal == "boost_kpa"
    assert (
        TripSeries({"boost_kpa": ([1.0], [50.0]), "boost_rel_bar": ([1.0], [0.5])}).source_of(measure).signal
        == "boost_rel_bar"
    )
    assert TripSeries({"boost_rel_bar": ([], [])}).source_of(measure) is None


def test_the_boost_pressure_shown_is_relative(defs):
    for measure in ("boost", "boost_sp"):
        for source in measures.MEASURE_BY_ID[measure]["sources"]:
            assert source["s"] in {"boost_rel_bar", "boost_sp_rel_bar", "boost_kpa"}
    derived_signals = {d.name: d.formula for d in defs.derived}
    assert derived_signals["boost_rel_bar"]({"boost_mbar": 2365.0, "baro_kpa": 99.0}) == pytest.approx(1.375)
    assert derived_signals["boost_sp_rel_bar"]({"boost_sp_hpa": 990.0, "baro_kpa": 99.0}) == pytest.approx(0.0)


def test_one_unit_per_type_of_measure():
    units: dict[str, set[str]] = {}
    for measure in measures.MEASURES:
        units.setdefault(measure["type"], set()).add(measure["unit"])
    assert units["pressure"] == {"bar"} and units["temperature"] == {"°C"} and units["pedal"] == {"%"}


def test_power_in_horsepower():
    measure = measures.MEASURE_BY_ID["power"]
    assert measure["unit"] == "hp" and measure["sources"] == [{"s": "power_kw", "k": measures.KW_TO_METRIC_HP}]
    assert 66 * measure["sources"][0]["k"] == pytest.approx(90, abs=0.5)  # engine data sheet: 66 kW, 90 hp
    assert measures.MEASURE_BY_ID["torque"]["ref"] == "requested_torque"  # shown on its bar and on its track


def test_a_pid_that_repeats_a_frame_is_neither_polled_nor_shown(defs):
    """Engine speed, speed, torque, coolant, ambient, pedal: the bus carries them, more often than a poll."""
    sources = {src["s"] for m in measures.MEASURES for src in m["sources"]}
    removed = {"rpm", "speed", "torque_nm", "rpm_ddt", "coolant", "ambient_temp", "pedal", "fuel_level"}
    assert not removed & sources and not removed & measures.DIAGNOSTIC_ONLY
    assert not removed & {s.name for s in defs.signals}


def test_the_setpoints_of_the_measures():
    """A setpoint shares the unit of its measure and is not a state."""
    setpoints = {m["id"]: m["ref"] for m in measures.MEASURES if "ref" in m}
    assert setpoints == {"torque": "requested_torque", "boost": "boost_sp", "battery": "alternator_setpoint"}
    for ident, setpoint in setpoints.items():
        target = measures.MEASURE_BY_ID[setpoint]
        assert target["unit"] == measures.MEASURE_BY_ID[ident]["unit"] and not target.get("state"), ident


def test_counters_are_shown_by_their_change():
    """The counters of the car are shown by their change over the trip."""
    counters = {m["id"] for m in measures.MEASURES if m.get("counter")}
    assert {"odometer", "trip_km", "trip_fuel", "fuel_tank", "oil_drain"} <= counters and "soot" not in counters


def test_broadcast_frames_come_before_the_pid_and_continuous_measures_are_smoothed():
    """Speed, engine speed and torque: the broadcast frame (20-25 Hz) before the polled PID (2 Hz or less)."""
    first_sources = {m["id"]: m["sources"][0]["s"] for m in measures.MEASURES}
    assert (
        first_sources["speed"] == "speed_can"
        and first_sources["rpm"] == "rpm_can"
        and first_sources["torque"] == "torque_can"
    )
    smoothed = {m["id"] for m in measures.MEASURES if m.get("smooth")}
    assert smoothed == {"speed", "rpm", "power", "torque", "boost", "boost_sp", "lat_g", "long_g"}
    for measure in measures.MEASURES:
        if measure.get("smooth"):
            assert not measure.get("state") and not any("valid" in s or "skip" in s for s in measure["sources"])


def test_only_what_adds_up_is_shown_by_its_change_over_the_trip():
    assert {measure.id for measure in MEASURE_BY_ID.values() if measure.counter} == {
        "fuel_tank",
        "odometer",
        "oil_drain",
        "trip_fuel",
        "trip_km",
    }
