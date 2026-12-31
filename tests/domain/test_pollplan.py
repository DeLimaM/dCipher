"""Poll list served to the board: drawn from the definitions, checked, bounded like the firmware."""

import dataclasses
import re
from pathlib import Path

import pytest

from dcipher.domain.boardtables import poll_plan
from dcipher.domain.boardtables.poll_plan import (
    MIN_INTERVAL_MS,
    PERIOD_MAX_MS,
    PLAN_MAX_TEXT,
    POLL_MAX,
    PollPlan,
    PollPlanError,
)
from dcipher.domain.signals.definitions import EngineGate
from dcipher.domain.signals.whitelist import ForbiddenRequest
from dcipher.infrastructure.definitions import DefinitionError, parse_definitions, read_definitions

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


def test_the_polling_list_of_the_project_definitions():
    defs = read_definitions(ROOT / "definitions.yaml")
    plan = PollPlan.of(defs)
    assert [r["name"] for r in plan.to_json()["requests"]] == [s.name for s in defs.signals if s.poll]
    # only what the bus cannot give
    assert {r["name"] for r in plan.to_json()["requests"]} == {"boost_mbar", "boost_sp_hpa", "baro_kpa", "soot_g"}
    assert plan.to_json()["version"] == defs.version and plan.to_json()["defs_sha256"] == defs.sha256
    assert plan.to_json()["ecu"] == {"tx_id": 0x7E0, "rx_id": 0x7E8, "padding": 0x55}
    assert plan.to_json()["engine"] == {"can_id": 0x186, "first_byte": 0, "bytes": 2, "min_raw": 2400}
    assert plan.to_json()["min_interval_ms"] == 50 and plan.to_json()["timeout_ms"] == 2000
    assert re.fullmatch(r"[0-9a-f]{16}", plan.to_json()["etag"])


def test_the_load_of_the_project_definitions_stays_under_the_limit_of_the_board():
    """Requests per second asked by the project's list: below what min_interval lets the board send, so every
    request keeps its period; boost takes what the other requests leave."""
    plan = PollPlan.of(read_definitions(ROOT / "definitions.yaml"))
    rate = sum(1000 / r["period_ms"] for r in plan.to_json()["requests"])
    assert rate < 1000 / plan.to_json()["min_interval_ms"]
    periods = {r["name"]: r["period_ms"] for r in plan.to_json()["requests"]}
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
def test_the_answer_fits_in_one_frame(ident, nbytes, served):
    defs = parse_definitions(BASE + f"signals:\n  - {{name: x, {ident}, bytes: {nbytes}, formula: A, period: 1}}\n")
    if served:
        assert PollPlan.of(defs).to_json()["requests"][0]["name"] == "x"
    else:
        with pytest.raises(PollPlanError, match="one CAN frame"):
            PollPlan.of(defs)


def test_requests_and_periods():
    plan = PollPlan.of(parse_definitions(BASE + SIGNALS))
    assert plan.to_json()["requests"] == [
        {"name": "rpm", "service": 0x01, "ident": 0x0C, "period_ms": 500},
        {"name": "boost", "service": 0x22, "ident": 0x2401, "period_ms": 1000},
    ]


def test_a_signal_that_is_not_polled_is_left_out_of_the_list():
    """`poll: false`: still decoded (older trips carry its answers), never requested, nor counted against POLL_MAX."""
    defs = parse_definitions(BASE + SIGNALS.replace("period: 1}", "period: 1, poll: false}"))
    assert [r["name"] for r in PollPlan.of(defs).to_json()["requests"]] == ["rpm"]
    assert defs.signal_for(0x22, 0x2401) is not None


def test_the_etag_follows_the_content_and_not_the_comments():
    plan = PollPlan.of(parse_definitions(BASE + SIGNALS))
    assert (
        PollPlan.of(parse_definitions("# autre commentaire\n" + BASE + SIGNALS)).to_json()["etag"]
        == plan.to_json()["etag"]
    )
    assert (
        PollPlan.of(parse_definitions(BASE + SIGNALS.replace("period: 1}", "period: 2}"))).to_json()["etag"]
        != plan.to_json()["etag"]
    )


def test_the_limits_are_those_of_the_firmware():
    header = TRIPCORE_H.read_text(encoding="utf-8")

    def define(name):
        return int(re.search(rf"#define {name} (\d+)u", header).group(1))

    assert define("TC_POLL_MAX") == POLL_MAX
    assert define("TC_POLL_MIN_INTERVAL_MS") == MIN_INTERVAL_MS
    assert define("TC_POLL_PLAN_MAX_TEXT") == PLAN_MAX_TEXT
    assert define("TC_POLL_VERSION_SIZE") == 24 and define("TC_POLL_ETAG_SIZE") == 17
    assert re.search(r"uint16_t period_ms;", header) and PERIOD_MAX_MS == 0xFFFF


def _with(defs, **changes):
    return dataclasses.replace(defs, **changes)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: _with(d, tx_id=0x7E8), "outside diagnostics"),
        (lambda d: _with(d, rx_id=0x7E0), "rx_id 0x7E0"),
        (lambda d: _with(d, rx_id=0x7F0), "rx_id 0x7F0"),
        (lambda d: _with(d, timeout=0.0001), "timeout 0 ms"),
        (lambda d: _with(d, engine=None), "poll.engine missing"),
        (lambda d: _with(d, version="2026 11"), "one word"),
        (lambda d: _with(d, version="x" * 24), "one word"),
        (lambda d: _with(d, version='a"b'), "one word"),
        (lambda d: _with(d, min_interval=0.01), "min_interval"),
        (lambda d: _with(d, timeout=70.0), "timeout"),
        (lambda d: _with(d, signals=d.signals * 25), "requests"),
        (lambda d: _with(d, signals=(dataclasses.replace(d.signals[0], period=0.02),)), "period 20 ms"),
        (lambda d: _with(d, signals=(dataclasses.replace(d.signals[0], period=70.0),)), "period 70000 ms"),
        (lambda d: _with(d, signals=(dataclasses.replace(d.signals[0], service=0x2E),)), "not polled"),
    ],
)
def test_a_wrong_list_is_refused(change, message):
    with pytest.raises(PollPlanError, match=message):
        PollPlan.of(change(parse_definitions(BASE + SIGNALS)))


def test_a_request_outside_the_whitelist_is_refused(monkeypatch):
    def refusal(payload):
        raise ForbiddenRequest(f"service 0x{payload[0]:02X} refused")

    monkeypatch.setattr(poll_plan, "check_request", refusal)
    with pytest.raises(PollPlanError, match="rpm: service 0x01 refused"):
        PollPlan.of(parse_definitions(BASE + SIGNALS))


def _without_engine(text):
    return text.replace("poll: {engine: {can_id: 0x186, first_byte: 0, bytes: 2, min_raw: 2400}}\n", "")


def test_too_long_for_the_board(monkeypatch):
    monkeypatch.setattr(poll_plan, "PLAN_MAX_TEXT", 100)
    with pytest.raises(PollPlanError, match="over 100 bytes"):
        PollPlan.of(parse_definitions(BASE + SIGNALS))


def test_the_text_form_read_by_the_board():
    plan = PollPlan.of(parse_definitions(BASE + SIGNALS))
    assert plan.to_text() == (
        "dcipher-poll 1\n"
        f"etag {plan.etag}\n"
        "version t1\n"
        "ecu 7E0 7E8 55\n"
        "timing 50 200\n"
        "engine 186 0 2 2400\n"
        "req 01 0C 500\n"
        "req 22 2401 1000\n"
        "end 2\n"
    )
    unpadded = PollPlan.of(parse_definitions(BASE.replace(", padding: 0x55", "") + SIGNALS))
    assert "\necu 7E0 7E8 -\n" in unpadded.to_text()


def test_the_engine_condition():
    defs = parse_definitions(
        _without_engine(BASE) + "poll: {engine: {can_id: 0x186, first_byte: 6, bytes: 2, min_raw: 65535}}"
    )
    assert defs.engine == EngineGate(0x186, 6, 2, 65535)
    assert PollPlan.of(defs).to_json()["engine"] == {"can_id": 0x186, "first_byte": 6, "bytes": 2, "min_raw": 65535}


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
def test_a_wrong_engine_condition_is_refused(engine, message):
    with pytest.raises(DefinitionError, match=message):
        parse_definitions(_without_engine(BASE) + f"poll: {{engine: {engine}}}")
