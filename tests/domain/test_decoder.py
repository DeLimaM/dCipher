import pytest

from dcipher.domain.signals.decoder import Decoder
from dcipher.infrastructure.definitions.definitions_parser import DefinitionsParser


def kinds(events):
    return [e.kind for e in events]


def test_supported_pids():
    assert Decoder.supported_pids(0x00, bytes.fromhex("BE1FA813")) == [
        0x01,
        0x03,
        0x04,
        0x05,
        0x06,
        0x07,
        0x0C,
        0x0D,
        0x0E,
        0x0F,
        0x10,
        0x11,
        0x13,
        0x15,
        0x1C,
        0x1F,
        0x20,
    ]


def test_format_dtc():
    assert Decoder.fault_code(0x01, 0x23) == "P0123"
    assert Decoder.fault_code(0xC1, 0x55) == "U0155"
    assert Decoder.fault_code(0x4A, 0x01) == "C0A01"


def test_mode01_single_and_derived(defs):
    dec = Decoder(defs)
    samples, events = dec.decode(1.0, bytes([0x41, 0x0F, 63]))
    assert [(s.signal, s.value) for s in samples] == [("intake_temp", 23.0)]
    assert events == []
    dec.decode(1.1, bytes([0x41, 0x33, 100]))
    samples, _ = dec.decode(1.2, bytes([0x41, 0x0B, 18]))
    assert ("boost_kpa", 80.0) in [(s.signal, s.value) for s in samples]
    # consumption: 6 L/h at 60 km/h (broadcast 0x354) → 10 L/100 km
    dec.decode_broadcast(1.3, 0x354, (6000).to_bytes(2, "big"))
    samples, _ = dec.decode(1.4, bytes([0x41, 0x5E, 0x00, 120]))
    assert dict((s.signal, s.value) for s in samples)["fuel_l100"] == pytest.approx(10.0)


def test_derive_recalcule_seulement_a_l_arrivee_de_son_declencheur(defs):
    """`trigger`: the calculated flow follows the polled quantity, not each 20 Hz engine speed frame."""
    dec = Decoder(defs)
    rpm = lambda v: (v * 8).to_bytes(2, "big") + bytes(6)  # noqa: E731
    dec.decode_broadcast(1.0, 0x186, rpm(2000))
    samples, _ = dec.decode(1.1, bytes([0x62, 0x28, 0x06, 0x03, 0xE8]))  # 10 mg/stroke
    assert dict((s.signal, s.value) for s in samples)["fuel_inj_lh"] == pytest.approx(10 * 2000 * 120 / 1e6 / 0.83)
    samples, _ = dec.decode_broadcast(1.2, 0x186, rpm(3000))
    assert [s.signal for s in samples] == ["rpm_can", "power_kw"]  # torque 0 too: power from the same frame


def test_mode01_multi_pid(defs):
    samples, events = Decoder(defs).decode(2.0, bytes.fromhex("410B120F3F0480".replace(" ", "")))
    assert {s.signal: s.value for s in samples} == {"map_kpa": 180.0, "intake_temp": 23.0, "load": 128 * 100 / 255}
    assert events == []


def test_mode01_bitmap_unknown_truncated(defs):
    dec = Decoder(defs)
    _, events = dec.decode(0, bytes.fromhex("4100BE1FA813"))
    assert events[0].kind == "supported_pids" and events[0].detail.startswith("00:01,03")
    _, events = dec.decode(0, bytes.fromhex("4100BE1F"))
    assert kinds(events) == ["truncated"]
    _, events = dec.decode(0, bytes.fromhex("41FF01"))
    assert kinds(events) == ["unknown_pid"]
    _, events = dec.decode(0, bytes.fromhex("41100A"))
    assert kinds(events) == ["truncated"]


def test_uds22():
    d = DefinitionsParser().parse("""
version: 1
ecu: {tx_id: 0x7E0, rx_id: 0x7E8}
signals:
  - {name: inj, uds_did: 0x2001, bytes: 2, formula: "(A*256+B)/100"}
  - {name: flag, uds_did: 0x2002, bytes: 1, formula: "A & 1"}
  - {name: div, uds_did: 0x2003, bytes: 1, formula: "1 / A"}
""")
    dec = Decoder(d)
    samples, events = dec.decode(0, bytes.fromhex("62200104B020020F"))
    assert {s.signal: s.value for s in samples} == {"inj": 12.0, "flag": 1.0}
    _, events = dec.decode(0, bytes.fromhex("621234414243"))
    assert kinds(events) == ["unknown_did"]
    _, events = dec.decode(0, bytes.fromhex("62F187") + b"8200000000")
    assert (events[0].kind, events[0].detail) == ("uds_id", "F187=8200000000")
    _, events = dec.decode(0, bytes.fromhex("62F18601"))
    assert events[0].detail == "F186=01"
    _, events = dec.decode(0, bytes.fromhex("622003" + "00"))
    assert kinds(events) == ["formula_error"]
    _, events = dec.decode(0, bytes.fromhex("622001"))
    assert kinds(events) == ["truncated"]


def test_mode09_03_and_others(defs):
    dec = Decoder(defs)
    vin = b"VF1SDRA0123456789"
    _, events = dec.decode(0, bytes([0x49, 0x02, 0x01]) + vin)
    assert (events[0].kind, events[0].detail) == ("vin", vin.decode())
    _, events = dec.decode(0, bytes([0x49, 0x0A, 0x01]) + b"ECM\0\0")
    assert (events[0].kind, events[0].detail) == ("ecu_name", "ECM")
    _, events = dec.decode(0, bytes([0x49, 0x04, 0x01]) + b"CAL123\0\0")
    assert (events[0].kind, events[0].detail) == ("calid", "CAL123")
    _, events = dec.decode(0, bytes([0x49, 0x08, 0x01, 0x41]))
    assert events[0].kind == "mode09_08"
    _, events = dec.decode(0, bytes([0x49]))
    assert kinds(events) == ["truncated"]
    _, events = dec.decode(0, bytes.fromhex("43020123C155"))
    assert (events[0].kind, events[0].detail) == ("dtc", "P0123,U0155")
    _, events = dec.decode(0, bytes.fromhex("4300"))
    assert events[0].detail == "aucun"
    _, events = dec.decode(0, bytes.fromhex("5902FF"))
    assert kinds(events) == ["uds_dtc"]
    _, events = dec.decode(0, bytes.fromhex("7F2231"))
    assert (events[0].kind, events[0].detail) == ("negative_response", "service=0x22 nrc=0x31")
    assert dec.decode(0, bytes.fromhex("7F2278")) == ([], [])
    _, events = dec.decode(0, bytes.fromhex("5001"))
    assert kinds(events) == ["unknown_response"]
    assert dec.decode(0, b"") == ([], [])


def test_derived_division_by_zero_skipped():
    d = DefinitionsParser().parse("""
version: 1
ecu: {tx_id: 0x7E0, rx_id: 0x7E8}
signals: [{name: a, obd_pid: 0x0D, bytes: 1, formula: A}]
derived: [{name: inv, formula: "1 / a"}]
""")
    samples, _ = Decoder(d).decode(0, bytes([0x41, 0x0D, 0]))
    assert [s.signal for s in samples] == ["a"]


BROADCAST = DefinitionsParser().parse(
    """
version: "1"
ecu: {tx_id: 0x7E0, rx_id: 0x7E8}
signals:
  - {name: a, obd_pid: 0x0C, bytes: 1, formula: A}
broadcast:
  - {name: eco, can_id: 0x5DE, bytes: 8, formula: "H & 3"}
"""
)


def test_trame_diffusee_seulement_au_changement():
    dec = Decoder(BROADCAST)
    eco = bytes.fromhex("0000000000000041")
    normal = bytes.fromhex("0000000000000042")
    assert [(s.ts, s.signal, s.value) for s in dec.decode_broadcast(1.0, 0x5DE, eco)[0]] == [(1.0, "eco", 1.0)]
    assert dec.decode_broadcast(1.1, 0x5DE, eco) == ([], [])
    assert [s.value for s in dec.decode_broadcast(1.2, 0x5DE, normal)[0]] == [2.0]
    assert dec.latest["eco"] == 2.0


def test_derive_calcule_depuis_une_trame_diffusee():
    defs = DefinitionsParser().parse(
        """
version: "t"
ecu: {tx_id: 0x7E0, rx_id: 0x7E8}
broadcast:
  - {name: x, can_id: 0x100, bytes: 1, formula: A}
  - {name: y, can_id: 0x100, bytes: 2, formula: B}
derived: [{name: produit, formula: "x * y"}]
"""
    )
    dec = Decoder(defs)
    premier = dec.decode_broadcast(1.0, 0x100, bytes([3, 4]))[0]
    assert [(s.signal, s.value) for s in premier] == [("x", 3.0), ("y", 4.0), ("produit", 12.0)]
    assert dec.decode_broadcast(1.1, 0x100, bytes([3, 4])) == ([], [])  # nothing new: no derived signal either
    change = dec.decode_broadcast(1.2, 0x100, bytes([5, 4]))[0]
    assert [(s.signal, s.value) for s in change] == [("x", 5.0), ("produit", 20.0)]


def test_trame_diffusee_inconnue_ignoree():
    assert Decoder(BROADCAST).decode_broadcast(1.0, 0x123, b"\x01") == ([], [])


def test_trame_diffusee_trop_courte_signalee_une_fois():
    dec = Decoder(BROADCAST)
    _, events = dec.decode_broadcast(1.0, 0x5DE, b"\x01")
    assert kinds(events) == ["truncated"]
    assert dec.decode_broadcast(1.1, 0x5DE, b"\x01") == ([], [])


def test_broadcast_limite_en_cadence():
    defs = DefinitionsParser().parse(
        "version: t\necu: {tx_id: 0x7E0, rx_id: 0x7E8}\n"
        "broadcast:\n  - {name: b, can_id: 0x100, bytes: 1, formula: A, min_period: 0.5}\n"
    )
    decodeur = Decoder(defs)
    assert [s.value for s in decodeur.decode_broadcast(0.0, 0x100, b"\x01")[0]] == [1.0]
    assert decodeur.decode_broadcast(0.2, 0x100, b"\x02")[0] == []  # too early
    assert [s.value for s in decodeur.decode_broadcast(0.6, 0x100, b"\x03")[0]] == [3.0]


@pytest.mark.parametrize(
    ("can_id", "name", "every", "rate"), [(0x186, "rpm_can", 0.010, 20), (0x354, "speed_can", 0.040, 25)]
)
def test_regime_et_vitesse_diffuses_a_20_et_25_hz(defs, can_id, name, every, rate):
    """186 every 10 ms, 354 every 40 ms, with 1 ms of jitter and a value that keeps changing: one second gives the
    gauges about 20 and 25 samples, none skipped by the jitter."""
    decodeur = Decoder(defs)
    kept = 0
    for i in range(round(1 / every)):
        ts = i * every + (0.001 if i % 2 else -0.001)
        data = (8000 + 8 * i).to_bytes(2, "big") + bytes(6)
        kept += sum(s.signal == name for s in decodeur.decode_broadcast(ts, can_id, data)[0])
    assert rate - 2 <= kept <= rate
