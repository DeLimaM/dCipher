"""Reception service: board records, decoding of a published trip, HTTP routes and token scopes."""

import dataclasses
import http.client
import io
import json
import sqlite3

import pytest
from dashdata import SessionStore
from tripdata import (
    BOARD_TOKEN,
    NOW,
    OTHER_TOKEN,
    REELLES,
    TRAJET,
    bus_store,
    call,
    capture,
    event,
    frame,
    ingest_server,
    make_ingest_server,
    publish,
    trip_bytes,
    trip_start,
    varint,
)

from dcipher import cli
from dcipher.composition.reception_app import ReceptionApp
from dcipher.domain.trip.trip_frame import TripFrame
from dcipher.infrastructure.background.preparing_thread import PreparingThread
from dcipher.infrastructure.definitions.definitions_file import DefinitionsFile
from dcipher.infrastructure.sessions.trip_decoder import TripDecoder
from dcipher.infrastructure.tripformat.trip_format_error import TripFormatError
from dcipher.infrastructure.tripformat.trip_parser import HEADER, MAGIC, TripParser
from dcipher.infrastructure.tripformat.trip_stream import TripStream
from dcipher.infrastructure.tripformat.trip_writer import TripWriter

# ------------------------------------------------------------ board records ----


def test_lecture_d_un_trajet():
    trip = TripParser.parse(trip_bytes(TRAJET))
    assert trip.mode == "poll" and trip.boot_id == 7 and trip.session == 3 and trip.firmware == "t1"
    assert [f.can_id for f in trip.frames] == [0x186, 0x354, 0x186, 0x7E8, 0x5DE]
    assert [f.ms for f in trip.frames] == [0, 0, 100, 200, 300]
    assert trip.events[0].kind == "rx_overrun" and trip.events[0].ms == 250
    assert trip.duration_s == 0.3 and not trip.truncated


@pytest.mark.parametrize("coupe", range(1, 11))
def test_coupure_d_alimentation_garde_ce_qui_precede(coupe):
    trip = TripParser.parse(trip_bytes(frame(10, 0x354, b"\x01\x02") + frame(10, 0x354, bytes(8)))[:-coupe])
    assert trip.truncated and len(trip.frames) == 1


@pytest.mark.parametrize(
    ("corps", "message"),
    [
        (b"court", "shorter"),
        (HEADER.pack(b"XXXX", 1, 0, 0, 1, 1, 1, b""), "signature"),
        (HEADER.pack(MAGIC, 9, 0, 0, 1, 1, 1, b""), "version"),
        (trip_bytes((9 << 11 | 1).to_bytes(2, "little").rjust(3, b"\0")), "dlc"),
        (trip_bytes(b"\xff" * 9), "unreadable delay"),
    ],
)
def test_fichiers_illisibles(corps, message):
    with pytest.raises(TripFormatError, match=message):
        TripParser.parse(corps)


def test_evenement_et_mode_inconnus_ne_bloquent_pas():
    trip = TripParser.parse(trip_bytes(event(0, 99), mode=8))
    assert trip.mode == "unknown" and trip.events[0].kind == "event_99"


def test_heure_du_trajet_donnee_par_le_serveur():
    trip = TripParser.parse(trip_bytes(TRAJET, boot=7, start=1000))
    assert trip_start(trip, 7, 61000, NOW)[:2] == (NOW - 60, False)
    assert trip_start(trip, 8, 61000, NOW)[:2] == (NOW - 0.3, True)  # restarted: only the duration stays reliable
    assert trip_start(trip, 7, 500, NOW)[:2] == (NOW - 0.3, True)  # inconsistent clock


def test_flux_coupe_n_importe_ou_donne_les_memes_enregistrements():
    corps = trip_bytes(TRAJET)
    entier = TripParser.parse(corps)
    for taille in (1, 3, 7, 41):
        flux, recus = TripStream(), []
        for i in range(0, len(corps), taille):
            recus += flux.feed(corps[i : i + taille])
        assert flux.trip.boot_id == 7
        assert [r for r in recus if isinstance(r, TripFrame)] == entier.frames
        assert [r for r in recus if not isinstance(r, TripFrame)] == entier.events


def test_flux_refuse_un_dlc_impossible():
    with pytest.raises(TripFormatError):
        TripStream().feed(trip_bytes(varint(0) + (9 << 11 | 0x100).to_bytes(2, "little") + bytes(9)))


def test_encodage_relu_a_l_identique():
    corps = trip_bytes(TRAJET + event(5, 42, b"\x09"))
    trip, out = TripParser.parse(corps), io.BytesIO()
    writer = TripWriter(out, trip)
    for record in sorted([*trip.frames, *trip.events], key=lambda r: r.ms):
        writer.add(record)
    assert out.getvalue() == corps


# ------------------------------------------------------------ a published trip, decoded ----


def test_un_trajet_devient_une_session_lisible_par_le_tableau_de_bord(tmp_path):
    store = bus_store(tmp_path)
    (session_id,), _ = publish(store, capture(TRAJET, mode=1))
    assert session_id == "20270115T075900Z"
    base = store.sessions / session_id
    assert TripParser.parse(base.with_suffix(".bin").read_bytes()).frames == TripParser.parse(trip_bytes(TRAJET)).frames
    assert "esp32 354#0FA0" in base.with_suffix(".log").read_text()
    with sqlite3.connect(base.with_suffix(".sqlite")) as db:
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "delete"  # readable on a read-only mount
        assert db.execute("SELECT tool_version FROM session").fetchone()[0].endswith("board auto-20-wican")
    lecteur = SessionStore(store.sessions, DefinitionsFile(REELLES).read())
    info = lecteur.find(session_id)
    assert info["mode"] == "poll" and info["ended"]
    donnees = lecteur.session_data(info)["signals"]
    assert donnees["speed_can"]["v"] == [40.0] and donnees["rpm_can"]["v"] == [1600.0]
    assert "speed" not in donnees  # PID 0x0D answered, but no longer decoded: the bus carries the speed
    assert lecteur.session_events(info)["counts"]["rx_overrun"] == 1
    tableau = {r["id"]: r for r in lecteur.session_stats(info, info["t0"], info["t1"])["table"]}
    assert tableau["speed"]["name"] == "speed_can"  # the broadcast frame takes precedence over the PID


def test_session_en_ecoute_seule_sans_pid(tmp_path):
    store = bus_store(tmp_path)
    routes = frame(0, 0x186, bytes.fromhex("3200")) + frame(0, 0x354, bytes.fromhex("1770"))
    routes += frame(15000, 0x186, bytes.fromhex("3200")) + frame(14900, 0x186, bytes.fromhex("3200"))
    (session_id,), _ = publish(store, capture(routes + frame(100, 0x354, bytes.fromhex("1771"))))
    lecteur = SessionStore(store.sessions, DefinitionsFile(REELLES).read())
    info = lecteur.find(session_id)
    assert info["mode"] == "listen" and info["kind"] == "trip" and info["top_speed"] == pytest.approx(60.01)
    stats = lecteur.session_stats(info, info["t0"], info["t1"])
    assert {r["id"]: r for r in stats["table"]}["speed"]["name"] == "speed_can"
    assert stats["kpis"]["distance_km"] == pytest.approx(0.5, abs=0.01)


def test_redemarrage_signale_dans_les_evenements(tmp_path):
    store = bus_store(tmp_path)
    (session_id,), _ = publish(store, capture(TRAJET, boot=1), boot=2, uptime_ms=1000)
    lecteur = SessionStore(store.sessions, DefinitionsFile(REELLES).read())
    assert lecteur.session_events(lecteur.find(session_id))["counts"]["time_approx"] == 1


def test_echec_du_decodage_garde_l_original(tmp_path, monkeypatch, capsys):
    store = bus_store(tmp_path)

    def echec(*_):
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(TripDecoder, "decode", echec)
    (session_id,), _ = publish(store, capture(TRAJET))
    assert (store.sessions / f"{session_id}.bin").exists()
    assert f"cannot decode {session_id}: disk full" in capsys.readouterr().out


def test_lecture_seule_sur_dossier_non_inscriptible(tmp_path):
    store = bus_store(tmp_path)
    (session_id,), _ = publish(store, capture(TRAJET))
    store.sessions.chmod(0o555)
    try:
        assert SessionStore(store.sessions, DefinitionsFile(REELLES).read()).find(session_id)["samples"] > 0
    finally:
        store.sessions.chmod(0o755)


# ------------------------------------------------------------ HTTP ----


@pytest.fixture
def serveur(tmp_path):
    with ingest_server(bus_store(tmp_path)) as server:
        yield server


BOARD_ROUTES = [
    ("GET", "/api/poll?format=text"),
    ("GET", "/api/decode?format=text"),
    ("GET", "/api/config?format=text"),
    ("PUT", "/api/archive?card=0a0b0c0d&first=1&count=1&sha256=" + "0" * 64),
    ("POST", "/api/device"),
]


FILE_ROUTES = [
    ("GET", "/api/sessions"),
    ("GET", "/api/session-file/x.bin"),
    ("PUT", "/api/session-file/x.bin?sha256=" + "0" * 64 + "&mtime_ns=1"),
]


@pytest.mark.parametrize(("method", "path"), BOARD_ROUTES)
def test_un_autre_jeton_n_ouvre_pas_les_routes_de_la_carte(serveur, tmp_path, method, path):
    assert call(serveur, method, path, b"{}", token=OTHER_TOKEN) == (401, {"error": "token refused"})
    assert not (tmp_path / "data" / "status" / "device.json").exists()


@pytest.mark.parametrize(("method", "path"), FILE_ROUTES)
def test_aucune_route_ne_lit_ni_n_ecrit_les_fichiers_de_session(serveur, tmp_path, method, path):
    assert call(serveur, method, path, b"x", token=BOARD_TOKEN)[0] == 404
    assert list((tmp_path / "data" / "sessions").iterdir()) == []


def test_refus_de_jeton_journalise_sans_le_jeton(tmp_path):
    lignes = []
    with ingest_server(bus_store(tmp_path), log=lignes.append) as server:
        call(server, "GET", "/api/poll", token="secret-" + "x" * 40)
    assert lignes == ["ingest: token refused from 127.0.0.1 on GET /api/poll"]


def test_longueur_absente_et_envoi_coupe(serveur):
    conn = http.client.HTTPConnection("127.0.0.1", serveur.server_address[1], timeout=5)
    conn.putrequest("PUT", f"/api/archive?card=0a0b0c0d&first=1&count=1&sha256={'a' * 64}")
    conn.putheader("Authorization", f"Bearer {BOARD_TOKEN}")
    conn.endheaders()
    assert conn.getresponse().status == 411
    conn.close()
    conn = http.client.HTTPConnection("127.0.0.1", serveur.server_address[1], timeout=5)
    conn.putrequest("POST", "/api/device")
    conn.putheader("Authorization", f"Bearer {BOARD_TOKEN}")
    conn.putheader("Content-Length", "100")
    conn.endheaders()
    conn.send(b"{")
    conn.close()  # the server sees the end of the connection: nothing is written, it carries on
    assert call(serveur, "GET", "/api/health")[0] == 200


def test_etat_de_la_carte_enregistre(serveur, tmp_path):
    assert call(serveur, "POST", "/api/device", json.dumps({"fw": "t1"}).encode()) == (200, {"ok": True})
    assert json.loads((tmp_path / "data" / "status" / "device.json").read_text())["fw"] == "t1"
    assert call(serveur, "POST", "/api/device", b"[1]")[0] == 400
    assert call(serveur, "POST", "/api/device", b"not json")[0] == 400
    assert call(serveur, "POST", "/api/device", b"x" * 9000)[0] == 413


def test_chaque_demarrage_de_la_carte_garde_dans_l_historique(serveur, tmp_path):
    """One line per boot: the reason for a restart on the road survives the following statuses."""
    plante = {"boot": 1, "uptime_ms": 31000, "reset": "panic", "crash": {"reason": "LoadProhibited"}, "rssi": -40}
    reveil = {"boot": 2, "reset": "sleep_bus", "sleep": {"reason": 2, "bus_armed": True, "naps": 40}}
    for etat in (plante, {**plante, "uptime_ms": 61000}, reveil, {"fw": "sans boot"}):
        assert call(serveur, "POST", "/api/device", json.dumps(etat).encode())[0] == 200
    boots = tmp_path / "data" / "status" / "boots.jsonl"
    lignes = [json.loads(x) for x in boots.read_text().splitlines()]
    assert [(x["boot"], x["reset"]) for x in lignes] == [(1, "panic"), (2, "sleep_bus")]
    assert lignes[1]["sleep"] == reveil["sleep"] and "sleep" not in lignes[0]  # report of the sleep it woke from
    assert lignes[0]["crash"] == {"reason": "LoadProhibited"} and lignes[0]["uptime_ms"] == 31000
    assert "rssi" not in lignes[0] and lignes[0]["received"]
    assert call(serveur, "POST", "/api/device", json.dumps({"boot": 2}).encode())[0] == 200  # after a status, no boot
    assert len(boots.read_text().splitlines()) == 3


def fiche(seq, boot, slept="awake", **champs):
    """A wake-up record as the board sends it (tripwake.h)."""
    return {"seq": seq, "boot": boot, "reset": "sleep_bus", "woke": "bus", "naps": 100, "slept": slept, **champs}


def test_fiches_de_reveil_gardees_une_fois_par_demarrage(serveur, tmp_path):
    """A boot's record comes while it is awake, then complete from the next boot: one line, the complete one."""
    wakes = tmp_path / "data" / "status" / "wakes.jsonl"
    hors_reseau = fiche(4, 40, "bus_silent", net="no_network")
    etat = {"boot": 41, "wakes": [hors_reseau, fiche(5, 41)], "wakes_dropped": 0}
    assert call(serveur, "POST", "/api/device", json.dumps(etat).encode()) == (200, {"ok": True, "wakes_ack": 5})
    device = json.loads((tmp_path / "data" / "status" / "device.json").read_text())
    assert "wakes" not in device and device["wakes_dropped"] == 0  # the records live in wakes.jsonl only
    lignes = [json.loads(x) for x in wakes.read_text().splitlines()]
    assert [(x["boot"], x["slept"]) for x in lignes] == [(40, "bus_silent"), (41, "awake")]
    assert lignes[0]["first_received"] == lignes[0]["received"] and lignes[0]["net"] == "no_network"
    avant = wakes.read_text()
    assert call(serveur, "POST", "/api/device", json.dumps(etat).encode())[1]["wakes_ack"] == 5
    assert wakes.read_text() == avant  # nothing new: not rewritten
    # Next boot: record 41 complete; a late awake copy of 40 does not replace its complete one.
    suite = {"boot": 42, "wakes": [fiche(4, 40), fiche(5, 41, "scheduled_done", awake_ms=12000), fiche(6, 42)]}
    assert call(serveur, "POST", "/api/device", json.dumps(suite).encode())[1]["wakes_ack"] == 6
    lignes = [json.loads(x) for x in wakes.read_text().splitlines()]
    assert [(x["boot"], x["slept"]) for x in lignes] == [(40, "bus_silent"), (41, "scheduled_done"), (42, "awake")]
    assert lignes[1]["first_received"] == lignes[0]["first_received"]


def test_fiches_de_reveil_invalides_ignorees(serveur, tmp_path):
    wakes = tmp_path / "data" / "status" / "wakes.jsonl"
    for etat in ({"boot": 1}, {"boot": 1, "wakes": "x"}, {"boot": 1, "wakes": [1, {"seq": True, "boot": 1}]}):
        assert call(serveur, "POST", "/api/device", json.dumps(etat).encode()) == (200, {"ok": True})
    assert not wakes.exists()
    wakes.write_text('{abîmé\n{"boot": -1}\n' + json.dumps({"boot": 9, "seq": 1, "slept": "forced"}) + "\n")
    etat = {"boot": 10, "wakes": [{"seq": 2, "boot": 10, "slept": "awake"}]}
    assert call(serveur, "POST", "/api/device", json.dumps(etat).encode())[1]["wakes_ack"] == 2
    assert [json.loads(x)["boot"] for x in wakes.read_text().splitlines()] == [9, 10]  # unreadable lines dropped


def test_chaque_releve_de_memoire_garde_dans_l_historique(serveur, tmp_path):
    """One line per status with `heap`: the low points of a connection survive the following statuses."""
    heap = {"internal_free": 40531, "internal_min": 404, "largest": 9000, "link_min": 404, "refused": 0}
    envoi = {
        "boot": 7,
        "uptime_ms": 60000,
        "state": "uploading",
        "upload_done": 64,
        "upload": {"raw_kb": 2048, "sent_kb": 650, "deflate_ms": 900, "put_ms": 9000, "plain": False},
        "rssi": -73,
        "ssid": "Martin’s iPhone",
        "relay": 8,
        "heap": heap,
        "cpu": {"capture": {"seconds": 300, "load_permille": [123, 31]}},
        "frames": 12,
        "captures": 1,
        "phase": "upload",
        "reset": "sleep_scheduled",
        "poll": {"requests": 40, "answers": 38, "timeouts": 2, "refused": 0},
        "mode": "poll",
    }
    for etat in (envoi, {**envoi, "uptime_ms": 90000, "upload_done": 128}, {"boot": 7}, {"boot": 7, "heap": "x"}):
        assert call(serveur, "POST", "/api/device", json.dumps(etat).encode())[0] == 200
    lignes = [json.loads(x) for x in (tmp_path / "data" / "status" / "heap.jsonl").read_text().splitlines()]
    assert [(x["uptime_ms"], x["upload_done"]) for x in lignes] == [(60000, 64), (90000, 128)]
    assert lignes[0]["heap"] == heap and lignes[0]["relay"] == 8 and lignes[0]["state"] == "uploading"
    assert lignes[0]["ssid"] == "Martin’s iPhone"
    assert lignes[0]["cpu"] == envoi["cpu"] and lignes[0]["upload"] == envoi["upload"]
    # what the board did since its boot: a wake-up with no frame stays readable after the next status
    assert (lignes[0]["frames"], lignes[0]["captures"], lignes[0]["phase"]) == (12, 1, "upload")
    assert lignes[0]["reset"] == "sleep_scheduled" and lignes[0]["poll"] == envoi["poll"]
    assert "mode" not in lignes[0] and lignes[0]["received"]
    assert "unsent" not in lignes[0] and "last_error" not in lignes[0]


def test_l_historique_garde_l_echec_d_envoi_qu_un_deuxieme_essai_efface(serveur, tmp_path):
    """The upload outcome of each status is kept: a failure recovered by a second attempt stays readable."""
    heap = {"internal_free": 90000, "internal_min": 80000}
    echec = {
        "boot": 9,
        "uptime_ms": 300000,
        "heap": heap,
        "last_error": "archive: upload cut",
        "archive_uploads_ok": 40,
        "archive_uploads_failed": 1,
        "archive_lost": 0,
        "archive": {"state": "ready", "unsent": 5120, "next_seq": 9000},
        "ota": {"pending": False, "offered": True, "rejected": "", "last": "offered"},
    }
    repris = {
        **echec,
        "uptime_ms": 420000,
        "last_error": "",
        "archive_uploads_ok": 80,
        "archive": {"state": "ready", "unsent": 0},
    }
    for etat in (echec, repris, {**repris, "archive": "x"}):
        assert call(serveur, "POST", "/api/device", json.dumps(etat).encode())[0] == 200
    lignes = [json.loads(x) for x in (tmp_path / "data" / "status" / "heap.jsonl").read_text().splitlines()]
    assert [(x["last_error"], x["archive_uploads_failed"], x.get("unsent")) for x in lignes] == [
        ("archive: upload cut", 1, 5120),
        ("", 1, 0),
        ("", 1, None),
    ]
    assert lignes[0]["archive_uploads_ok"] == 40 and lignes[0]["archive_lost"] == 0
    assert lignes[0]["ota"] == echec["ota"]
    assert "archive" not in lignes[0]


def test_historique_des_demarrages_malgre_un_etat_illisible(serveur, tmp_path):
    (tmp_path / "data" / "status" / "device.json").write_text("{abîmé")
    assert call(serveur, "POST", "/api/device", json.dumps({"boot": 5}).encode())[0] == 200
    assert json.loads((tmp_path / "data" / "status" / "boots.jsonl").read_text())["boot"] == 5


def test_chemins_inconnus_methodes_et_sante(serveur):
    assert call(serveur, "GET", "/api/health")[0] == 200
    assert call(serveur, "GET", "/autre") == (404, {"error": "not found"})
    assert call(serveur, "PUT", "/autre", b"x")[0] == 404
    assert call(serveur, "DELETE", "/api/archive")[0] == 405
    for ancienne in ("/api/trip", "/api/trip/live", "/api/trip-status"):  # filtered captures: removed
        assert call(serveur, "PUT", ancienne, b"x")[0] == 404


@pytest.mark.parametrize(
    "requete",
    [
        "/api/archive",
        "/api/archive?card=zz&first=1&count=1&sha256=" + "0" * 64,
        "/api/archive?card=0a0b0c0d&first=0&count=1&sha256=" + "0" * 64,
        "/api/archive?card=0a0b0c0d&first=x&count=1&sha256=" + "0" * 64,
        "/api/archive?card=0a0b0c0d&first=1&count=1&sha256=abc",
    ],
)
def test_parametres_invalides(serveur, requete):
    assert call(serveur, "PUT", requete, b"x")[0] == 400


def test_serveur_referme_les_trajets_et_survit_a_une_erreur(tmp_path, monkeypatch, capsys):
    store = bus_store(tmp_path)
    server = make_ingest_server(store, ReceptionApp.access(BOARD_TOKEN))
    appels = []
    monkeypatch.setattr(store.cutting, "settle", appels.append)
    server.service_actions()
    server.service_actions()  # too early: once is enough
    server.cutting.join()
    assert len(appels) == 1 and isinstance(appels[0], float)
    server._settled_at = -1e9
    monkeypatch.setattr(store.cutting, "settle", lambda _: (_ for _ in ()).throw(ValueError("x")))
    server.service_actions()
    server.cutting.join()
    assert "cannot cut the archive: ValueError('x')" in capsys.readouterr().out
    server._settled_at = -1e9
    monkeypatch.setattr(store.cutting, "settle", appels.append)
    server.service_actions()
    server.cutting.join()
    assert len(appels) == 2  # the thread survived the error
    server.server_close()


# ------------------------------------------------------------ poll list and settings ----


def lire(server, path, etag=None, token=BOARD_TOKEN):
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    headers = {"Authorization": f"Bearer {token}"}
    if etag is not None:
        headers["If-None-Match"] = etag
    conn.request("GET", path, headers=headers)
    reponse = conn.getresponse()
    corps = reponse.read().decode()
    conn.close()
    return reponse.status, reponse.getheader("ETag"), corps


def test_liste_d_interrogation_servie_a_la_carte(serveur):
    code, etag, corps = lire(serveur, "/api/poll")
    liste = json.loads(corps)
    assert code == 200 and etag == f'"{liste["etag"]}"'
    assert liste["requests"][0] == {"name": "baro_kpa", "service": 1, "ident": 0x33, "period_ms": 10000}
    assert lire(serveur, "/api/poll", etag) == (304, etag, "")
    assert lire(serveur, "/api/poll", liste["etag"])[0] == 304
    assert lire(serveur, "/api/poll", f'"autre", {etag}')[0] == 304
    assert lire(serveur, "/api/poll", '"autre"')[0] == 200


def test_liste_d_interrogation_au_format_de_la_carte(serveur):
    _, etag_json, corps = lire(serveur, "/api/poll")
    liste = json.loads(corps)
    code, etag, texte = lire(serveur, "/api/poll?format=text")
    assert code == 200 and etag == etag_json  # same content, same hash
    assert texte.startswith("dcipher-poll 1\n") and f"etag {liste['etag']}\n" in texte
    assert (
        "\nreq 22 2401 56\n" in texte and "req 01 0B" not in texte and texte.endswith(f"end {len(liste['requests'])}\n")
    )
    assert lire(serveur, "/api/poll?format=text", etag) == (304, etag, "")
    code, _, corps = lire(serveur, "/api/poll?format=xml")
    assert code == 400 and "format" in json.loads(corps)["error"]


def test_liste_d_interrogation_invalide_non_servie(tmp_path, capsys):
    store = bus_store(tmp_path)
    store.defs = dataclasses.replace(store.defs, min_interval=0.01)
    with ingest_server(store) as server:
        code, _, corps = lire(server, "/api/poll")
    assert code == 503 and "min_interval" in json.loads(corps)["error"]
    assert "the board keeps its own" in capsys.readouterr().out


def test_decoding_table_served_to_the_board(serveur):
    code, etag, corps = lire(serveur, "/api/decode")
    table = json.loads(corps)
    assert code == 200 and etag == f'"{table["etag"]}"'
    keys = [o["key"] for o in table["outputs"]]
    assert keys[:3] == ["fuel_l100", "boost_rel_bar", "boost_sp_rel_bar"]
    assert table["outputs"][keys.index("coolant_can")]["sources"][0]["skip"] == [215]
    code, etag_text, texte = lire(serveur, "/api/decode?format=text")
    assert code == 200 and etag_text == etag  # same content, same hash
    assert texte.startswith(f"dcipher-decode 1\netag {table['etag']}\n") and texte.endswith(f"end {len(keys)}\n")
    assert lire(serveur, "/api/decode?format=text", etag) == (304, etag, "")
    code, _, corps = lire(serveur, "/api/decode?format=xml")
    assert code == 400 and "format" in json.loads(corps)["error"]


def test_decoding_table_refused_is_not_served(tmp_path, capsys):
    store = bus_store(tmp_path)
    store.defs = dataclasses.replace(store.defs, derived=())  # fuel_l100, a source of the dashboard, is derived
    with ingest_server(store) as server:
        code, _, corps = lire(server, "/api/decode?format=text")
        assert lire(server, "/api/poll")[0] == 200
    assert code == 503 and "unknown signal" in json.loads(corps)["error"]
    assert "decoding table refused, the board keeps its own" in capsys.readouterr().out


def test_reglages_de_la_carte(tmp_path, capsys):
    chemin = tmp_path / "config" / "board.env"
    with ingest_server(bus_store(tmp_path), chemin) as server:
        assert lire(server, "/api/config?format=text")[0] == 404  # no file: the board keeps what it has
        chemin.parent.mkdir()
        chemin.write_text("WIFI_SSID=Home\nWIFI_PASS=secret-password\nPOLL=0\n")
        code, etag, texte = lire(server, "/api/config?format=text")
        assert code == 200 and texte.startswith("dcipher-config 1\n") and etag == f'"{texte.splitlines()[1][5:]}"'
        assert b"secret-password".hex() in texte and texte.endswith("poll 0\nend 1\n")
        assert lire(server, "/api/config?format=text", etag) == (304, etag, "")
        code, _, corps = lire(server, "/api/config?format=json")  # no JSON form: secrets only in the board's format
        assert code == 400 and "text" in corps
        assert lire(server, "/api/config")[0] == 400
        chemin.write_text("WIFI_SSID=Home\nWIFI_PASS=short\n")
        code, _, corps = lire(server, "/api/config?format=text")
        assert code == 503 and "WIFI_PASS" in corps and "short" not in corps
    sortie = capsys.readouterr().out
    assert "secret" not in sortie and "short" not in sortie


def test_reglages_sans_fichier_configure(serveur):
    assert lire(serveur, "/api/config?format=text")[0] == 404


# ------------------------------------------------------------ command ----


class FauxServeur:
    server_address = ("127.0.0.1", 8766)

    def serve_forever(self):
        raise KeyboardInterrupt

    def server_close(self):
        pass


@pytest.fixture
def jetons(tmp_path):
    carte = tmp_path / "board-token"
    carte.write_text(BOARD_TOKEN + "\n")
    return ["--token-file", str(carte)]


def test_commande_ingest(monkeypatch, tmp_path, capsys, jetons):
    vus = {}

    def faux(app, address, access):
        vus.update(access=access, config=app._settings, root=app._storage.root)
        return FauxServeur()

    monkeypatch.setattr(ReceptionApp, "server", faux)
    racine = tmp_path / "d"
    args = ["ingest", "--root", str(racine), *jetons, "--allow-from", "192.168.1.0/24", "--allow-from", "100.64.0.0/10"]
    assert cli.main([*args, "--board-config", str(tmp_path / "board.env")]) == 0
    assert "trip reception" in capsys.readouterr().out
    acces = vus["access"]
    assert acces.client_allowed("192.168.1.20") and acces.client_allowed("100.99.89.56")
    assert not acces.client_allowed("10.0.0.1")
    assert acces.scopes(f"Bearer {BOARD_TOKEN}") == {"board"} and not acces.scopes(f"Bearer {OTHER_TOKEN}")
    assert vus["config"]._path == tmp_path / "board.env" and vus["root"] == racine


def test_preparation_du_cache_du_tableau_de_bord_continue_apres_une_erreur():
    journal, tours = [], []

    class Prepare:
        def execute(self):
            tours.append(1)
            if len(tours) == 1:
                raise OSError("disk full")
            preparation.stop()

    preparation = PreparingThread(Prepare(), journal.append, every=0)
    preparation.start()
    preparation.join()
    assert len(tours) == 2 and journal == ["ingest: cannot prepare the dashboard cache: disk full"]


def test_commande_ingest_refuse_un_jeton_court(tmp_path, capsys):
    (tmp_path / "b").write_text("court")
    assert cli.main(["ingest", "--root", str(tmp_path / "d"), "--token-file", str(tmp_path / "b")]) == 2
    assert "too short" in capsys.readouterr().err


def test_commande_ingest_sans_jeton_du_laptop(tmp_path, jetons):
    with pytest.raises(SystemExit):
        cli.main(["ingest", "--root", str(tmp_path / "d"), *jetons, "--laptop-token-file", str(tmp_path / "l")])
