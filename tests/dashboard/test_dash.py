"""Dashboard: computations, session reading, server. No bus, no browser."""

import contextlib
import gzip
import http.client
import json
import math
import os
import re
import sqlite3
import threading
import time
from itertools import accumulate, pairwise
from pathlib import Path

import pytest
from dashdata import SessionStore, described, kpis, make_server, measures, phases, stats_of, summary, table

from dcipher import cli
from dcipher.composition import viewing_commands
from dcipher.composition.dashboard_app import STATIC_DIR, DashboardApp
from dcipher.domain.analysis import bands
from dcipher.domain.analysis.bands import Bands
from dcipher.domain.analysis.counter_flow import (
    L100_SIGNAL,
    LH_PER_CPS,
    MG_PER_STROKE,
    QTY_SIGNAL,
    RATE_SIGNAL,
    CounterFlow,
)
from dcipher.domain.analysis.counter_rate import CounterRate
from dcipher.domain.analysis.engine_map import EngineMap
from dcipher.domain.analysis.gg_cloud import GGCloud
from dcipher.domain.analysis.held_values import HOLD_CAP_SECONDS, HeldValues
from dcipher.domain.analysis.measure_catalog import MEASURE_BY_ID
from dcipher.domain.analysis.measure_source import MeasureSource
from dcipher.domain.analysis.span import Span
from dcipher.domain.analysis.speed_profile import SpeedProfile
from dcipher.domain.analysis.trip_series import TripSeries
from dcipher.domain.analysis.trip_totals import TripTotals
from dcipher.domain.analysis.value_bins import ValueBins
from dcipher.domain.signals.event import Event
from dcipher.domain.signals.sample import Sample
from dcipher.domain.trip.recorded_signal import RecordedSignal
from dcipher.infrastructure.definitions.definitions_file import DefinitionsFile
from dcipher.infrastructure.sessions import series_cache, summary_reader
from dcipher.infrastructure.sessions.session_db import SessionDb
from dcipher.infrastructure.sessions.sqlite_trip_repository import SqliteTripRepository
from dcipher.infrastructure.sessions.trip_database import TripDatabase
from dcipher.web.dashboard.bands_presenter import BandsPresenter
from dcipher.web.dashboard.heat_map_presenter import HeatMapPresenter
from dcipher.web.dashboard.static_controller import FONTS, SCRIPTS, STATIC_FILES
from dcipher.web.dashboard.trip_data_presenter import TripDataPresenter
from dcipher.web.http.access import Access
from dcipher.web.http.response import Response
from dcipher.web.http.response_cache import ResponseCache

REELLES = Path(__file__).resolve().parents[2] / "definitions.yaml"
T0 = 1_000_000.0


def session(path, defs, rows, *, events=(), ended=True, mode="poll", wal_old=True):
    db = SessionDb(path, defs, iface="can0", mode=mode, raw_file=None, tool_version="t", started_utc=None)
    db.add([Sample(T0 + t, name, value) for t, name, value in rows], [Event(T0 + t, k, d) for t, k, d in events])
    db.commit()
    if ended:
        db.close()
    return db


TRAJET = [
    *[(float(t), "rpm_can", 800.0 + t * 10) for t in range(0, 61)],
    *[(float(t), "speed_can", 0.0 if t < 10 else 36.0) for t in range(0, 61)],
    *[(float(t), "load", 0.0 if 40 <= t < 50 else 30.0) for t in range(0, 61)],
    *[(float(t), "boost_kpa", 5.0) for t in range(0, 61)],
    *[(float(t), "boost_rel_bar", 0.5) for t in range(0, 61)],
    *[(float(t), "boost_mbar", 1500.0) for t in range(0, 61)],
    *[(float(t), "map_kpa", 150.0) for t in range(0, 61)],
    *[(float(t), "coolant_can", 60.0 + t / 10) for t in range(0, 61)],
    *[(float(t), "torque_can", 40.0) for t in range(0, 61)],
    *[(float(t), "fuel_inj_lh", 3.6) for t in range(0, 61)],
    (0.0, "eco_mode", 1.0),
    (0.0, "pedal_pct", 0.0),
    (20.0, "pedal_pct", 50.0),
    (0.0, "trip_km", 100.0),
    (60.0, "trip_km", 100.6),
    (0.0, "trip_fuel_l", 5.0),
    (60.0, "trip_fuel_l", 5.1),
    *[(float(t), "fuel_counter", float(t * 2 % 256)) for t in range(0, 61)],
]


@pytest.fixture
def defs():
    return DefinitionsFile(REELLES).read()


@pytest.fixture
def racine(tmp_path, defs):
    session(tmp_path / "20261107T100000Z.sqlite", defs, TRAJET, events=[(5, "miss", "map_kpa"), (6, "miss", "map_kpa")])
    session(tmp_path / "20261107T100000Z.redecode.sqlite", defs, TRAJET, mode="redecode")
    session(tmp_path / "20261107T090000Z.sqlite", defs, TRAJET[:40])
    session(tmp_path / "20261107T080000Z.sqlite", defs, [])
    (tmp_path / "20261107T070000Z.sqlite").write_bytes(b"pas une base")
    return tmp_path


@pytest.fixture
def store(racine, defs):
    return SessionStore(racine, defs)


@contextlib.contextmanager
def en_service(server):
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


@pytest.fixture
def serveur(store):
    server = make_server(store, "127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()
    thread.join(5)


def get(server, path, host=None, address="127.0.0.1"):
    conn = http.client.HTTPConnection(address, server.server_address[1], timeout=5)
    conn.request("GET", path, headers={"Host": host} if host else {})
    response = conn.getresponse()
    body = response.read()
    conn.close()
    return response.status, body, response.getheader("Content-Type", "")


def get_json(server, path):
    status, body, _ = get(server, path)
    assert status == 200, body
    return json.loads(body)


# ------------------------------------------------------------------ computations ----


def test_stats_ponderees_par_le_temps():
    # 10 s at 0 then 30 s at 100: the plain mean would say 50.
    stats = stats_of([0.0, 10.0], [0.0, 100.0], 0.0, 40.0)
    assert stats["mean"] == pytest.approx(75.0)
    assert (stats["min"], stats["max"], stats["median"], stats["count"]) == (0.0, 100.0, 100.0, 2)
    assert stats["stddev"] == pytest.approx(math.sqrt(0.25 * 75**2 + 0.75 * 25**2))
    assert stats["p05"] == 0.0 and stats["p95"] == 100.0


def test_stats_min_max_incluent_la_derniere_mesure():
    stats = stats_of([0.0, 10.0], [5.0, 99.0], 0.0, 10.0)
    assert stats["max"] == 99.0 and stats["mean"] == 5.0


def test_stats_portion_garde_la_valeur_en_cours_au_debut():
    stats = stats_of([0.0, 100.0], [7.0, 9.0], 20.0, 30.0)
    assert stats["mean"] == 7.0 and stats["count"] == 0


def test_stats_valeur_non_prolongee_au_dela_du_plafond():
    stats = stats_of([0.0, 1000.0], [5.0, 9.0], 0.0, 1001.0)
    assert stats["covered_s"] == HOLD_CAP_SECONDS + 1


def test_stats_signal_a_changement_prolonge():
    stats = stats_of([0.0], [1.0], 0.0, 500.0, math.inf)
    assert stats["covered_s"] == 500.0


@pytest.mark.parametrize(
    ("ts", "vs", "debut", "fin"),
    [([], [], 0.0, 1.0), ([0.0], [1.0], 5.0, 5.0), ([100.0], [1.0], 0.0, 50.0)],
)
def test_stats_sans_donnee(ts, vs, debut, fin):
    assert stats_of(ts, vs, debut, fin) is None


def test_reechantillonnage_garde_la_derniere_valeur_avec_plafond():
    assert TripSeries.hold([1.0, 3.0], [10.0, 30.0], 0.0, 5) == [None, 10.0, 10.0, 30.0, 30.0]
    assert TripSeries.hold([0.0], [1.0], 0.0, 3, step=20.0) == [1.0, 1.0, None]
    assert TripSeries.hold([0.0], [1.0], 0.0, 3, step=20.0, cap=math.inf) == [1.0, 1.0, 1.0]


def test_taux_du_compteur():
    rate = CounterRate()
    out = []
    for i in range(30):
        out += rate.feed(i * 0.5, float(i % 256))
    assert out[-1][1] == pytest.approx(2.0, abs=0.25)


def test_taux_du_compteur_passe_a_zero_en_coupure_et_ignore_la_remise_a_zero():
    rate = CounterRate()
    rate.feed(0.0, 100.0)
    rate.feed(0.5, 101.0)
    apres_trou = rate.feed(10.0, 102.0)
    assert (1.5, 0.0) in apres_trou and (9.9, 0.0) in apres_trou
    remise = rate.feed(11.5, 0.0)  # 102 → 0: reset, not 154 counts
    assert remise[-1][1] < 2.0


def test_taux_du_compteur_sur_2_s_date_au_milieu_de_la_fenetre():
    rate = CounterRate()
    out = []
    for i in range(51):  # one count every 0.1 s for 5 s: 10 counts/s
        out += rate.feed(i * 0.1, float(i % 256))
    assert out[0][0] == pytest.approx(0.25) and out[0][1] == pytest.approx(10.0)  # first half window: 0.5 s
    assert out[-1][0] == pytest.approx(3.5) and out[-1][1] == pytest.approx(10.0)  # window 2.5 to 4.5 s
    assert len(out) == 5 and all(a[0] < b[0] for a, b in pairwise(out))  # one point a second, in time order


def test_taux_du_compteur_reste_dans_l_ordre_apres_une_coupure():
    rate = CounterRate()
    out = []
    for t, v in ((0.0, 0.0), (0.5, 5.0), (1.0, 10.0), (6.0, 11.0), (6.6, 17.0), (7.6, 27.0)):
        out += rate.feed(t, v)
    temps = [t for t, _ in out]
    assert temps == sorted(temps)
    assert (2.0, 0.0) in out and (5.9, 0.0) in out
    assert out[-1] == (pytest.approx(5.9 + 1.7 / 2), pytest.approx(17 / 1.7))  # window restarted at the cut-off


def test_conso_du_compteur_rapportee_a_la_vitesse_moyenne_de_la_fenetre():
    flow = CounterFlow()
    out = []
    for i in range(31):
        t = i * 0.1
        assert flow.feed(t, "speed_can", 40.0 if t < 1.5 else 60.0) == []
        assert flow.feed(t, "rpm_can", 900.0) == []
        out += flow.feed(t, "fuel_counter", float(i))
    taux = [(t, v) for sig, t, v in out if sig == RATE_SIGNAL]
    conso = [(t, v) for sig, t, v in out if sig == L100_SIGNAL]
    assert len(taux) == len(conso) == 3
    # 10 counts/s = 2.88 L/h; the last point, at 1.5 s, covers 0.5 to 2.5 s: 10 speeds at 40 km/h, 11 at 60.
    assert conso[-1][0] == pytest.approx(1.5)
    assert conso[-1][1] == pytest.approx(2.88 * 100 / ((10 * 40 + 11 * 60) / 21))


def test_pas_de_conso_du_compteur_a_l_arret_ni_sans_vitesse():
    a_l_arret = CounterFlow()
    sans_vitesse = CounterFlow()
    out_arret, out_sans = [], []
    for i in range(31):
        a_l_arret.feed(i * 0.1, "speed_can", 3.0)
        out_arret += a_l_arret.feed(i * 0.1, "fuel_counter", float(i))
        out_sans += sans_vitesse.feed(i * 0.1, "fuel_counter", float(i))
    for out in (out_arret, out_sans):
        assert {sig for sig, _, _ in out} == {RATE_SIGNAL}


def test_la_vitesse_trop_ancienne_est_oubliee():
    flow = CounterFlow()
    flow.feed(0.0, "speed_can", 50.0)
    flow.feed(40.0, "speed_can", 50.0)
    flow.feed(40.0, "fuel_counter", 0.0)
    out = flow.feed(41.0, "fuel_counter", 10.0)
    assert [sig for sig, _, _ in out] == [RATE_SIGNAL, L100_SIGNAL]


def test_quantite_injectee_du_compteur_rapportee_au_regime_moyen_de_la_fenetre():
    """10 counts/s = 0.8 mL/s = 664 mg/s; at 1500 rpm, 50 injections a second: 13.28 mg per stroke."""
    flow = CounterFlow()
    out = []
    for i in range(31):
        t = i * 0.1
        flow.feed(t, "rpm_can", 1000.0 if t < 1.5 else 2000.0)
        out += flow.feed(t, "fuel_counter", float(i))
    qty = [(t, v) for sig, t, v in out if sig == QTY_SIGNAL]
    assert len(qty) == 3
    # The last point covers 0.5 to 2.5 s: 10 engine speeds at 1000 rpm, 11 at 2000.
    assert qty[-1][1] == pytest.approx(10 * 1992 / ((10 * 1000 + 11 * 2000) / 21))
    assert pytest.approx(13.28) == MG_PER_STROKE * 10 / 1500


def test_quantite_injectee_du_compteur_egale_l_inverse_du_debit_injecte():
    """The same flow read both ways: fuel_inj_lh of definitions.yaml from the quantity gives the counter flow back."""
    cps, rpm = 7.0, 1800.0
    qty = cps * MG_PER_STROKE / rpm
    assert qty * rpm * 120 / 1000000 / 0.83 == pytest.approx(cps * LH_PER_CPS)


def test_pas_de_quantite_injectee_du_compteur_moteur_arrete_ni_sans_regime():
    arrete, sans_regime = CounterFlow(), CounterFlow()
    out_arrete, out_sans = [], []
    for i in range(31):
        arrete.feed(i * 0.1, "rpm_can", 0.0)
        out_arrete += arrete.feed(i * 0.1, "fuel_counter", float(i))
        out_sans += sans_regime.feed(i * 0.1, "fuel_counter", float(i))
    for out in (out_arrete, out_sans):
        assert {sig for sig, _, _ in out} == {RATE_SIGNAL}


def test_le_regime_trop_ancien_est_oublie():
    flow = CounterFlow()
    assert flow.feed(0.0, "coolant_can", 90.0) == []  # neither counter, speed nor engine speed
    flow.feed(0.0, "rpm_can", 900.0)
    flow.feed(40.0, "rpm_can", 900.0)
    flow.feed(40.0, "fuel_counter", 0.0)
    out = flow.feed(41.0, "fuel_counter", 10.0)
    assert [sig for sig, _, _ in out] == [RATE_SIGNAL, QTY_SIGNAL]


def test_quantite_injectee_du_calculateur_d_abord_puis_du_compteur():
    """Trips that polled the ECU keep its reading, sample by sample; the others get the counter's."""
    assert [src["s"] for src in measures.MEASURE_BY_ID["fuel_qty"]["sources"]] == ["fuel_qty_mg", QTY_SIGNAL]


def test_series_calculees_d_un_trajet():
    rows = [(i * 0.1, "speed_can", 50.0) for i in range(31)] + [(i * 0.1, "fuel_counter", float(i)) for i in range(31)]
    series = CounterFlow.over(sorted(rows))
    assert set(series) == {RATE_SIGNAL, L100_SIGNAL}
    assert series[L100_SIGNAL][1][-1] == pytest.approx(2.88 * 100 / 50)
    assert CounterFlow.over([(0.0, "rpm_can", 800.0)]) == {}


def test_total_du_compteur_gere_le_modulo_et_la_remise_a_zero():
    assert CounterRate.total([250.0, 255.0, 3.0]) == 9.0
    assert CounterRate.total([100.0, 0.0, 2.0]) == 2.0


def test_bandes(monkeypatch):
    monkeypatch.setitem(bands.HISTOGRAMS, "rpm", ("Time by engine speed", (0, 800, 1200)))
    regime = Bands("rpm")
    resultat = BandsPresenter("rpm").present(regime.count([0.0, 500.0, 900.0, 900.0, None, 99999.0]))["bands"]
    assert [b["seconds"] for b in resultat] == [2, 2]
    assert resultat[0]["share"] == 0.5 and resultat[0]["label"] == "0–800"
    pedale = Bands("pedal")
    assert BandsPresenter("pedal").present(pedale.count([95.0]))["bands"][-1]["label"] == "90–100"
    assert BandsPresenter("pedal").present(pedale.count([]))["bands"][0]["share"] == 0


def test_carte_de_chaleur():
    couple = EngineMap("torque")
    carte = HeatMapPresenter().present(
        couple.of_trip([1000.0, 1000.0, 100.0, None, 99999.0], [10.0, 10.0, 50.0, 1.0, 30.0])
    )
    assert carte["max"] == 2 and carte["y_min"] == 10.0
    assert carte["cells"][0][4] == 2 and carte["cells"][-1][-1] == 1
    assert couple.of_trip([100.0], [1.0]) is None
    assert HeatMapPresenter().present(couple.of_trip([1000.0], [5.0]))["max"] == 1  # a single value in y


def test_courbes_envoyees_sans_reduction():
    """A three-hour trip at 20 samples a second: every sample reaches the page, whatever the length of the trip."""
    n = 3 * 3600 * 20
    ts, vs = [i / 20 for i in range(n)], [round((i % 200 - 100) / 200, 3) for i in range(n)]
    curve = TripDataPresenter()._curve((ts, vs), 0.0)
    assert [t / 1000 for t in accumulate(curve["t"])] == pytest.approx(ts)
    assert [v / 10 ** curve["p"] for v in accumulate(curve["v"])] == pytest.approx(vs)


def columns(curve):
    """The times and the values of a curve, as lists."""
    times, values = curve
    return list(times), list(values)


def series_of(rows):
    out = {}
    for t, name, value in rows:
        out.setdefault(name, ([], []))
        out[name][0].append(T0 + t)
        out[name][1].append(value)
    return out


def test_indicateurs_du_trajet():
    changes = frozenset({"eco_mode", "pedal_pct", "trip_km", "trip_fuel_l", "fuel_counter"})
    k = kpis(Span(TripSeries(series_of(TRAJET), changes), T0, T0 + 60))
    assert k["duration_s"] == 60 and k["moving_s"] == 50 and k["idle_s"] == 10
    assert k["distance_km"] == pytest.approx(0.5)
    assert k["avg_speed_moving"] == pytest.approx(36.0)
    assert k["cut_s"] == 10
    # The 66A counter wins over the injected quantity (0.06 L): 120 counts of 0.080 mL.
    assert k["fuel_source"] == "counter" and k["fuel_calc_l"] == pytest.approx(0.0096)
    assert k["l100_calc"] == pytest.approx(1.92)
    assert k["trip_km_delta"] == 0.0  # 1 Hz grid: the measure at t = 60 s falls outside the span
    assert k["eco_share"] == 1.0
    assert k["counter_counts"] == 120.0


def test_code_barre_du_trajet():
    """Stopped engine running, moving, injection cut (before moving), then the gaps without speed or rpm."""
    changes = frozenset({"eco_mode", "pedal_pct", "trip_km", "trip_fuel_l", "fuel_counter"})
    assert phases(Span(TripSeries(series_of(TRAJET), changes), T0, T0 + 60)) == [
        [0, 10, "idle"],
        [10, 30, "moving"],
        [40, 10, "cut"],
        [50, 10, "moving"],
    ]
    # Engine stopped, then no rpm: "off" while the last rpm is held (30 s), then "none"; an empty span gives no run.
    rows = [(float(t), "speed_can", 0.0) for t in range(20)] + [(float(t), "rpm_can", 0.0) for t in range(5)]
    assert phases(Span(TripSeries(series_of(rows)), T0, T0 + 40)) == [[0, 35, "off"], [35, 5, "none"]]
    assert phases(Span(TripSeries(series_of(rows)), T0, T0)) == []


def test_actions_du_conducteur():
    # Moving 0-9 s, stopped 10-29 s (engine running), moving 30-39 s, stopped 40-59 s.
    vitesse = [(float(t), "speed_can", 0.0 if 10 <= t < 30 or t >= 40 else 30.0) for t in range(60)]
    regime = [(float(t), "rpm_can", 850.0) for t in range(60)]
    # On-change switches: clutch down 8-12 s and 38-41 s (3 = invalid, dropped); reverse once, at 45 s.
    embrayage = [(0.0, 1.0), (8.0, 2.0), (12.0, 1.0), (20.0, 3.0), (25.0, 1.0), (38.0, 2.0), (41.0, 1.0)]
    marche = [(0.0, 1.0), (45.0, 2.0), (50.0, 1.0)]
    rows = (
        vitesse + regime + [(t, "clutch_full", v) for t, v in embrayage] + [(t, "reverse_gear", v) for t, v in marche]
    )
    changes = frozenset({"clutch_full", "reverse_gear"})
    k = kpis(Span(TripSeries(series_of(rows), changes), T0, T0 + 60))
    assert k["stops"] == 2 and k["longest_idle_s"] == 20
    assert k["clutch_presses"] == 2 and k["clutch_s"] == 4 + 3 and k["reverse_count"] == 1
    # A selection starting while reverse is engaged: the press happened before, it is not counted.
    assert kpis(Span(TripSeries(series_of(rows), changes), T0 + 46, T0 + 60))["reverse_count"] == 0
    # Starting before the press, on a switch sent only when it moves: the state at the start is known.
    assert kpis(Span(TripSeries(series_of(rows), changes), T0 + 44, T0 + 60))["reverse_count"] == 1
    assert kpis(Span(TripSeries(series_of(rows), changes), T0 + 30, T0 + 60))["clutch_presses"] == 1


def test_actions_sans_contacteurs():
    k = kpis(Span(TripSeries(series_of([(float(t), "speed_can", 30.0) for t in range(10)])), T0, T0 + 10))
    assert k["clutch_presses"] is None and k["clutch_s"] is None and k["reverse_count"] is None
    assert k["stops"] == 0 and k["longest_idle_s"] == 0
    # Creeping in traffic: a 4 s dip below 1 km/h is no stop, a 5 s one is.
    for arret, attendu in ((range(2, 6), 0), (range(2, 7), 1)):
        rows = [(float(t), "speed_can", 0.0 if t in arret else 5.0) for t in range(10)]
        assert kpis(Span(TripSeries(series_of(rows)), T0, T0 + 10))["stops"] == attendu


def test_carburant_de_la_quantite_injectee_sans_le_compteur():
    sans_compteur = [r for r in TRAJET if r[1] != "fuel_counter"]
    k = kpis(Span(TripSeries(series_of(sans_compteur), frozenset({"eco_mode", "pedal_pct"})), T0, T0 + 60))
    assert k["fuel_source"] == "injection" and k["fuel_calc_l"] == pytest.approx(0.06)
    assert k["l100_calc"] == pytest.approx(12.0) and k["counter_counts"] is None


def test_carburant_du_compteur_si_la_quantite_n_est_pas_lue():
    rows = [(float(t), "speed_can", 36.0) for t in range(0, 101)] + [
        (float(t), "fuel_counter", t * 2.0) for t in range(0, 101)
    ]
    k = kpis(Span(TripSeries(series_of(rows), frozenset({"fuel_counter"})), T0, T0 + 100))
    assert k["fuel_source"] == "counter" and k["fuel_calc_l"] == pytest.approx(200 * 0.080 / 1000)
    assert k["l100_calc"] == pytest.approx(100 * 0.016 / 1.0)


def test_resume_de_trajet_dans_la_liste(tmp_path, defs):
    froid = [(0.0, "eco_mode", 1.0), (5.0, "eco_mode", 2.0), (0.0, "coolant_can", 24.0), (1.0, "coolant_can", 25.0)]
    route = [(float(t), "speed_can", 72.0) for t in range(0, 61)] + [
        (float(t), "fuel_inj_lh", 7.2) for t in range(0, 61)
    ]
    session(tmp_path / "20261107T100000Z.sqlite", defs, froid + route)
    session(
        tmp_path / "20261107T110000Z.sqlite",
        defs,
        [(0.0, "speed_can", 0.0), (1.0, "speed_can", 0.0), (0.0, "eco_mode", 2.0)],
    )
    session(tmp_path / "20261107T120000Z.sqlite", defs, [])
    magasin = SessionStore(tmp_path, defs)
    trajet = magasin.find("20261107T100000Z")
    assert trajet["kind"] == "trip" and trajet["distance_km"] == pytest.approx(1.2)
    assert trajet["top_speed"] == 72.0 and trajet["eco"] == "mixed" and trajet["coolant_start"] == 24.0
    assert trajet["l100"] == pytest.approx(10.0)
    arret = magasin.find("20261107T110000Z")
    assert arret["kind"] == "stopped" and arret["eco"] == "normal" and arret["l100"] is None
    vide = magasin.find("20261107T120000Z")
    assert vide["kind"] == "empty" and vide["eco"] is None and vide["coolant_start"] is None


def test_questions_qui_repondaient_puis_se_sont_tues(tmp_path, defs):
    """A trip lists the polled requests that had answered and then went silent: paused by the board, or removed after
    an answer by an older board. One that never answered is not listed."""
    boost = [(float(t), "boost_mbar", 1500.0) for t in range(0, 30)]
    events = [
        (3.0, "signal_dropped", "01005e"),  # never answered: a PID the engine computer does not support
        (35.0, "signal_dropped", "222401"),  # boost_mbar, after 30 s of answers
        (36.0, "signal_dropped", "unknown"),
        (40.0, "poll_paused", "01000b"),
        (41.0, "poll_paused", "010010"),
        (52.5, "poll_resumed", "01000b0700"),
        (53.0, "poll_resumed", "0100040500"),  # was not paused in this trip: ignored
        (55.0, "poll_unsent", "010010"),  # the board could not send for 2 s: too short to report
        (57.0, "poll_sent_again", "0100100400"),
        (58.0, "poll_sent_again", "0100100400"),  # without a refusal before it: ignored
        (60.0, "poll_paused", "01000b"),  # the same request, a second time
        (70.0, "poll_unsent", "222401"),
        (78.5, "poll_sent_again", "2224021100"),
        (80.0, "poll_unsent", "222401"),  # never sent again
    ]
    session(tmp_path / "20261107T100000Z.sqlite", defs, boost, events=events)
    session(tmp_path / "20261107T110000Z.sqlite", defs, boost)
    # the laptop's poller names the signal; a recomputation has no polling events, the original session has them
    session(tmp_path / "20261107T120000Z.sqlite", defs, boost, events=[(31.0, "signal_dropped", "boost_mbar")])
    session(tmp_path / "20261107T120000Z.redecode.sqlite", defs, boost)
    magasin = SessionStore(tmp_path, defs)
    assert magasin.find("20261107T100000Z")["silenced"] == [
        {"kind": "dropped", "request": "222401", "signal": "boost_mbar", "from": 35.0, "to": None},
        {"kind": "paused", "request": "01000b", "signal": "map_kpa", "from": 40.0, "to": 52.5},
        {"kind": "paused", "request": "010010", "signal": "maf", "from": 41.0, "to": None},
        {"kind": "paused", "request": "01000b", "signal": "map_kpa", "from": 60.0, "to": None},
        {"kind": "unsent", "request": None, "signal": None, "from": 70.0, "to": 78.5},
        {"kind": "unsent", "request": None, "signal": None, "from": 80.0, "to": None},
    ]
    assert magasin.find("20261107T110000Z")["silenced"] == []
    recalcule = magasin.find("20261107T120000Z")
    assert recalcule["redecoded"] and [s["signal"] for s in recalcule["silenced"]] == ["boost_mbar"]


def test_resume_de_trajet_tire_du_compteur_avant_la_quantite_injectee(tmp_path, defs):
    route = [(float(t), "speed_can", 72.0) for t in range(0, 61)]
    route += [(float(t), "fuel_inj_lh", 7.2) for t in range(0, 61)]
    route += [(float(t), "fuel_counter", float(t * 2 % 256)) for t in range(0, 61)]
    session(tmp_path / "20261107T100000Z.sqlite", defs, route)
    trajet = SessionStore(tmp_path, defs).find("20261107T100000Z")
    assert trajet["l100"] == pytest.approx(100 * 120 * 0.080 / 1000 / 1.2)


def test_courbes_envoyees_par_ecarts_sans_perte(tmp_path, defs):
    rows = [(0.0, "soot_g", 5.25), (1.5, "soot_g", 5.1), (2.0015, "soot_g", -0.1234)]
    session(tmp_path / "20261107T100000Z.sqlite", defs, rows)
    magasin = SessionStore(tmp_path, defs)
    courbe = magasin.session_data(magasin.find("20261107T100000Z"))["signals"]["soot_g"]
    assert courbe["p"] == 4 and courbe["v"] == [52500, -1500, -52234]
    assert courbe["t"][:2] == [0, 1500] and sum(courbe["t"]) in (2001, 2002)


def test_conso_du_compteur_dans_les_series_et_le_catalogue(tmp_path, defs):
    rows = [(i * 0.1, "speed_can", 50.0) for i in range(31)] + [(i * 0.1, "fuel_counter", float(i)) for i in range(31)]
    session(tmp_path / "20261107T100000Z.sqlite", defs, rows)
    magasin = SessionStore(tmp_path, defs)
    info = magasin.find("20261107T100000Z")
    series = magasin.load_series(info).samples
    assert series[L100_SIGNAL][1][-1] == pytest.approx(2.88 * 100 / 50)
    catalogue = magasin.session_data(info)["catalog"]
    assert catalogue[L100_SIGNAL]["unit"] == "L/100km" and catalogue[L100_SIGNAL]["status"] == ""


def test_la_conso_instantanee_et_le_debit_viennent_du_compteur_d_abord():
    assert measures.MEASURE_BY_ID["fuel_l100"]["sources"][0]["s"] == L100_SIGNAL
    assert measures.MEASURE_BY_ID["fuel_lh"]["sources"][0]["s"] == RATE_SIGNAL


def test_indicateurs_sans_donnees():
    k = kpis(Span(TripSeries({}), T0, T0 + 10))
    assert k["avg_speed_moving"] is None and k["l100_calc"] is None and k["eco_share"] is None
    assert k["counter_counts"] is None and k["trip_km_delta"] is None and k["fuel_calc_l"] is None


def test_coupure_detectee_par_la_quantite_si_disponible():
    rows = [(float(t), "rpm_can", 1500.0) for t in range(10)] + [(float(t), "fuel_qty_mg", 0.0) for t in range(5)]
    rows += [(float(t), "fuel_qty_mg", 8.0) for t in range(5, 10)] + [(float(t), "load", 50.0) for t in range(10)]
    assert kpis(Span(TripSeries(series_of(rows)), T0, T0 + 10))["cut_s"] == 5


def test_coupure_detectee_par_le_compteur_avant_la_quantite():
    """The fuel counter's rate first: still counter, cut-off, whatever the polled quantity of an older trip says."""
    rows = [(float(t), "rpm_can", 1500.0) for t in range(10)] + [(float(t), "fuel_qty_mg", 8.0) for t in range(10)]
    rows += [(float(t), "fuel_rate_cps", 0.0 if t < 3 else 5.0) for t in range(10)]
    assert kpis(Span(TripSeries(series_of(rows)), T0, T0 + 10))["cut_s"] == 3
    assert phases(Span(TripSeries(series_of(rows)), T0, T0 + 10))[0] == [0, 3, "cut"]


def test_paires_ponderees_par_le_temps():
    paires, vues = HeldValues.within([0.0, 10.0, 50.0], [1.0, 2.0, 3.0], 5.0, 60.0, cap=30.0)
    # 1 held from 5 to 10; 2 held 30 s at most; 3 from 50 to the end of the span.
    assert list(paires.pairs) == [(1.0, 5.0), (2.0, 30.0), (3.0, 10.0)] and vues == range(3)
    vide, vues = HeldValues.within([0.0], [1.0], 5.0, 5.0)
    assert vide.total == 0 and vues == range(1)
    assert HeldValues.within([], [], 5.0, 5.0)[1] == range(0)
    sans_plafond, _ = HeldValues.within([0.0, 40.0], [1.0, 2.0], 0.0, 100.0, cap=math.inf)
    assert list(sans_plafond.pairs) == [(1.0, 40.0), (2.0, 60.0)]


def test_centiles_par_cases_additionnables():
    cases = ValueBins.of([(10.0, 10.0), (20.0, 30.0), (21.0, 10.0)], 1.0)
    assert cases.cells == {10: 10.0, 20: 30.0, 21: 10.0}
    assert ValueBins.of([(0.3, 1.0)], 0.1).cells == {3: 1.0}  # no cell lost to rounding
    assert cases.quantile(0.1, 10.0, 21.0) == 10.5
    assert cases.quantile(0.5, 10.0, 21.0) == 20.5
    assert cases.quantile(0.95, 10.0, 21.0) == 21.0  # middle of the cell bounded by the true maximum
    assert cases.quantile(0.0, 10.2, 21.0) == 10.5
    assert ValueBins(1.0).quantile(0.5, 0.0, 1.0) is None
    assert ValueBins(1.0, {1: 1.0}).quantile(1.5, 0.0, 9.0) == 9.0  # beyond the total: the maximum
    cases.add(ValueBins(1.0, {20: 5.0, 30: 1.0}))
    assert cases.cells == {10: 10.0, 20: 35.0, 21: 10.0, 30: 1.0}


def test_stats_ponderees_situent_les_extremes():
    stats = stats_of([0.0, 10.0, 20.0], [5.0, 1.0, 9.0], 0.0, 30.0)
    assert (stats["min_ts"], stats["max_ts"]) == (10.0, 20.0)


def test_signaux_a_changement():
    sources = {"a": "can:5DE:H & 3", "b": "01:0C", "c": None}
    noms = TripSeries.on_change_among(RecordedSignal(name, None, None, source) for name, source in sources.items())
    assert noms == {"a"}
    assert TripSeries({}, noms).cap("a") == math.inf and TripSeries({}, noms).cap("b") == HOLD_CAP_SECONDS


# ------------------------------------------------------- over all trips ----

# A second trip in listen-only mode: broadcast frames, fuel from counter 66A, normal mode.
DIFFUSE = [
    *[(float(t), "rpm_can", 2000.0) for t in range(0, 121)],
    *[(float(t), "speed_can", 72.0) for t in range(0, 121)],
    *[(float(t), "torque_can", 100.0) for t in range(0, 121)],
    *[(float(t), "fuel_counter", float(t * 2 % 256)) for t in range(0, 121)],
    (0.0, "eco_mode", 2.0),
]
SANS_COMPTEUR = [r for r in TRAJET if r[1] != "fuel_counter"]
CHANGES_A = frozenset({"eco_mode", "pedal_pct", "trip_km", "trip_fuel_l", "fuel_counter"})
CHANGES_B = frozenset({"rpm_can", "speed_can", "torque_can", "fuel_counter", "eco_mode"})


def cumul(trajets, statuts=()):
    """The All trips page over these trips."""
    return summary(trajets, dict(statuts))


def deux_trajets():
    b = {name: ([t + 1000 for t in ts], vs) for name, (ts, vs) in series_of(DIFFUSE).items()}
    return [
        # A without its 66A counter: its fuel comes from the injected quantity.
        (
            described("A", T0, "a"),
            TripTotals.of(Span(TripSeries(series_of(SANS_COMPTEUR), CHANGES_A), T0, T0 + 60)),
        ),
        (
            described("B", T0 + 1000, "b"),
            TripTotals.of(Span(TripSeries(b, CHANGES_B), T0 + 1000, T0 + 1120)),
        ),
    ]


def test_cumul_des_indicateurs_de_deux_trajets():
    tout = cumul(deux_trajets())
    k = tout["totals"]
    assert k["trips"] == 2 and k["duration_s"] == 180 and k["moving_s"] == 170 and k["idle_s"] == 10
    assert k["distance_km"] == pytest.approx(0.5 + 2.4)
    assert k["avg_speed_moving"] == pytest.approx(2.9 / (170 / 3600))
    # Fuel: injected quantity for A (0.06 L), 240 counts of 66A for B.
    assert k["fuel_l"] == pytest.approx(0.06 + 240 * 0.080 / 1000)
    assert k["fuel_sources"] == {"injection": 1, "counter": 1} and k["fuel_km"] == pytest.approx(2.9)
    assert k["l100"] == pytest.approx(100 * k["fuel_l"] / 2.9)
    assert k["eco_share"] == pytest.approx(60 / 180)  # time-weighted: 60 s in eco out of 180
    assert [(r["id"], r["top_speed"], r["eco_known_s"]) for r in tout["trips"]] == [("A", 36.0, 60), ("B", 72.0, 120)]


def test_cumul_des_bandes_et_de_la_carte():
    tout = cumul(deux_trajets())
    vitesse = tout["histograms"]["speed"]
    assert sum(b["seconds"] for b in vitesse["bands"]) == 180 and vitesse["trips"] == 2
    assert {b["label"]: b["seconds"] for b in vitesse["bands"]}["70–90"] == 120
    assert vitesse["title"] == "Time by speed" and vitesse["unit"] == "km/h" and vitesse["type"] == "speed"
    assert tout["histograms"]["boost"]["trips"] == 1  # B has no boost
    carte = tout["heatmap"]
    assert carte["y_label"] == "Torque (Nm)" and carte["trips"] == 2
    assert sum(map(sum, carte["cells"])) == 180 and len(carte["cells"]) <= 16


def test_cumul_des_mesures_pondere_et_situe_les_extremes():
    trajets = deux_trajets()
    tout = cumul(trajets, {"torque_can": "unverified"})
    lignes = {r["id"]: r for r in tout["table"]}
    regime = lignes["rpm"]
    a = stats_of(*series_of(TRAJET)["rpm_can"], T0, T0 + 60)
    assert regime["mean"] == pytest.approx((a["mean"] * a["covered_s"] + 2000 * 120) / (a["covered_s"] + 120))
    assert regime["covered_s"] == pytest.approx(a["covered_s"] + 120)
    assert (regime["min"], regime["min_trip"], regime["min_t"]) == (800.0, "A", 0.0)
    assert (regime["max"], regime["max_trip"], regime["max_t"]) == (2000.0, "B", 0.0)
    couple = cumul([(described("C", T0 - 0.00049, "c"), trajets[0][1])])["table"]
    assert {r["id"]: r for r in couple}["rpm"]["max_t"] == 60.0  # to the thousandth, like the times sent to the page
    assert regime["trips"] == 2 and regime["stddev"] > a["stddev"]
    assert lignes["torque"]["status"] == "unverified" and lignes["rpm"]["status"] == ""
    assert lignes["boost"]["trips"] == 1 and lignes["boost"]["unit"] == "bar"
    assert "eco" not in lignes
    assert [r["id"] for r in tout["table"]] == [m["id"] for m in measures.MEASURES if m["id"] in lignes]


def test_cumul_sans_trajet():
    tout = cumul([])
    assert tout["totals"]["trips"] == 0 and tout["trips"] == [] and tout["table"] == []
    assert tout["heatmap"] is None and tout["totals"]["l100"] is None and tout["totals"]["fuel_l"] is None
    assert tout["totals"]["avg_speed_moving"] is None and tout["totals"]["eco_share"] is None


def test_cases_fines_de_la_carte_regroupees_sans_chevauchement():
    couple = EngineMap("torque")  # fine rows of 5 Nm
    cases = couple.fine_cells([1000.0, 1000.0, 2100.0, 100.0, None, 99999.0], [12.0, 13.0, -7.0, 50.0, 1.0, 0.0])
    assert cases == {(4, 2): 2, (8, -2): 1, (19, 0): 1}  # below 300 rpm or without a value: nothing
    carte = HeatMapPresenter().present(couple.of_cells(cases))
    assert (carte["y_min"], carte["y_step"], len(carte["cells"]), carte["max"]) == (-10.0, 5.0, 5, 2)
    assert carte["cells"][4][4] == 2 and carte["cells"][0][8] == 1
    large = HeatMapPresenter().present(couple.of_cells({(0, -9): 3, (1, 40): 4}))  # 50 fine cells: grouped by 4
    assert len(large["cells"]) == 13 and large["y_step"] == 20.0 and large["y_min"] == -45.0
    assert sum(map(sum, large["cells"])) == 7
    assert couple.of_cells({}) is None


SUIE = [(0.0, "soot_g", 5.0), (60.0, "soot_g", 5.5)]


@pytest.fixture
def garage(tmp_path, defs):
    session(tmp_path / "20261107T100000Z.sqlite", defs, TRAJET)
    session(tmp_path / "20261107T110000Z.sqlite", defs, [(t + 0.0, "speed_can", 54.0) for t in range(0, 121)] + SUIE)
    session(
        tmp_path / "20261107T120000Z.sqlite", defs, [(0.0, "rpm_can", 800.0), (5.0, "rpm_can", 800.0)]
    )  # stationary
    session(tmp_path / "20261107T130000Z.sqlite", defs, TRAJET, ended=False)  # incomplete
    return tmp_path


def test_stats_globales_sans_incomplet_ni_arret_calculees_une_fois(garage, defs, monkeypatch):
    magasin = SessionStore(garage, defs)
    assert {s["id"] for s in magasin.finished_trips()} == {"20261107T100000Z", "20261107T110000Z"}
    appels = compter_lectures(monkeypatch)
    tout = magasin.overall(magasin.finished_trips())
    assert tout["totals"]["trips"] == 2 and tout["totals"]["distance_km"] == pytest.approx(0.5 + 1.8)
    suie = {r["id"]: r for r in tout["table"]}["soot"]
    assert suie["status"] == "unverified" and suie["trips"] == 1  # status from the current definitions
    assert (suie["max"], suie["max_trip"], suie["max_t"]) == (5.5, "20261107T110000Z", 60.0)
    magasin.overall(magasin.finished_trips())
    assert len(appels) == 2  # one computation per trip, not per request


def test_stats_globales_reprennent_les_mesures_deja_en_memoire(garage, defs, monkeypatch):
    magasin = SessionStore(garage, defs)
    info = magasin.find("20261107T100000Z")
    appels = compter_lectures(monkeypatch)
    magasin.load_series(info)
    magasin.trip_totals(info)
    assert len(appels) == 1


def test_stats_globales_oublient_l_ancienne_version_d_un_trajet(garage, defs):
    magasin = SessionStore(garage, defs)
    avant = magasin.overall(magasin.finished_trips())
    session(garage / "20261107T110000Z.redecode.sqlite", defs, [(t + 0.0, "speed_can", 90.0) for t in range(0, 121)])
    apres = magasin.overall(magasin.finished_trips())
    assert apres["totals"]["distance_km"] == pytest.approx(avant["totals"]["distance_km"] + 1.2)
    assert len(magasin.actions.totals) == 2


# ------------------------------------------------------------------ fields not seen changing yet ----

PORTE = [(0.0, "passenger_door", 1.0), (5.0, "passenger_door", 2.0), (9.0, "passenger_door", 1.0)]


def test_champ_qui_ne_prend_qu_un_etat_valide_garde_son_statut(tmp_path, defs):
    # Unavailable (0) and invalid (3) around a wake-up: one valid state only.
    reveil = [(0.0, "passenger_door", 0.0), (1.0, "passenger_door", 1.0), (2.0, "passenger_door", 3.0)]
    session(tmp_path / "20261107T100000Z.sqlite", defs, reveil)
    magasin = SessionStore(tmp_path, defs)
    assert magasin.find("20261107T100000Z")["seen"] == []
    assert magasin.statuses() == defs.statuses() and defs.statuses()["passenger_door"] == "unseen"


def test_champ_vu_changer_dans_une_session_perd_son_statut_partout(tmp_path, defs):
    session(tmp_path / "20261107T100000Z.sqlite", defs, TRAJET)
    session(tmp_path / "20261107T120000Z.sqlite", defs, PORTE)  # stationary test: counts as well
    magasin = SessionStore(tmp_path, defs)
    assert magasin.find("20261107T120000Z")["seen"] == ["passenger_door"]
    assert magasin.statuses() == {n: s for n, s in defs.statuses().items() if n != "passenger_door"}
    catalogue = magasin.session_data(magasin.find("20261107T100000Z"))["catalog"]
    assert catalogue["passenger_door"]["status"] == "" and catalogue["tailgate"]["status"] == "unseen"
    tout = magasin.overall(magasin.finished_trips())
    assert tout["totals"]["trips"] == 1


def test_signal_sans_valeurs_valides_connues_compte_toute_valeur(tmp_path, defs, monkeypatch):
    monkeypatch.setattr(summary_reader, "VALID_RAW", {})
    session(tmp_path / "20261107T100000Z.sqlite", defs, [(0.0, "hood", 0.0), (1.0, "hood", 3.0)])
    assert SessionStore(tmp_path, defs).find("20261107T100000Z")["seen"] == ["hood"]


def test_sans_definitions_ni_statut_ni_champ_vu(tmp_path, defs):
    session(tmp_path / "20261107T100000Z.sqlite", defs, PORTE)
    magasin = SessionStore(tmp_path, None)
    assert magasin.find("20261107T100000Z")["seen"] == [] and magasin.statuses() == {}


def test_reponse_en_cache_suit_un_statut_leve_par_une_autre_session(tmp_path, defs):
    session(tmp_path / "20261107T100000Z.sqlite", defs, TRAJET)
    server = make_server(SessionStore(tmp_path, defs), "127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        chemin = f"/api/session/{SESSION_ID}/data"
        assert get_json(server, chemin)["catalog"]["passenger_door"]["status"] == "unseen"
        session(tmp_path / "20261107T120000Z.sqlite", defs, PORTE)
        assert get_json(server, chemin)["catalog"]["passenger_door"]["status"] == ""
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


def test_api_stats_globales(serveur, monkeypatch):
    data = get_json(serveur, "/api/overall")
    assert data["totals"]["trips"] == 1 and [t["id"] for t in data["trips"]] == [SESSION_ID]
    assert data["heatmap"]["y_label"] == "Torque (Nm)" and data["histograms"]["rpm"]["trips"] == 1
    assert sum(data["speed_hist"]) == 60
    assert data["trips"][0]["coolant_start"] == pytest.approx(60.0)  # first value of the trip, for the trips cloud
    vitesse = next(r for r in data["table"] if r["id"] == "speed")
    assert len(vitesse["shape"]) == 24 and sum(vitesse["shape"]) == pytest.approx(vitesse["covered_s"])
    appels = compter_lectures(monkeypatch)
    assert get_json(serveur, "/api/overall") == data
    assert appels == []


def test_chaque_page_est_connue_et_rendue():
    page = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    vue = (STATIC_DIR / "view.js").read_text(encoding="utf-8")
    style = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    scripts = "".join((STATIC_DIR / f"{nom}.js").read_text(encoding="utf-8") for nom in SCRIPTS)
    boutons = re.findall(r'data-page="([a-z]+)"', page)
    registre = re.search(r"const PAGE_VIEWS = \{\n(.*?)\n\};", vue, re.S).group(1)
    pages = re.findall(r"^  (\w+): \{ (draw|load): (\w+),", registre, re.M)
    assert boutons == ["dash", "meas", "stats"] and [p[0] for p in pages] == [*boutons, "diag"]  # diag: link icon
    for _, _, fonction in pages:
        assert re.search(rf"^(async )?function {fonction}\(view\)", scripts, re.M), fonction
    assert re.findall(r'data-scope="([a-z]+)"', page) == ["trip", "all"]
    assert '<span id="incomplete" hidden></span>' in page and "#incomplete::before" in style  # the incomplete mark
    # Old shared links: their tabs lead to the page that replaces them.
    assert 'OLD_TABS = { dashboard: "dash", charts: "meas", stats: "stats", diagnostics: "diag" }' in vue
    assert 'tab === "overall"' in vue


# ----------------------------------------------------- definitions ↔ interface ----


def test_chaque_signal_a_sa_place_dans_l_interface(defs):
    tous = {x.name for x in (*defs.signals, *defs.derived, *defs.broadcast)}
    sources = {src["s"] for m in measures.MEASURES for src in m["sources"]}
    assert tous - sources - measures.DIAGNOSTIC_ONLY == set()
    computed = {signal.name for signal in measures.COMPUTED_SIGNALS}
    assert tous >= measures.DIAGNOSTIC_ONLY and (sources - computed) <= tous


def test_chaque_mesure_a_un_type_connu_et_une_echelle_valide():
    types = {"speed", "rpm", "power", "pedal", "pressure", "fuel", "temperature", "neutral"}
    identifiants = [m["id"] for m in measures.MEASURES]
    assert len(identifiants) == len(set(identifiants))
    for mesure in measures.MEASURES:
        assert mesure["type"] in types, mesure["id"]
        if "range" in mesure:
            assert mesure["range"][0] < mesure["range"][1], mesure["id"]
    assert not hasattr(measures, "PANELS") and not hasattr(measures, "COCKPIT")


def test_statuts_apres_les_trajets_du_07_11(defs):
    statuts = defs.statuses()
    assert statuts["soot_g"] == "unverified" and statuts["regen_ok"] == "unverified"
    valides = ("fuel_qty_mg", "fuel_inj_lh", "torque_nm", "boost_mbar", "fuel_counter", "speed", "lat_g", "long_g")
    for valide in (*valides, "brake_pressure"):  # brake pressure: follows the pedal, labelled test at standstill
        assert valide not in statuts


def test_aucune_temperature_d_huile_ni_presentee_ni_interrogee(defs):
    """DID 2007 and PID 0x5C both follow the coolant: neither polled nor shown."""
    assert "oil" not in measures.MEASURE_BY_ID
    assert not {"oil_pid", "oil_temp"} & measures.DIAGNOSTIC_ONLY
    assert not {s.ident for s in defs.signals} & {0x5C, 0x2007}
    sources = {s["s"] for m in measures.MEASURES for s in m["sources"]}
    assert not sources & {"oil_pid", "oil_temp"}


def test_accelerations_et_frein_presentes():
    assert {"lat_g", "long_g"} <= set(measures.MEASURE_BY_ID)
    frein = measures.MEASURE_BY_ID["brake"]
    # Assumed scale: the raw value divided by two, capped at 100 %.
    assert frein["type"] == "pedal" and frein["unit"] == "%" and frein["cap"] == 100
    assert frein["sources"] == [{"s": "brake_pressure", "k": 0.5}] and "assumed" in frein["title"]
    mesure = MEASURE_BY_ID["brake"]
    assert mesure.scaled(mesure.sources[0], 80.0) == 40.0
    assert mesure.scaled(mesure.sources[0], 254.0) == 100
    assert MEASURE_BY_ID["rpm"].scaled(MeasureSource("rpm"), 900.0) == 900.0
    assert {"brake_switch", "yaw_rate"} <= {src["s"] for m in measures.MEASURES for src in m["sources"]}


def test_embrayage_lu_sur_le_contacteur_de_fond_de_course():
    embrayage = MEASURE_BY_ID["clutch"]
    source = embrayage.sources[0]
    assert source.signal == "clutch_full" and "floor switch" in embrayage.title and embrayage.group == "Pedals"
    assert embrayage.scaled(source, 1.0) == 0.0 and embrayage.scaled(source, 2.0) == 100.0
    # 3 = invalid on a Renault switch: the sample is skipped, as if not received.
    series = {"clutch_full": ([T0, T0 + 4, T0 + 5, T0 + 10], [1.0, 3.0, 2.0, 1.0])}
    assert columns(TripSeries(series).of_source(source)) == ([T0, T0 + 5, T0 + 10], [1.0, 2.0, 1.0])
    ligne = table(TripSeries(series, frozenset({"clutch_full"})), T0, T0 + 20)["clutch"]
    assert ligne["min"] == 0.0 and ligne["max"] == 100.0 and ligne["mean"] == pytest.approx(25.0)
    assert ligne["stddev"] == pytest.approx(43.30, abs=0.01)
    assert TripSeries({"clutch_full": ([T0], [3.0])}).source_of(embrayage) is None
    # Without invalid value, the series is the same object: nothing is copied.
    propre = {"clutch_full": ([T0], [2.0])}
    assert TripSeries(propre).of_source(source) is propre["clutch_full"]


def test_charge_calculee_avant_celle_du_calculateur():
    """Computed from the bus first; the PID for trips without those frames."""
    charge = MEASURE_BY_ID["load"]
    lue, calculee = ([T0], [30.0]), ([T0], [31.0])
    assert TripSeries({"load": lue, "load_can": calculee}).source_of(charge) == MeasureSource("load_can")
    assert TripSeries({"load": lue}).source_of(charge) == MeasureSource("load")


def test_valeurs_invalides_du_reservoir_et_des_scores_eco_ecartees():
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


def test_temoin_de_reserve_absent_du_tableau_de_bord():
    """The bus bit `fuel_low` is not the cluster's lamp: diagnostics only, neither a telltale nor a state."""
    dash, lampes = _dash_lamps()
    assert "fuel_low" not in dash and "fuel" not in {lampe[0] for lampe in lampes}
    assert "fuel_low" not in measures.MEASURE_BY_ID and "fuel_low" in measures.DIAGNOSTIC_ONLY


def test_eau_sans_l_octet_a_0xff_de_la_trame_5da():
    """0x5DA sends 0xFF (215 °C) at key-on and now and then: skipped, in the statistics as on the page."""
    source = MEASURE_BY_ID["coolant"].sources[0]  # the broadcast frame first: refreshed more often than the PID
    series = {"coolant_can": ([T0, T0 + 1, T0 + 5, T0 + 6], [215.0, 50.0, 215.0, 51.0])}
    assert columns(TripSeries(series).of_source(source)) == ([T0 + 1, T0 + 6], [50.0, 51.0])
    ligne = table(TripSeries(series, frozenset({"coolant_can"})), T0, T0 + 10)["coolant"]
    assert ligne["max"] == 51.0 and ligne["min"] == 50.0


def test_doublons_en_repli_et_signaux_ranges_par_groupe():
    assert measures.MEASURE_BY_ID["speed"]["sources"][-1] == {"s": "speed_displayed"}
    assert measures.MEASURE_BY_ID["battery"]["sources"][-1] == {"s": "battery"}
    # The broadcast frame first wherever a PID gives the same quantity.
    for mesure, trame in [
        ("speed", "speed_can"),
        ("rpm", "rpm_can"),
        ("torque", "torque_can"),
        ("coolant", "coolant_can"),
        ("ambient", "ambient_can"),
        ("battery", "battery_bcm"),
    ]:
        assert measures.MEASURE_BY_ID[mesure]["sources"][0]["s"] == trame
    # Every measure has a section, in the order of `GROUPS`; the States section holds the states only.
    groupes = [m["group"] for m in measures.MEASURES]
    assert list(dict.fromkeys(groupes)) == list(measures.GROUPS)
    assert groupes[:4] == ["Driving"] * 4 and measures.MEASURES[0]["id"] == "speed"
    for mesure in measures.MEASURES:
        assert (mesure["group"] == "States") == bool(mesure.get("state")), mesure["id"]
        if mesure.get("state"):
            assert mesure["labels"] and set(mesure.get("on", [])) <= set(mesure["labels"]), mesure["id"]
            # A value without a label (3 = invalid on a switch) is shown as unknown.
            assert mesure["sources"][0]["valid"] == tuple(mesure["labels"]), mesure["id"]
        else:
            assert "labels" not in mesure, mesure["id"]
    assert measures.MEASURE_BY_ID["eco"]["labels"] == {1: "Eco", 2: "Normal"}
    assert measures.MEASURE_BY_ID["brake_vacuum"]["sources"] == [{"s": "brake_vacuum_kpa", "k": 0.01}]


def test_les_etats_restent_hors_des_statistiques():
    series = {"reverse_gear": ([T0], [2.0]), "steering_angle": ([T0, T0 + 5], [-10.0, 30.0])}
    lignes = table(TripSeries(series), T0, T0 + 10)
    assert "reverse" not in lignes and lignes["steering_angle"]["max"] == 30.0


def test_frein_plafonne_dans_les_statistiques():
    # 5 s at 30 %, then 15 s above the ceiling: median and mean capped too.
    series = {"brake_pressure": ([T0, T0 + 5], [60.0, 250.0])}
    lignes = table(TripSeries(series), T0, T0 + 20)
    assert lignes["brake"]["min"] == 30.0 and lignes["brake"]["max"] == 100
    assert lignes["brake"]["median"] == 100 and lignes["brake"]["mean"] == 100


def test_22bd_n_est_plus_interroge(defs):
    assert "eco_request" not in {s.name for s in defs.signals}


def test_debit_du_compteur_converti_en_litres_par_heure():
    source = next(s for s in measures.MEASURE_BY_ID["fuel_lh"]["sources"] if s["s"] == RATE_SIGNAL)
    assert source["k"] == pytest.approx(0.288)


def test_une_mesure_prend_sa_premiere_source_presente():
    mesure = MEASURE_BY_ID["boost"]
    assert TripSeries({"boost_kpa": ([1.0], [50.0])}).source_of(mesure).signal == "boost_kpa"
    assert (
        TripSeries({"boost_kpa": ([1.0], [50.0]), "boost_rel_bar": ([1.0], [0.5])}).source_of(mesure).signal
        == "boost_rel_bar"
    )
    assert TripSeries({"boost_rel_bar": ([], [])}).source_of(mesure) is None


def test_la_pression_d_admission_affichee_est_relative(defs):
    for mesure in ("boost", "boost_sp"):
        for source in measures.MEASURE_BY_ID[mesure]["sources"]:
            assert source["s"] in {"boost_rel_bar", "boost_sp_rel_bar", "boost_kpa"}
    derives = {d.name: d.formula for d in defs.derived}
    assert derives["boost_rel_bar"]({"boost_mbar": 2365.0, "baro_kpa": 99.0}) == pytest.approx(1.375)
    assert derives["boost_sp_rel_bar"]({"boost_sp_hpa": 990.0, "baro_kpa": 99.0}) == pytest.approx(0.0)


def test_une_unite_par_type_de_mesure():
    unites: dict[str, set[str]] = {}
    for mesure in measures.MEASURES:
        unites.setdefault(mesure["type"], set()).add(mesure["unit"])
    assert unites["pressure"] == {"bar"} and unites["temperature"] == {"°C"} and unites["pedal"] == {"%"}


def test_chaque_type_de_mesure_a_sa_couleur():
    feuille = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    dessin = (STATIC_DIR / "plot.js").read_text(encoding="utf-8")
    for type_ in {m["type"] for m in measures.MEASURES}:
        assert f"--c-{type_}:" in feuille and f'[data-g="{type_}"]' in feuille, type_
        assert f'"{type_}"' in dessin.split("const TYPES = ", 1)[1].split("\n", 1)[0], type_


def test_tableau_de_bord_et_page_des_mesures_designent_des_mesures_existantes():
    dash = (STATIC_DIR / "dash.js").read_text(encoding="utf-8")
    base = (STATIC_DIR / "base.js").read_text(encoding="utf-8")
    connues = set(measures.MEASURE_BY_ID)
    choix = re.search(r"const PICK = \{(.*?)\};", dash, re.S).group(1)
    for ident in re.findall(r'"([a-z_0-9]+)"', choix):
        assert ident in connues, ident
    # The Measures page follows the catalogue sections: no list of its own to keep in step.
    assert "MEAS_ORDER" not in dash and "measure.group" in dash
    icones = re.search(r"const MEASURE_ICON = \{(.*?)\};", base, re.S).group(1)
    assert set(re.findall(r"\b([a-z_0-9]+): ", icones)) <= connues
    assert "CLUTCH" not in base and "STATE_LABEL" not in base


def test_chaque_etat_a_une_icone_dessinee():
    base = (STATIC_DIR / "base.js").read_text(encoding="utf-8")
    dessinees = set(re.findall(r"^  (\w+): '<", re.search(r"const ICONS = \{(.*?)\n\};", base, re.S).group(1), re.M))
    table = re.search(r"const MEASURE_ICON = \{(.*?)\};", base, re.S).group(1)
    icones = dict(re.findall(r"\b([a-z_0-9]+): \"(\w+)\"", table))
    etats = {m["id"] for m in measures.MEASURES if m.get("state")}
    assert etats <= set(icones), etats - set(icones)
    assert set(icones.values()) <= dessinees, set(icones.values()) - dessinees


# ----------------------------------------------------------------- sessions ----


def test_liste_prefere_le_recalcul_et_ignore_les_bases_illisibles(store):
    sessions = store.list_sessions()
    assert [s["id"] for s in sessions][0:1] and "20261107T070000Z" not in {s["id"] for s in sessions}
    principal = store.find("20261107T100000Z")
    assert principal["file"].endswith(".redecode.sqlite") and principal["redecoded"]
    assert store.find("20261107T080000Z")["samples"] == 0
    assert store.find("inconnu") is None
    assert not principal["incomplete"] and not principal["stale_defs"]


def test_liste_dossier_absent(tmp_path, defs):
    assert SessionStore(tmp_path / "absent", defs).list_sessions() == []


def test_definitions_anciennes_signalees(racine, defs):
    db = sqlite3.connect(racine / "20261107T090000Z.sqlite")
    db.execute("UPDATE session SET defs_version = 'vieux'")
    db.commit()
    db.close()
    assert SessionStore(racine, defs).find("20261107T090000Z")["stale_defs"]


def test_session_sans_definitions_chargees(racine):
    magasin = SessionStore(racine)
    info = magasin.find("20261107T100000Z")
    assert not info["stale_defs"]
    assert magasin.session_data(info)["catalog"][RATE_SIGNAL]["status"] == ""


def test_session_sans_fin_incomplete_quel_que_soit_son_age(tmp_path, defs):
    db = session(tmp_path / "20261107T110000Z.sqlite", defs, TRAJET[:10], ended=False)
    assert SessionStore(tmp_path, defs).find("20261107T110000Z")["incomplete"]
    vieux = time.time() - 1000
    for nom in os.listdir(tmp_path):
        os.utime(tmp_path / nom, (vieux, vieux))
    assert SessionStore(tmp_path, defs).find("20261107T110000Z")["incomplete"]
    db.close()


def test_en_cours_prioritaire_sur_un_ancien_recalcul(tmp_path, defs):
    session(tmp_path / "20261107T110000Z.redecode.sqlite", defs, TRAJET[:5], mode="redecode")
    db = session(tmp_path / "20261107T110000Z.sqlite", defs, TRAJET[:10], ended=False)
    assert SessionStore(tmp_path, defs).find("20261107T110000Z")["file"] == "20261107T110000Z.sqlite"
    db.close()


def test_cache_de_description_pour_session_finie(store):
    def trouver(session_id):
        return store.actions.list_trips.execute().find(session_id)

    assert trouver("20261107T100000Z") is trouver("20261107T100000Z")


def test_ouverture_en_lecture_seule(racine):
    with TripDatabase(racine / "20261107T090000Z.sqlite") as db, pytest.raises(sqlite3.OperationalError):
        db._db.execute("DELETE FROM sample")


def test_journal_brut_indique(racine, defs):
    (racine / "20261107T090000Z.log").write_text("")
    magasin = SessionStore(racine, defs)
    assert magasin.find("20261107T090000Z")["raw_path"].endswith(".log")
    assert magasin.find("20261107T100000Z")["raw_path"] is None


# -------------------------------------------------------------------- server ----


@pytest.mark.parametrize("chemin", ["/", "/app.js", "/dash.js", "/plot.js", "/stats.js", "/style.css"])
def test_fichiers_de_l_interface(serveur, chemin):
    status, body, _ = get(serveur, chemin)
    assert status == 200 and body


@pytest.mark.parametrize(
    "chemin", ["/video.js", "/compare.js", "/uPlot.iife.min.js", "/api/compare?a=x&b=y", "/api/video"]
)
def test_comparaison_et_video_retirees(serveur, chemin):
    assert get(serveur, chemin)[0] == 404


def test_interface_sans_ressource_externe():
    """No network in the car: everything must be served locally."""
    page = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    scripts = [p.read_text(encoding="utf-8") for p in STATIC_DIR.glob("*.js")]
    assert len(scripts) == len(SCRIPTS) == 13
    for texte in (page, *scripts):
        assert "http://" not in texte and "https://" not in texte


def test_logo_dans_l_en_tete_et_en_icone_d_onglet(serveur):
    """The rev counter: needle in the accent, the rest in the ink of the theme (of the browser for the tab icon)."""
    page = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert '<link rel="icon" href="/logo.svg" type="image/svg+xml">' in page
    assert '<span class="brand"><svg class="logo"' in page
    status, corps, kind = get(serveur, "/logo.svg")
    assert (status, kind) == (200, "image/svg+xml")
    assert corps.startswith(b"<svg") and b"prefers-color-scheme:dark" in corps


def test_chaque_script_de_la_page_est_servi():
    page = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    chemins = re.findall(r'<script src="([^"]+)"', page)
    for chemin in chemins:
        assert chemin in STATIC_FILES
        assert (STATIC_DIR / STATIC_FILES[chemin][0]).is_file()
    assert chemins == [f"/{nom}.js" for nom in SCRIPTS]
    assert page.index('"/base.js"') < page.index('"/plot.js"') < page.index('"/view.js"') < page.index('"/app.js"')


def test_chemin_hors_interface_refuse(serveur):
    assert get(serveur, "/../definitions.yaml")[0] == 404
    assert get(serveur, "/dash.py")[0] == 404


def test_hote_etranger_refuse(serveur):
    status, _, _ = get(serveur, "/api/sessions", host="evil.example")
    assert status == 403
    assert get(serveur, "/api/sessions", host="localhost:8765")[0] == 200


def test_ecoute_tailscale_ne_repond_qu_aux_noms_donnes(store):
    server = make_server(store, "127.0.0.2", 0, ("nas.exemple.ts.net",))
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        assert get(server, "/api/sessions", host="nas.exemple.ts.net:30130", address="127.0.0.2")[0] == 200
        assert get(server, "/api/sessions", host="127.0.0.2:30130", address="127.0.0.2")[0] == 200
        assert get(server, "/api/sessions", host="pirate.example:30130", address="127.0.0.2")[0] == 403
    finally:
        server.shutdown()
        server.server_close()


def test_ecoute_sur_autre_adresse_ne_filtre_pas(store):
    server = make_server(store, "0.0.0.0", 0)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        assert get(server, "/api/sessions", host="192.168.1.20:8765")[0] == 200
    finally:
        server.shutdown()
        server.server_close()


def test_api_sessions(serveur):
    data = get_json(serveur, "/api/sessions")
    assert data["defs_version"] and data["measures"] and set(data) == {"sessions", "defs_version", "measures"}
    assert "20261107T100000Z" in {x["id"] for x in data["sessions"]}
    assert {m["id"]: m for m in data["measures"]}["brake"]["cap"] == 100


@pytest.mark.parametrize("methode", ["POST", "DELETE"])
def test_serveur_en_lecture_seule(serveur, methode):
    conn = http.client.HTTPConnection("127.0.0.1", serveur.server_address[1], timeout=5)
    conn.request(methode, "/api/sessions", body=b"{}")
    response = conn.getresponse()
    assert response.status == 405 and json.loads(response.read()) == {"error": "method not allowed"}
    conn.close()


def test_api_donnees(serveur):
    data = get_json(serveur, "/api/session/20261107T100000Z/data")
    assert data["t0"] == T0 and data["signals"]["rpm_can"]["t"][:3] == [0, 1000, 1000]  # ms since the point before
    assert data["signals"]["rpm_can"]["v"][0] == 800 and data["signals"]["rpm_can"]["p"] == 0
    assert RATE_SIGNAL in data["signals"]
    assert data["catalog"]["soot_g"]["status"] == "unverified"


def test_api_statistiques_entiere_et_portion(serveur):
    entiere = get_json(serveur, "/api/session/20261107T100000Z/stats")
    assert entiere["kpis"]["duration_s"] == 60
    lignes = {r["id"]: r for r in entiere["table"]}
    assert lignes["rpm"]["max"] == 1400.0 and lignes["rpm"]["unit"] == "rpm" and lignes["rpm"]["type"] == "rpm"
    assert lignes["boost"]["mean"] == pytest.approx(0.5) and lignes["boost"]["unit"] == "bar"
    assert lignes["boost"]["name"] == "boost_rel_bar"  # and a single line, not map_kpa or boost_kpa as well
    assert lignes["pedal"]["covered_s"] == 60.0  # on-change signal: held to the end
    assert "eco" not in lignes
    assert sum(b["seconds"] for b in entiere["histograms"]["speed"]["bands"]) == 60
    assert entiere["heatmap"]["y_label"] == "Torque (Nm)"
    assert sum(b["seconds"] for b in entiere["histograms"]["boost"]["bands"]) == 60
    assert entiere["histograms"]["boost"]["bands"][3]["label"] == "0.4–0.6"
    assert entiere["phases"][0] == [0, 10, "idle"] and sum(r[1] for r in entiere["phases"]) == 60
    assert entiere["speed_hist"] == [10.0, 0, 0, 0, 0, 0, 0, 50.0] and entiere["gg"] is None
    assert sum(lignes["rpm"]["shape"]) == pytest.approx(lignes["rpm"]["covered_s"])
    portion = get_json(serveur, "/api/session/20261107T100000Z/stats?from=20&to=30")
    assert portion["kpis"]["duration_s"] == 10 and portion["from"] == 20.0
    assert {r["id"]: r for r in portion["table"]}["rpm"]["max"] == 1100.0


@pytest.mark.parametrize("requete", ["from=abc", "to=nan", "from=-5&to=1e9", "from=30&to=20"])
def test_api_statistiques_bornes_invalides_tolerees(serveur, requete):
    assert get(serveur, f"/api/session/20261107T100000Z/stats?{requete}")[0] == 200


def test_api_statistiques_session_vide(serveur):
    data = get_json(serveur, "/api/session/20261107T080000Z/stats")
    assert data["table"] == [] and data["heatmap"] is None and data["kpis"]["duration_s"] == 0


def test_api_evenements_viennent_de_la_session_d_origine(serveur):
    data = get_json(serveur, "/api/session/20261107T100000Z/events")
    assert data["counts"]["miss"] == 2
    lignes = {s["name"]: s for s in data["signals"]}
    assert lignes["map_kpa"]["misses"] == 2 and lignes["map_kpa"]["rate"] == pytest.approx(61 / 60)
    assert lignes["eco_mode"]["rate"] is None
    assert data["events"][0]["kind"] == "miss"


def test_les_libelles_viennent_des_definitions_actuelles(tmp_path, defs):
    chemin = tmp_path / "20261107T100000Z.sqlite"
    session(chemin, defs, [(0.0, "rpm_can", 800.0)])
    db = sqlite3.connect(chemin)
    db.execute("UPDATE signal SET label = 'Régime', unit = 'tr/min' WHERE name = 'rpm_can'")
    db.execute("INSERT INTO signal VALUES ('ancien', 'Ancien signal', 'x', '01:00')")
    db.commit()
    db.close()
    magasin = SessionStore(tmp_path, defs)
    catalogue = magasin.session_data(magasin.find("20261107T100000Z"))["catalog"]
    assert catalogue["rpm_can"]["label"] == "Engine speed (CAN)" and catalogue["rpm_can"]["unit"] == "rpm"
    assert catalogue["ancien"]["label"] == "Ancien signal"  # removed from the definitions: what is known is kept


def test_api_statistiques_situent_les_extremes(serveur):
    lignes = {r["id"]: r for r in get_json(serveur, "/api/session/20261107T100000Z/stats")["table"]}
    regime = lignes["rpm"]
    assert (regime["min_t"], regime["max_t"]) == (0.0, 60.0)  # in seconds since the start: the page jumps there
    assert "min_ts" not in regime and regime["p05"] <= regime["median"] <= regime["p95"]
    portion = {r["id"]: r for r in get_json(serveur, "/api/session/20261107T100000Z/stats?from=20&to=30")["table"]}
    assert (portion["rpm"]["min_t"], portion["rpm"]["max_t"]) == (20.0, 30.0)


@pytest.mark.parametrize(
    "chemin",
    [
        "/api/session/inconnu/data",
        "/api/compare?a=x&b=y",
        "/api/compare",
        "/api/inconnu",
        "/api/session/x/autre",
        "/api/session/20261107T100000Z/live",
        "/api/session/20261107T100000Z/counts",
    ],
)
def test_api_introuvable(serveur, chemin):
    assert get(serveur, chemin)[0] == 404


# ---------------------------------------------------------------------- CLI ----


def test_commande_dash(monkeypatch, tmp_path, capsys):
    arrete = []

    class FauxServeur:
        server_address = ("127.0.0.1", 8765)

        def serve_forever(self):
            raise KeyboardInterrupt

        def server_close(self):
            arrete.append(True)

    monkeypatch.setattr(DashboardApp, "server", lambda *args, **kwargs: FauxServeur())
    assert cli.main(["dash", "--out", str(tmp_path)]) == 0
    assert "http://127.0.0.1:8765/" in capsys.readouterr().out and arrete


def test_commande_dash_sans_interface(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(viewing_commands, "STATIC_DIR", tmp_path)
    assert cli.main(["dash", "--out", str(tmp_path)]) == 2
    assert "interface" in capsys.readouterr().err


def test_redecode_ecraser(tmp_path, capsys):
    brut = tmp_path / "s.log"
    brut.write_text("(1000000.000000) can0 5DE#0000000000000041\n")
    cible = tmp_path / "s.redecode.sqlite"
    assert cli.main(["redecode", str(brut)]) == 0
    assert cli.main(["redecode", str(brut)]) == 2  # without the option: refused
    assert cli.main(["redecode", "--overwrite", str(brut)]) == 0
    assert cible.exists()
    capsys.readouterr()


def test_redecode_ecraser_refuse_une_session_d_origine(tmp_path, capsys):
    brut = tmp_path / "s.log"
    brut.write_text("(1000000.000000) can0 5DE#0000000000000041\n")
    origine = tmp_path / "s.sqlite"
    origine.write_text("précieux")
    assert cli.main(["redecode", "--overwrite", str(brut), "--out", str(origine)]) == 2
    assert origine.read_text() == "précieux"
    assert "--overwrite" in capsys.readouterr().err


def test_puissance_en_chevaux():
    mesure = measures.MEASURE_BY_ID["power"]
    assert mesure["unit"] == "hp" and mesure["sources"] == [{"s": "power_kw", "k": measures.KW_TO_METRIC_HP}]
    assert 66 * mesure["sources"][0]["k"] == pytest.approx(90, abs=0.5)  # engine data sheet: 66 kW, 90 hp
    # Dashboard: power and torque each have their gauge, the torque one with the requested torque.
    dash = (STATIC_DIR / "dash.js").read_text(encoding="utf-8")
    assert 'gauge("power", "bipolar", "Power", { "data-m": "power" })' in dash
    assert '"data-m": "torque", "data-ref": "requested_torque"' in dash


def test_titre_de_la_page():
    assert "<title>dCipher</title>" in (STATIC_DIR / "index.html").read_text(encoding="utf-8")


def test_polices_embarquees_avec_licence():
    assert "SIL Open Font License" in (STATIC_DIR / "B612.LICENSE").read_text(encoding="utf-8")
    assert not list(STATIC_DIR.glob("uPlot*"))  # home-made canvas drawing: no more library


def test_pid_en_double_d_une_trame_ni_interroge_ni_affiche(defs):
    """Engine speed, speed, torque, coolant, ambient, pedal: the bus carries them, more often than a poll."""
    sources = {src["s"] for m in measures.MEASURES for src in m["sources"]}
    retires = {"rpm", "speed", "torque_nm", "rpm_ddt", "coolant", "ambient_temp", "pedal", "fuel_level"}
    assert not retires & sources and not retires & measures.DIAGNOSTIC_ONLY
    assert not retires & {s.name for s in defs.signals}


# ------------------------------------------------------- cache and compression ----

SESSION_ID = "20261107T100000Z"
DONNEES = f"/api/session/{SESSION_ID}/data"


def demande(server, chemin, **entetes):
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    conn.request("GET", chemin, headers={k.replace("_", "-"): v for k, v in entetes.items()})
    response = conn.getresponse()
    corps = response.read()
    conn.close()
    return response, corps


def compter_lectures(monkeypatch):
    appels = []
    lire = SqliteTripRepository._read_series
    monkeypatch.setattr(
        SqliteTripRepository, "_read_series", lambda self, trip: appels.append(trip.file) or lire(self, trip)
    )
    return appels


@pytest.mark.parametrize("chemin", ["/app.js", "/style.css", DONNEES, "/api/sessions"])
def test_compression_si_le_navigateur_l_accepte(serveur, chemin):
    brut, attendu = demande(serveur, chemin)
    assert brut.getheader("Content-Encoding") is None and brut.getheader("Vary") == "Accept-Encoding"
    compresse, corps = demande(serveur, chemin, Accept_Encoding="gzip, deflate")
    assert compresse.getheader("Content-Encoding") == "gzip" and len(corps) < len(attendu)
    assert gzip.decompress(corps) == attendu
    assert compresse.getheader("ETag") != brut.getheader("ETag")  # two representations, two hashes


def test_petite_reponse_non_compressee(serveur):
    reponse, corps = demande(serveur, "/api/session/inconnue/data", Accept_Encoding="gzip")
    assert reponse.status == 404 and reponse.getheader("Content-Encoding") is None and json.loads(corps)


@pytest.mark.parametrize("encodage", ["identity", "gzip"])
@pytest.mark.parametrize("chemin", ["/app.js", DONNEES])
def test_navigateur_a_jour_recoit_304(serveur, chemin, encodage):
    premiere, _ = demande(serveur, chemin, Accept_Encoding=encodage)
    assert premiere.getheader("Cache-Control") == "no-cache"
    reponse, corps = demande(serveur, chemin, Accept_Encoding=encodage, If_None_Match=premiere.getheader("ETag"))
    assert reponse.status == 304 and corps == b"" and reponse.getheader("ETag") == premiere.getheader("ETag")


def test_empreinte_perimee_renvoie_le_contenu(serveur):
    reponse, corps = demande(serveur, "/app.js", If_None_Match='"autre"')
    assert reponse.status == 200 and corps


def test_erreur_jamais_en_304(serveur):
    premiere, _ = demande(serveur, "/api/session/inconnue/data")
    assert premiere.status == 404 and premiere.getheader("ETag") is None  # nothing to revalidate
    reponse, _ = demande(serveur, "/api/session/inconnue/data", If_None_Match='"x"')
    assert reponse.status == 404


def test_trajet_termine_calcule_une_seule_fois(serveur, monkeypatch):
    appels = compter_lectures(monkeypatch)
    premier = demande(serveur, DONNEES)[1]
    assert demande(serveur, DONNEES)[1] == premier
    assert demande(serveur, f"/api/session/{SESSION_ID}/stats")[0].status == 200  # same measures: already in memory
    assert len(appels) == 1


def test_stats_par_portion_gardees_separement(serveur):
    entier = get_json(serveur, f"/api/session/{SESSION_ID}/stats")
    portion = get_json(serveur, f"/api/session/{SESSION_ID}/stats?from=10&to=20")
    assert entier["to"] != portion["to"]
    assert get_json(serveur, f"/api/session/{SESSION_ID}/stats?from=10&to=20") == portion


def test_trajet_recalcule_jamais_servi_depuis_l_ancien_cache(tmp_path, defs):
    chemin = tmp_path / "20261107T100000Z.redecode.sqlite"
    session(chemin, defs, TRAJET[:40], mode="redecode")
    magasin = SessionStore(tmp_path, defs)
    server = make_server(magasin, "127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        avant = get_json(server, f"/api/session/{SESSION_ID}/data")
        for fichier in tmp_path.glob("*.sqlite*"):
            fichier.unlink()
        session(chemin, defs, TRAJET, mode="redecode")
        apres = get_json(server, f"/api/session/{SESSION_ID}/data")
        assert apres["session"]["samples"] > avant["session"]["samples"]
        assert apres["session"]["stamp"] != avant["session"]["stamp"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


def test_trajet_incomplet_relu_quand_il_change(tmp_path, defs, monkeypatch):
    db = session(tmp_path / "20261107T100000Z.sqlite", defs, TRAJET[:10], ended=False)
    magasin = SessionStore(tmp_path, defs)
    info = magasin.find(SESSION_ID)
    assert info["incomplete"] and magasin.finished_trips() == ()
    assert not magasin.cache.json_path(info["file"], "info").exists()  # never stored on disk
    appels = compter_lectures(monkeypatch)
    server = make_server(magasin, "127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        avant = get_json(server, f"/api/session/{SESSION_ID}/data")
        assert avant["session"]["incomplete"]
        get_json(server, f"/api/session/{SESSION_ID}/data")
        assert len(appels) == 1  # same version: read once
        db.add([Sample(T0 + 200.0, "speed_can", 30.0)], [])
        db.commit()
        apres = get_json(server, f"/api/session/{SESSION_ID}/data")
        assert apres["session"]["stamp"] != avant["session"]["stamp"] and len(appels) == 2
        db.close(ended_utc="2026-11-07T10:05:00+00:00")
        assert not get_json(server, f"/api/session/{SESSION_ID}/data")["session"]["incomplete"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


def test_centiles_du_cumul():
    lignes = {r["id"]: r for r in cumul(deux_trajets())["table"]}
    regime = lignes["rpm"]
    # A: 800 to 1,390 rpm, one second each; B: 2,000 rpm for 120 s. 25 rpm cells.
    assert regime["median"] == 2000.0 and regime["p95"] == 2000.0
    assert regime["p05"] == 887.5  # 9th second of A: 880 rpm, middle of its cell
    assert lignes["speed"]["p05"] <= lignes["speed"]["median"] <= lignes["speed"]["p95"]


def test_mesures_en_memoire_bornees(store, monkeypatch):
    monkeypatch.setattr(series_cache, "MAX_CACHED_SERIES", 1)
    premier, second = store.find("20261107T100000Z"), store.find("20261107T090000Z")
    appels = compter_lectures(monkeypatch)
    store.load_series(premier)
    store.load_series(premier)  # the most recent one stays
    assert len(appels) == 1
    store.load_series(second)
    store.load_series(premier)  # the first one was removed
    assert len(appels) == 3


def test_cache_de_reponses_borne_en_octets():
    cache = ResponseCache(max_bytes=300)
    calculs = []

    def corps(nom):
        calculs.append(nom)
        return Response(nom.encode() * 50)  # 50 to 100 bytes: below the compression threshold

    cache.fetch(("a",), lambda: corps("a"))
    cache.fetch(("b",), lambda: corps("b"))
    cache.fetch(("a",), lambda: corps("a"))  # already there: becomes the most recent
    assert calculs == ["a", "b"] and cache.size == 100
    cache.fetch(("gros",), lambda: Response(b"x" * 280))
    assert cache.size <= 300
    cache.fetch(("a",), lambda: corps("a"))
    assert calculs == ["a", "b", "a"]  # removed for lack of room


def test_reponse_trop_grosse_pour_le_cache_servie_quand_meme():
    cache = ResponseCache(max_bytes=10)
    assert cache.fetch(("x",), lambda: Response(b"y" * 50)).body == b"y" * 50
    assert cache.size == 0


def test_calcul_concurrent_ne_fausse_pas_la_taille():
    cache = ResponseCache()
    cache.fetch(("a",), lambda: cache.fetch(("a",), lambda: Response(b"x" * 10)))
    assert cache.size == 10


def test_seule_la_forme_compressee_reste_en_memoire():
    cache = ResponseCache()
    gardee = cache.fetch(("a",), lambda: Response.hashed(b"x" * 5000, "text/plain", 6))
    assert gardee.body == b"" and cache.size == len(gardee.gz) < 5000


def test_fichier_statique_relu_s_il_change(store, tmp_path):
    interface = tmp_path / "interface"
    interface.mkdir()
    (interface / "app.js").write_text("premier")
    with en_service(make_server(store, static=interface)) as server:
        assert demande(server, "/app.js")[1] == b"premier"
        (interface / "app.js").write_text("nouveau contenu")
        assert demande(server, "/app.js")[1] == b"nouveau contenu"


def test_gros_fichier_compresse_une_fois():
    charge = Response.hashed(b"a" * 5000, "text/plain", 6)
    assert charge.gz is not None and len(charge.gz) < 5000
    assert charge.size() == 5000 + len(charge.gz)
    assert Response.hashed(b"a" * 5000, "text/plain", None).gz is None
    assert Response.hashed(b"a" * 10, "text/plain", 6).gz is None
    assert (
        Response.hashed(b"a", "x", 6).etag
        == Response.hashed(b"a", "x", None).etag
        != Response.hashed(b"b", "x", 6).etag
    )


def test_pistes_sans_bibliotheque_et_dessinees_par_couches():
    """Track background (grid, curves) kept off-screen: each frame only redraws cursor and selection."""
    dessin = (STATIC_DIR / "plot.js").read_text(encoding="utf-8")
    assert "canvas._base" in dessin and "if (canvas._key !== key) { drawStripBase(" in dessin
    assert "new ResizeObserver(" in dessin  # sizes observed, never read on each frame
    vue = (STATIC_DIR / "view.js").read_text(encoding="utf-8")
    assert "uPlot" not in dessin + vue and 'addEventListener("dblclick", resetZoom)' in (
        STATIC_DIR / "app.js"
    ).read_text(encoding="utf-8")


# ------------------------------------------------------- monitor and themes ----


def test_une_seule_piste_sur_telephone():
    """On a phone, only the last chosen track stays below the gauges."""
    feuille = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    telephone = feuille[feuille.index("@media (max-width: 600px) {\n") :]
    assert (
        ".a-strips .strip { display: none;" in telephone and ".a-strips .strip:last-child { display: grid;" in telephone
    )
    assert (
        ".meas { grid-template-columns: repeat(2, minmax(0, 1fr)); grid-auto-rows: 9.5em; overflow: auto;" in telephone
    )


def test_telephone_jauges_lisibles_et_defilement():
    """Phone, portrait or landscape: gauges keep a fixed height and the page scrolls instead of squashing them."""
    feuille = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    portrait = feuille[feuille.index("@media (max-width: 600px) {\n") :].split("\n}", 1)[0]
    gauges = ".a-gauges { grid-template-columns: repeat(2, minmax(0, 1fr)); grid-template-rows: repeat(4, 12em);"
    assert gauges in portrait
    assert ".a-cluster { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);" in portrait
    assert ".a-trip, .a-tt { grid-column: 1 / -1; }" in portrait
    assert "grid-auto-rows: max-content; overflow-y: auto; }" in portrait
    paysage = feuille[feuille.index("@media (max-height: 500px) and (min-width: 601px) {\n") :].split("\n}", 1)[0]
    assert ".a-gauges { grid-template-rows: repeat(2, 11.5em); }" in paysage
    for regle in (".a-grid {", ".meas {", ".all {"):
        bloc = paysage[paysage.index(regle) :].split("}", 1)[0]
        assert "overflow" in bloc, regle
    # Comes after the tablet block, which it overrides at equal specificity.
    assert feuille.index("@media (max-height: 500px)") > feuille.index("@media (max-width: 1100px)")


def test_ecran_tactile():
    """iOS: no text inflation in landscape, no hover state stuck after a tap, swiping over a curve scrolls."""
    feuille = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    assert "-webkit-text-size-adjust: 100%" in feuille
    survol = feuille[feuille.index("@media (hover: hover) {") :].split("\n}", 1)[0]
    hors_survol = feuille.replace(survol, "")
    assert ":hover" not in hors_survol and '.trip:not([aria-current="true"]):hover' in survol
    for regle in (".strip canvas {", ".mc canvas {"):
        assert "touch-action: pan-y;" in feuille[feuille.index(regle) :].split("}", 1)[0], regle
    base = (STATIC_DIR / "base.js").read_text(encoding="utf-8")
    assert '"mouseover"' not in base and 'if (event.pointerType === "touch") return;' in base
    app = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert '"pointercancel", onPointerCancel' in app  # a swipe taken over by scrolling does not jump in time


def test_bureau_sans_defilement():
    feuille = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    corps = feuille[feuille.index("body {") :].split("}", 1)[0]
    assert "overflow: hidden" in corps and "height: 100dvh" in corps
    assert ".all { flex: 1; min-height: 0; overflow: hidden;" in feuille


def test_theme_sombre_redefinit_chaque_couleur():
    """Dark theme: each light theme colour is redefined, otherwise dark text would stay on a dark background."""
    feuille = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    blocs = re.findall(r":root[^{]*\{([^}]*)\}", feuille)

    def couleurs(bloc):  # fonts (in quotes) do not change with the theme
        return {nom for nom, valeur in re.findall(r"--([\w-]+):\s*([^;]+);", bloc) if '"' not in valeur}

    clair = couleurs(blocs[0])
    assert {"bg", "surface", "ink", "ink3", "c-speed", "c-temperature", "alert"} <= clair
    assert couleurs(blocs[1]) == clair and couleurs(blocs[2]) == clair  # system preference, then explicit choice
    assert '@media (prefers-color-scheme: dark) {\n  :root:not([data-theme="light"])' in feuille
    assert ':root[data-theme="dark"]' in feuille


def test_polices_embarquees(serveur):
    """No network in the car: fonts are served by the dashboard, with their licence."""
    feuille = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    for nom in FONTS:
        assert f'url("/{nom}.woff2")' in feuille
        status, body, kind = get(serveur, f"/{nom}.woff2")
        assert status == 200 and kind == "font/woff2" and body[:4] == b"wOF2"
    assert "SIL Open Font License" in (STATIC_DIR / "B612.LICENSE").read_text(encoding="utf-8")


def test_echelle_de_l_interface_selon_la_fenetre():
    """1rem = 16 px at 1920×1080 and 1920×1200, 19 px at 2560×1440, 14 px on phones."""
    feuille = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    motif = r"html \{ font-size: clamp\(([\d.]+)px, min\(100vw / ([\d.]+), 100vh / ([\d.]+)\), ([\d.]+)px\);"
    bas, largeur, hauteur, haut = map(float, re.search(motif, feuille).groups())

    def rem(w, h):
        return min(max(bas, min(w / largeur, h / hauteur)), haut)

    assert rem(1920, 1080) == pytest.approx(16) and rem(1920, 1200) == pytest.approx(16)
    assert rem(2560, 1440) == pytest.approx(19)
    assert "@media (max-width: 600px) { html { font-size: 14px; } }" in feuille


def test_aide_en_infobulle_plutot_qu_en_phrase():
    """No sentences in the page: icons first, explanations in tooltips (data-tip)."""
    scripts = {p.name: p.read_text(encoding="utf-8") for p in STATIC_DIR.glob("*.js")}
    feuille = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    assert not any('class: "hint"' in code for code in scripts.values()) and ".hint" not in feuille
    for nom in ["dash.js", "stats.js", "view.js", "board.js"]:
        assert '"data-tip"' in scripts[nom] or "dataset.tip" in scripts[nom], nom
    assert "kpi(" in scripts["diagnostics.js"]  # key figures as icon + tooltip, like the statistics
    assert ".tip {" in feuille
    # A modal dialog goes above #tip: the bubble goes inside it while it is shown.
    assert 'closest("dialog[open]")' in scripts["base.js"]


def test_actions_du_conducteur_sur_la_page_d_un_trajet_seulement():
    stats = (STATIC_DIR / "stats.js").read_text(encoding="utf-8")
    trajet = stats.split("async function renderTripStats", 1)[1].split("\nasync function", 1)[0]
    tous = stats.split("async function renderAll", 1)[1]
    assert "barcodeCard(" in trajet and "ggCard(data.gg), actionsCard(k)" in trajet
    assert not any(carte in tous for carte in ("actionsCard", "barcodeCard", "ggCard"))
    assert all(carte in tous for carte in ("recordsRow(", "weekCard(", "tripsCard("))
    # Speed: the continuous histogram in both, the bands of the other measures stay.
    assert 'key === "speed" ? speedCard(' in stats


def test_health_reports_the_build(serveur):
    assert get_json(serveur, "/api/health") == {"ok": True, "build": "dev"}


def test_client_hors_des_reseaux_permis_refuse_et_journalise(store, capsys):
    server = make_server(store, "0.0.0.0", 0, allow_from=Access.parse_networks(["100.64.0.0/10"]))
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        assert get(server, "/api/sessions")[0] == 403
    finally:
        server.shutdown()
        server.server_close()
    assert "dash: client 127.0.0.1 refused" in capsys.readouterr().out


def _dash_lamps():
    dash = (STATIC_DIR / "dash.js").read_text(encoding="utf-8")
    bloc = re.search(r"const LAMPS = \[\n(.*?)\n\];", dash, re.S).group(1)
    motif = r'^  \{ k: "(\w+)", at: "(\w+)", g: "(info|warn|sym)", c: .*?, ids: (\[[^\]]*\]|DOORS), .*?nm: "([^"]+)"'
    return dash, re.findall(motif, bloc, re.M)


def test_voyants_du_combine_dessines_et_relies_au_catalogue():
    """Each telltale has its drawing, a name, a place (a group or a dial's header), and reads the catalogue."""
    dash, lampes = _dash_lamps()
    assert len(lampes) == 23
    base = (STATIC_DIR / "base.js").read_text(encoding="utf-8")
    dessinees = set(re.findall(r"^  (\w+): '<", re.search(r"const ICONS = \{(.*?)\n\};", base, re.S).group(1), re.M))
    portes = re.findall(r'"(\w+)"', re.search(r"const DOORS = \[(.*?)\];", dash).group(1))
    groupes = re.findall(r'\["(\w+)", "\w+"\]', re.search(r"const LAMP_GROUPS = \[(.*?)\];", dash).group(1))
    assert groupes == ["stop", "check", "lights"]
    assert "lampsAt(key)" in dash and 'dialCard("rpm", ' in dash and 'dialCard("speed", ' in dash
    for nom, place, _, ids, _ in lampes:
        assert nom in dessinees, nom
        assert place in (*groupes, "rpm", "speed"), place
        for ident in portes if ids == "DOORS" else re.findall(r'"(\w+)"', ids):
            assert ident in measures.MEASURE_BY_ID, ident
    # The multifunction lamp is the car's framed trace, amber for SERVICE and red for STOP.
    assert ("multi", "check", "warn") in {lampe[:3] for lampe in lampes}
    assert "lamp_check" in measures.MEASURE_BY_ID
    # The ECO telltale is the word, as on the cluster; the eco-mode share on Stats keeps a leaf.
    assert "ECO</text>" in base and 'kpi("leaf", ' in (STATIC_DIR / "stats.js").read_text(encoding="utf-8")


def test_pas_de_couloirs_sous_le_combine():
    """The telltales show on the cluster only: no lanes of accessories on the Dashboard's time axis."""
    dash = (STATIC_DIR / "dash.js").read_text(encoding="utf-8")
    cluster = (STATIC_DIR / "cluster.js").read_text(encoding="utf-8")
    assert "LANES" not in cluster and "lanes" not in dash


def test_compte_tours_jusqu_a_7000_sans_zone_rouge():
    cluster = (STATIC_DIR / "cluster.js").read_text(encoding="utf-8")
    cadrans = re.search(r"const DIALS = \{\n(.*?)\n\};", cluster, re.S).group(1)
    assert "rpm: { max: 7000," in cadrans and "speed: { max: 220," in cadrans
    assert "red" not in cadrans


def test_cadrans_et_temoins_en_cartes_dans_les_deux_themes():
    """No dark binnacle any more: the telltale colours follow the theme, defined in each of its three blocks."""
    feuille = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    assert ".binnacle" not in feuille and "--bn-" not in feuille and "DSEG7" not in feuille
    clair = feuille[feuille.index(":root {\n") :].split("\n}", 1)[0]
    sombre = feuille[feuille.index('  :root:not([data-theme="light"]) {\n') :].split("\n  }", 1)[0]
    force = feuille[feuille.index(':root[data-theme="dark"] {\n') :].split("\n}", 1)[0]
    for jeton in ("--tt-green", "--tt-amber", "--tt-red", "--tt-blue"):
        assert jeton in clair and jeton in sombre and jeton in force, jeton
    assert "--tt-on-amber" in clair
    dash = (STATIC_DIR / "dash.js").read_text(encoding="utf-8")
    assert "LCD_PAGES" not in dash and "nextLcdPage" not in dash and "data-lcd" not in dash
    cluster = (STATIC_DIR / "cluster.js").read_text(encoding="utf-8")
    for jauge in ("drawBattery", "drawFuel", "drawBipolar"):
        corps = cluster[cluster.index(f"function {jauge}(") :].split("\n}\n", 1)[0]
        assert "drawRecent(ctx, " in corps and "recentKey()" in corps, jauge


def test_formes_des_mesures():
    """Each form is a known one; a setpoint shares the unit of its measure; a signed measure can go below zero."""
    for mesure in measures.MEASURES:
        forme = mesure.get("form")
        assert forme is None or forme in measures.FORMS, mesure["id"]
        assert ("ref" in mesure) == (forme == "ref"), mesure["id"]
        if forme == "ref":
            consigne = measures.MEASURE_BY_ID[mesure["ref"]]
            assert consigne["unit"] == mesure["unit"] and not consigne.get("state"), mesure["id"]
        if forme == "signed" and "range" in mesure:
            assert mesure["range"][0] < 0 < mesure["range"][1], mesure["id"]
    assert measures.MEASURE_BY_ID["boost"]["ref"] == "boost_sp"
    assert measures.MEASURE_BY_ID["clutch"]["form"] == "switch"
    trace = (STATIC_DIR / "plot.js").read_text(encoding="utf-8")
    for forme in measures.FORMS:
        assert f'"{forme}"' in trace, forme


def test_pas_de_chronogramme_des_etats_sur_la_page_measures():
    """Measures ends with its sections, no timeline of the states below them."""
    web = "".join(p.read_text(encoding="utf-8") for p in STATIC_DIR.glob("*.[jc]s*"))
    assert "chrono" not in web.lower() and "timeline" not in web.lower() and "drawTimeLayers" not in web
    assert "...sections));" in (STATIC_DIR / "dash.js").read_text(encoding="utf-8")


def test_forme_d_une_plage():
    """Time per slice between the min and the max; a constant measure fills the first slice."""
    assert HeldValues([(0.0, 2.0), (5.0, 1.0), (10.0, 3.0)]).shape(0.0, 10.0, slices=4) == [2.0, 0.0, 1.0, 3.0]
    assert HeldValues([(7.0, 1.5)]).shape(7.0, 7.0, slices=3) == [1.5, 0.0, 0.0]


def test_histogramme_continu_de_vitesse():
    """Seconds per 5 km/h from 0; over all trips, the 1 km/h cells regrouped; negative cells left aside."""
    assert SpeedProfile.of_trip([0.0, 0.5, None, 4.9, 5.0, 12.0]) == [3.0, 1.0, 1.0]
    assert SpeedProfile.of_trip([None]) == []
    assert SpeedProfile.of_bins(ValueBins(1.0, {0: 10.0, 4: 2.0, 7: 1.5, 12: 4.0, -1: 9.0})) == [12.0, 1.5, 4.0]


def test_nuage_g_g():
    """Cells of 0.02 g counted in seconds, and the radius holding 95 % of the time."""
    lat = [0.0] * 19 + [0.3, None]
    long = [0.0] * 19 + [-0.4, 0.1]
    gg = GGCloud.of(lat, long)
    assert gg.step == 0.02 and gg.cells == [[0, 0, 19], [15, -20, 1]]
    assert gg.p95 == pytest.approx(0.5)
    assert GGCloud.of([None], [0.1]) is None


def test_trames_diffusees_avant_le_pid_et_mesures_continues_lissees():
    """Speed, engine speed and torque: the broadcast frame (20-25 Hz) before the polled PID (2 Hz or less)."""
    premieres = {m["id"]: m["sources"][0]["s"] for m in measures.MEASURES}
    assert premieres["speed"] == "speed_can" and premieres["rpm"] == "rpm_can" and premieres["torque"] == "torque_can"
    lisses = {m["id"] for m in measures.MEASURES if m.get("smooth")}
    assert lisses == {"speed", "rpm", "power", "torque", "boost", "boost_sp", "lat_g", "long_g"}
    for mesure in measures.MEASURES:
        if mesure.get("smooth"):
            assert not mesure.get("state") and not any("valid" in s or "skip" in s for s in mesure["sources"])
