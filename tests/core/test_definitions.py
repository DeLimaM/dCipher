from pathlib import Path

import pytest

from dcipher.core.definitions import UDS_READ_DID, DefinitionError, load, parse
from dcipher.core.formula import byte_variables

SIG_A = "{name: a, obd_pid: 0x0C, bytes: 1, formula: A}"
BASE = """
version: "t1"
ecu: {tx_id: 0x7E0, rx_id: 0x7E8}
"""


def test_project_definitions(defs):
    assert defs.tx_id == 0x7E0 and defs.rx_id == 0x7E8 and defs.padding == 0x55
    names = {s.name for s in defs.signals}
    assert {"rpm", "speed", "map_kpa", "baro_kpa", "fuel_rate", "coolant"} <= names
    assert {d.name for d in defs.derived} == {
        "boost_kpa",
        "boost_rel_bar",
        "boost_sp_rel_bar",
        "fuel_l100",
        "fuel_inj_lh",
        "fuel_inj_l100",
        "power_kw",
    }
    rpm = defs.signal_for(0x01, 0x0C)
    assert rpm is not None and rpm.request == b"\x01\x0c"
    assert len(defs.sha256) == 64


def test_uds_signal_and_defaults():
    d = parse(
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
    ],
)
def test_invalid(body, message):
    with pytest.raises(DefinitionError, match=message):
        parse(body)


def test_definitions_reelles_lisent_le_maximum_de_pression_collecteur():
    """0x4F octet D × 10 kPa : sert à valider l'échelle du PID 0x0B."""
    defs = load(Path(__file__).resolve().parents[2] / "definitions.yaml")
    signal = next(s for s in defs.signals if s.name == "map_max_kpa")
    assert signal.ident == 0x4F
    assert signal.nbytes == 4
    assert signal.formula(byte_variables(bytes([0, 0, 0, 255]))) == 2550


REELLES = Path(__file__).resolve().parents[2] / "definitions.yaml"


def test_echelle_reelle_de_la_pression_collecteur():
    signal = next(s for s in load(REELLES).signals if s.name == "map_kpa")
    assert signal.formula(byte_variables(bytes([0x0A]))) == 100
    assert signal.formula(byte_variables(bytes([0x10]))) == 160


@pytest.mark.parametrize(("trame", "attendu"), [("0000000000000041", 1), ("0000000000000042", 2)])
def test_mode_eco_lu_comme_sur_la_voiture(trame, attendu):
    defs = load(REELLES)
    eco = defs.broadcast_for(0x5DE)[0]
    assert eco.name == "eco_mode"
    assert eco.formula(byte_variables(bytes.fromhex(trame))) == attendu


BROADCAST_BASE = """
version: "1"
ecu: {tx_id: 0x7E0, rx_id: 0x7E8}
signals:
  - {name: a, obd_pid: 0x0C, bytes: 1, formula: A}
"""


@pytest.mark.parametrize(
    ("ligne", "message"),
    [
        ("{name: 1x, can_id: 0x100, bytes: 1, formula: A}", "name"),
        ("{name: b, can_id: 0x800, bytes: 1, formula: A}", "can_id"),
        ("{name: b, can_id: 0x7E8, bytes: 1, formula: A}", "reserved"),
        ("{name: b, can_id: 0x100, bytes: 1, formula: B}", "outside the"),
        ("{name: a, can_id: 0x100, bytes: 1, formula: A}", "duplicate"),
    ],
)
def test_trames_diffusees_invalides(ligne, message):
    with pytest.raises(DefinitionError, match=message):
        parse(f"{BROADCAST_BASE}broadcast:\n  - {ligne}\n")


def test_plusieurs_valeurs_par_trame_et_identifiant_inconnu():
    defs = parse(
        f"{BROADCAST_BASE}broadcast:\n"
        "  - {name: b, can_id: 0x100, bytes: 1, formula: A}\n"
        "  - {name: c, can_id: 0x100, bytes: 2, formula: B}\n"
    )
    assert [b.name for b in defs.broadcast_for(0x100)] == ["b", "c"]
    assert defs.broadcast_for(0x101) == ()


def test_derive_peut_lire_une_trame_diffusee():
    defs = parse(
        f"{BROADCAST_BASE}derived:\n  - {{name: d, formula: b * 2}}\n"
        "broadcast:\n  - {name: b, can_id: 0x100, bytes: 1, formula: A}\n"
    )
    assert defs.derived[0].formula({"b": 3.0}) == 6.0


def test_nom_partage_entre_derive_et_trame_diffusee_refuse():
    with pytest.raises(DefinitionError, match="duplicate"):
        parse(
            f"{BROADCAST_BASE}derived:\n  - {{name: b, formula: a}}\n"
            "broadcast:\n  - {name: b, can_id: 0x100, bytes: 1, formula: A}\n"
        )


@pytest.mark.parametrize(
    ("can_id", "trame", "attendu"),
    [
        (0x646, "00410A2881562AA0", {"trip_l100": 6.5, "trip_km": 520.0, "trip_fuel_l": 34.2}),  # écran de bord
        (0x186, "00002F9320FA22", {"pedal_pct": 100.0, "rpm_can": 0.0, "torque_can": -19.5}),
        (0x186, "00002F93200022", {"pedal_pct": 0.0, "rpm_can": 0.0, "torque_can": -19.5}),
        (0x66A, "05FE006363C00000", {"fuel_counter": 99.0}),
        # 12E en virage à droite, puis en freinage : latéral, longitudinal et lacet du capteur de l'ESP
        (0x12E, "B67F9B6A60FFFF00", {"lat_g": -101 * 0.00444, "long_g": -17 * 0.00474, "yaw_rate": -346 * 0.1119}),
        (0x12E, "8A80088100FFFF00", {"lat_g": 8 * 0.00444, "long_g": -61 * 0.00474, "yaw_rate": 16 * 0.1119}),
        (0x352, "5D00003D", {"brake_pressure": 61.0}),
        (0x350, "C753AE5014989485", {"brake_switch": 0.0, "vehicle_minutes": 5_484_112.0}),
        (0x350, "C753AE5314C89485", {"brake_switch": 1.0, "vehicle_minutes": 5_484_115.0}),
    ],
)
def test_trames_diffusees_comparees_a_la_voiture(can_id, trame, attendu):
    defs = load(REELLES)
    data = bytes.fromhex(trame)
    lu = {b.name: b.formula(byte_variables(data[: b.nbytes])) for b in defs.broadcast_for(can_id)}
    assert lu == pytest.approx(attendu)


def test_min_period_de_broadcast():
    assert load(REELLES).broadcast_for(0x354)[0].min_period == 0.2
    with pytest.raises(DefinitionError, match="min_period"):
        parse(f"{BROADCAST_BASE}broadcast:\n  - {{name: b, can_id: 0x100, bytes: 1, formula: A, min_period: -1}}\n")


@pytest.mark.parametrize(
    ("did", "nom", "octets", "attendu"),
    [
        (0x2806, "fuel_qty_mg", "02BC", 7.0),
        (0x2401, "boost_mbar", "03F2", 1010.0),
        (0x2402, "boost_sp_hpa", "0406", 1030.0),
        (0x2004, "torque_nm", "3400", 16.0),
        (0x240B, "map_mbar", "03F2", 1010.0),
        (0x2002, "rpm_ddt", "0C80", 800.0),
        (0x2007, "oil_temp", "0DC0", 79.0),
        (0x242C, "soot_g", "04D2", 12.34),
        (0x2481, "regen_ok", "07", 7.0),
    ],
)
def test_identifiants_ddt(did, nom, octets, attendu):
    signal = load(REELLES).signal_for(UDS_READ_DID, did)
    assert signal.name == nom
    assert signal.formula(byte_variables(bytes.fromhex(octets))) == pytest.approx(attendu)


def test_puissance_calculee_depuis_le_couple_et_le_regime():
    derive = {d.name: d for d in load(REELLES).derived}
    assert derive["power_kw"].unit == "kW"
    # 220 Nm à 1750 tr/min : couple maximal annoncé du K9K 90 ch, 40 kW ; négative en frein moteur.
    assert derive["power_kw"].formula({"torque_can": 220.0, "rpm_can": 1750.0}) == pytest.approx(40.32, abs=0.01)
    assert derive["power_kw"].formula({"torque_can": -20.0, "rpm_can": 2000.0}) == pytest.approx(-4.19, abs=0.01)


def test_consommation_calculee_depuis_la_quantite_injectee():
    derive = {d.name: d for d in load(REELLES).derived}
    valeurs = {"fuel_qty_mg": 7.0, "rpm": 800.0, "speed": 50.0}
    assert derive["fuel_inj_lh"].formula(valeurs) == pytest.approx(0.8096, abs=1e-3)
    assert derive["fuel_inj_l100"].formula(valeurs) == pytest.approx(1.619, abs=1e-3)


def test_cadence_totale_sous_la_limite_du_poller():
    defs = load(REELLES)
    absents = {"fuel_rate", "fuel_level"}  # non annoncés par la voiture
    assert sum(1 / s.period for s in defs.signals if s.name not in absents) < 1 / defs.min_interval
