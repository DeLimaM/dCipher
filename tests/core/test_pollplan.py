"""Poll list served to the board: drawn from the definitions, checked, bounded like the firmware."""

import dataclasses
import re
from pathlib import Path

import pytest

from dcipher.core import pollplan
from dcipher.core.definitions import DefinitionError, EngineGate, load, parse
from dcipher.core.pollplan import (
    MIN_INTERVAL_MS,
    PERIOD_MAX_MS,
    PLAN_MAX_TEXT,
    POLL_MAX,
    PollPlanError,
    poll_plan,
    poll_plan_text,
)

ROOT = Path(__file__).resolve().parents[2]
TRIPCORE_H = ROOT / "firmware" / "components" / "tripcore" / "include" / "tripcore.h"
BASE = """
version: "t1"
ecu: {tx_id: 0x7E0, rx_id: 0x7E8, padding: 0x55}
poll: {engine: {can_id: 0x186, first_byte: 0, bytes: 2, min_raw: 2400}}
"""
SIGNALS = """
signals:
  - {name: rpm, obd_pid: 0x0C, bytes: 2, formula: "(A*256+B)/4", period: 0.5}
  - {name: boost, uds_did: 0x2401, bytes: 2, formula: "A*256+B", period: 1}
"""


def test_liste_des_definitions_du_projet():
    defs = load(ROOT / "definitions.yaml")
    plan = poll_plan(defs)
    assert [r["name"] for r in plan["requests"]] == [s.name for s in defs.signals if s.poll]
    # only what the bus cannot give
    assert {r["name"] for r in plan["requests"]} == {"boost_mbar", "boost_sp_hpa", "baro_kpa", "soot_g"}
    assert plan["version"] == defs.version and plan["defs_sha256"] == defs.sha256
    assert plan["ecu"] == {"tx_id": 0x7E0, "rx_id": 0x7E8, "padding": 0x55}
    assert plan["engine"] == {"can_id": 0x186, "first_byte": 0, "bytes": 2, "min_raw": 2400}
    assert plan["min_interval_ms"] == 50 and plan["timeout_ms"] == 2000
    assert re.fullmatch(r"[0-9a-f]{16}", plan["etag"])


def test_charge_des_definitions_du_projet_sous_le_plafond_de_la_carte():
    """Requests per second asked by the project's list: below what min_interval lets the board send, so every
    request keeps its period; boost takes what the other requests leave."""
    plan = poll_plan(load(ROOT / "definitions.yaml"))
    rate = sum(1000 / r["period_ms"] for r in plan["requests"])
    assert rate < 1000 / plan["min_interval_ms"]
    periods = {r["name"]: r["period_ms"] for r in plan["requests"]}
    assert periods == {"boost_mbar": 56, "boost_sp_hpa": 500, "baro_kpa": 10000, "soot_g": 30000}


@pytest.mark.parametrize(
    ("ident", "nbytes", "served"),
    [
        ("obd_pid: 0x0C", 5, True),
        ("obd_pid: 0x0C", 6, False),
        ("uds_did: 0x2401", 4, True),
        ("uds_did: 0x2401", 5, False),
    ],
)
def test_reponse_en_une_seule_trame(ident, nbytes, served):
    defs = parse(BASE + f"signals:\n  - {{name: x, {ident}, bytes: {nbytes}, formula: A, period: 1}}\n")
    if served:
        assert poll_plan(defs)["requests"][0]["name"] == "x"
    else:
        with pytest.raises(PollPlanError, match="one CAN frame"):
            poll_plan(defs)


def test_requetes_et_periodes():
    plan = poll_plan(parse(BASE + SIGNALS))
    assert plan["requests"] == [
        {"name": "rpm", "service": 0x01, "ident": 0x0C, "period_ms": 500},
        {"name": "boost", "service": 0x22, "ident": 0x2401, "period_ms": 1000},
    ]


def test_signal_non_interroge_hors_de_la_liste():
    """`poll: false`: still decoded (older trips carry its answers), never requested, nor counted against POLL_MAX."""
    defs = parse(BASE + SIGNALS.replace("period: 1}", "period: 1, poll: false}"))
    assert [r["name"] for r in poll_plan(defs)["requests"]] == ["rpm"]
    assert defs.signal_for(0x22, 0x2401) is not None


def test_etag_suit_le_contenu_pas_les_commentaires():
    plan = poll_plan(parse(BASE + SIGNALS))
    assert poll_plan(parse("# autre commentaire\n" + BASE + SIGNALS))["etag"] == plan["etag"]
    assert poll_plan(parse(BASE + SIGNALS.replace("period: 1}", "period: 2}")))["etag"] != plan["etag"]


def test_bornes_identiques_au_firmware():
    header = TRIPCORE_H.read_text(encoding="utf-8")

    def define(name):
        return int(re.search(rf"#define {name} (\d+)u", header).group(1))

    assert define("TC_POLL_MAX") == POLL_MAX
    assert define("TC_POLL_MIN_INTERVAL_MS") == MIN_INTERVAL_MS
    assert define("TC_POLL_PLAN_MAX_TEXT") == PLAN_MAX_TEXT
    assert define("TC_POLL_VERSION_SIZE") == 24 and define("TC_POLL_ETAG_SIZE") == 17
    assert re.search(r"uint16_t period_ms;", header) and PERIOD_MAX_MS == 0xFFFF


def _avec(defs, **changes):
    return dataclasses.replace(defs, **changes)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: _avec(d, tx_id=0x7E8), "outside diagnostics"),
        (lambda d: _avec(d, rx_id=0x7E0), "rx_id 0x7E0"),
        (lambda d: _avec(d, rx_id=0x7F0), "rx_id 0x7F0"),
        (lambda d: _avec(d, timeout=0.0001), "timeout 0 ms"),
        (lambda d: _avec(d, engine=None), "poll.engine missing"),
        (lambda d: _avec(d, version="2026 11"), "one word"),
        (lambda d: _avec(d, version="x" * 24), "one word"),
        (lambda d: _avec(d, version='a"b'), "one word"),
        (lambda d: _avec(d, min_interval=0.01), "min_interval"),
        (lambda d: _avec(d, timeout=70.0), "timeout"),
        (lambda d: _avec(d, signals=d.signals * 25), "requests"),
        (lambda d: _avec(d, signals=(dataclasses.replace(d.signals[0], period=0.02),)), "period 20 ms"),
        (lambda d: _avec(d, signals=(dataclasses.replace(d.signals[0], period=70.0),)), "period 70000 ms"),
        (lambda d: _avec(d, signals=(dataclasses.replace(d.signals[0], service=0x2E),)), "not polled"),
    ],
)
def test_liste_refusee(change, message):
    with pytest.raises(PollPlanError, match=message):
        poll_plan(change(parse(BASE + SIGNALS)))


def test_requete_refusee_par_la_liste_blanche(monkeypatch):
    def refus(payload):
        raise pollplan.ForbiddenRequest(f"service 0x{payload[0]:02X} refused")

    monkeypatch.setattr(pollplan, "check_request", refus)
    with pytest.raises(PollPlanError, match="rpm: service 0x01 refused"):
        poll_plan(parse(BASE + SIGNALS))


def _sans_moteur(text):
    return text.replace("poll: {engine: {can_id: 0x186, first_byte: 0, bytes: 2, min_raw: 2400}}\n", "")


def test_trop_long_pour_la_carte(monkeypatch):
    monkeypatch.setattr(pollplan, "PLAN_MAX_TEXT", 100)
    with pytest.raises(PollPlanError, match="over 100 bytes"):
        poll_plan(parse(BASE + SIGNALS))


def test_forme_texte_lue_par_la_carte():
    plan = poll_plan(parse(BASE + SIGNALS))
    assert poll_plan_text(plan) == (
        "dcipher-poll 1\n"
        f"etag {plan['etag']}\n"
        "version t1\n"
        "ecu 7E0 7E8 55\n"
        "timing 50 200\n"
        "engine 186 0 2 2400\n"
        "req 01 0C 500\n"
        "req 22 2401 1000\n"
        "end 2\n"
    )
    sans_bourrage = poll_plan(parse(BASE.replace(", padding: 0x55", "") + SIGNALS))
    assert "\necu 7E0 7E8 -\n" in poll_plan_text(sans_bourrage)


def test_condition_moteur():
    defs = parse(_sans_moteur(BASE) + "poll: {engine: {can_id: 0x186, first_byte: 6, bytes: 2, min_raw: 65535}}")
    assert defs.engine == EngineGate(0x186, 6, 2, 65535)
    assert poll_plan(defs)["engine"] == {"can_id": 0x186, "first_byte": 6, "bytes": 2, "min_raw": 65535}


@pytest.mark.parametrize(
    ("engine", "message"),
    [
        ("[1]", "mapping"),
        ("{can_id: 0x800, first_byte: 0, bytes: 2, min_raw: 1}", "can_id"),
        ("{can_id: 0x186, first_byte: 8, bytes: 1, min_raw: 1}", "first_byte"),
        ("{can_id: 0x186, first_byte: 6, bytes: 3, min_raw: 1}", "bytes"),
        ("{can_id: 0x186, first_byte: 0, bytes: 0, min_raw: 1}", "bytes"),
        ("{can_id: 0x186, first_byte: 0, bytes: 1, min_raw: 256}", "min_raw"),
        ("{can_id: 0x186, first_byte: 0, bytes: 5, min_raw: 1}", "bytes"),
    ],
)
def test_condition_moteur_refusee(engine, message):
    with pytest.raises(DefinitionError, match=message):
        parse(_sans_moteur(BASE) + f"poll: {{engine: {engine}}}")
