"""Réception des trajets de la carte : format, intégrité, reprise après coupure."""

import hashlib
import http.client
import json
import sqlite3
import threading
from pathlib import Path

import pytest

from dcipher import cli
from dcipher.core.definitions import load
from dcipher.core.tripfile import HEADER, MAGIC, TripFormatError, parse_trip
from dcipher.core.tripstore import TripStore, trip_start
from dcipher.server import commands as server_commands
from dcipher.server.ingest import make_ingest_server
from dcipher.viewer.sessions import SessionStore

REELLES = Path(__file__).resolve().parents[2] / "definitions.yaml"
TOKEN = "t" * 40
NOW = 1_800_000_000.0


def varint(value):
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        out.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(out)


def frame(delay, can_id, data):
    return varint(delay) + (len(data) << 11 | can_id).to_bytes(2, "little") + data


def event(delay, kind, payload=b"\x01"):
    return varint(delay) + (0x8000 | kind).to_bytes(2, "little") + bytes([len(payload)]) + payload


def trip_bytes(records=b"", boot=7, start=1000, mode=1, firmware=b"t1"):
    return HEADER.pack(MAGIC, 1, mode, 0, boot, 3, start, firmware) + records


TRAJET = b"".join(
    [
        frame(0, 0x354, bytes.fromhex("0FA0")),  # 40,00 km/h
        frame(100, 0x186, bytes.fromhex("3200400000000000")),  # 1600 tr/min
        frame(100, 0x7E8, bytes.fromhex("03410D2A55555555")),  # PID 0D : 42 km/h
        event(50, 1, b"\x02\x00\x00\x00"),
        frame(50, 0x5DE, bytes.fromhex("0000000000000002")),
    ]
)


def test_lecture_d_un_trajet():
    trip = parse_trip(trip_bytes(TRAJET))
    assert trip.mode == "poll" and trip.boot_id == 7 and trip.session == 3 and trip.firmware == "t1"
    assert [f.can_id for f in trip.frames] == [0x354, 0x186, 0x7E8, 0x5DE]
    assert [f.ms for f in trip.frames] == [0, 100, 200, 300]
    assert trip.events[0].kind == "rx_overrun" and trip.events[0].ms == 250
    assert trip.duration_s == 0.3 and not trip.truncated


@pytest.mark.parametrize("coupe", range(1, 11))
def test_coupure_d_alimentation_garde_ce_qui_precede(coupe):
    trip = parse_trip(trip_bytes(frame(10, 0x354, b"\x01\x02") + frame(10, 0x354, bytes(8)))[:-coupe])
    assert trip.truncated and len(trip.frames) == 1


@pytest.mark.parametrize(
    ("corps", "message"),
    [
        (b"court", "plus court"),
        (HEADER.pack(b"XXXX", 1, 0, 0, 1, 1, 1, b""), "signature"),
        (HEADER.pack(MAGIC, 9, 0, 0, 1, 1, 1, b""), "version"),
        (trip_bytes((9 << 11 | 1).to_bytes(2, "little").rjust(3, b"\0")), "dlc"),
        (trip_bytes(b"\xff" * 9), "délai"),
    ],
)
def test_fichiers_illisibles(corps, message):
    with pytest.raises(TripFormatError, match=message):
        parse_trip(corps)


def test_evenement_et_mode_inconnus_ne_bloquent_pas():
    trip = parse_trip(trip_bytes(event(0, 99), mode=8))
    assert trip.mode == "unknown" and trip.events[0].kind == "event_99"


def test_heure_du_trajet_donnee_par_le_serveur():
    trip = parse_trip(trip_bytes(TRAJET, boot=7, start=1000))
    assert trip_start(trip, 7, 61000, NOW)[:2] == (NOW - 60, False)
    assert trip_start(trip, 8, 61000, NOW)[:2] == (NOW - 0.3, True)  # redémarrée : seule la durée reste sûre
    assert trip_start(trip, 7, 500, NOW)[:2] == (NOW - 0.3, True)  # horloge incohérente


@pytest.fixture
def magasin(tmp_path):
    return TripStore(tmp_path, load(REELLES))


def test_un_trajet_devient_une_session_lisible_par_le_tableau_de_bord(magasin, tmp_path):
    resultat = magasin.store(trip_bytes(TRAJET), 7, 61000, now=NOW)
    assert resultat.decoded and not resultat.duplicate and not resultat.approximate_time
    assert resultat.session_id == "20270115T075900Z"
    base = tmp_path / "sessions" / resultat.session_id
    assert base.with_suffix(".bin").read_bytes() == trip_bytes(TRAJET)
    assert "esp32 354#0FA0" in base.with_suffix(".log").read_text()
    db = sqlite3.connect(base.with_suffix(".sqlite"))
    assert db.execute("PRAGMA journal_mode").fetchone()[0] == "delete"  # lisible sur un montage en lecture seule
    db.close()
    lecteur = SessionStore(tmp_path / "sessions", load(REELLES))
    info = lecteur.find(resultat.session_id)
    assert info["mode"] == "poll" and info["ended"]
    donnees = lecteur.session_data(info)["signals"]
    assert (
        donnees["speed_can"]["v"] == [40.0] and donnees["rpm_can"]["v"] == [1600.0] and donnees["speed"]["v"] == [42.0]
    )
    assert lecteur.session_events(info)["counts"]["rx_overrun"] == 1
    tableau = {r["id"]: r for r in lecteur.session_stats(info, info["t0"], info["t1"])["table"]}
    assert tableau["speed"]["name"] == "speed"  # le PID prime sur la trame diffusée


def test_session_en_ecoute_seule_sans_pid(magasin, tmp_path):
    routes = frame(0, 0x354, bytes.fromhex("1770")) + frame(15000, 0x186, bytes.fromhex("3200"))
    corps = trip_bytes(routes + frame(15000, 0x354, bytes.fromhex("1771")), mode=0)
    resultat = magasin.store(corps, 7, 61000, now=NOW)
    lecteur = SessionStore(tmp_path / "sessions", load(REELLES))
    info = lecteur.find(resultat.session_id)
    assert info["mode"] == "listen" and info["kind"] == "trip" and info["top_speed"] == pytest.approx(60.01)
    stats = lecteur.session_stats(info, info["t0"], info["t1"])
    assert {r["id"]: r for r in stats["table"]}["speed"]["name"] == "speed_can"
    assert stats["kpis"]["distance_km"] == pytest.approx(0.5, abs=0.01)


def test_renvoi_du_meme_trajet_apres_accuse_perdu(magasin, tmp_path):
    premier = magasin.store(trip_bytes(TRAJET), 7, 61000, now=NOW)
    second = magasin.store(trip_bytes(TRAJET), 7, 90000, now=NOW + 29)
    assert second.duplicate and second.session_id == premier.session_id
    assert len(list((tmp_path / "sessions").glob("*.bin"))) == 1


def test_deux_trajets_a_la_meme_seconde_ne_s_ecrasent_pas(magasin):
    a = magasin.store(trip_bytes(TRAJET, boot=1), 1, 1000, now=NOW)
    b = magasin.store(trip_bytes(TRAJET, boot=2), 2, 1000, now=NOW)
    assert a.session_id != b.session_id


def test_trajet_illisible_mis_de_cote_sans_bloquer_la_carte(magasin, tmp_path):
    resultat = magasin.store(b"pas un trajet du tout, vraiment pas, assez long ici", 1, 1, now=NOW)
    assert not resultat.decoded and resultat.session_id.startswith("rejected-")
    assert len(list((tmp_path / "rejected").glob("*.bin"))) == 1
    assert magasin.store(b"pas un trajet du tout, vraiment pas, assez long ici", 1, 1).duplicate


def test_redemarrage_signale_dans_les_evenements(magasin, tmp_path):
    resultat = magasin.store(trip_bytes(TRAJET, boot=1), 2, 1000, now=NOW)
    assert resultat.approximate_time
    lecteur = SessionStore(tmp_path / "sessions", load(REELLES))
    assert lecteur.session_events(lecteur.find(resultat.session_id))["counts"]["time_approx"] == 1


def test_longueur_absente_et_envoi_coupe(serveur):
    conn = http.client.HTTPConnection("127.0.0.1", serveur.server_address[1], timeout=5)
    conn.putrequest("PUT", f"/api/trip?sha256={'a' * 64}&boot=1&uptime_ms=1")
    conn.putheader("Authorization", f"Bearer {TOKEN}")
    conn.endheaders()
    assert conn.getresponse().status == 411
    conn.close()
    conn = http.client.HTTPConnection("127.0.0.1", serveur.server_address[1], timeout=5)
    conn.putrequest("POST", "/api/device")
    conn.putheader("Authorization", f"Bearer {TOKEN}")
    conn.putheader("Content-Length", "100")
    conn.endheaders()
    conn.send(b"{")
    conn.close()  # le serveur voit la fin de la connexion : rien n'est écrit, il continue
    assert appel(serveur, "GET", "/api/health")[0] == 200


def test_echec_du_decodage_garde_l_original(magasin, tmp_path, monkeypatch):
    def echec(*_):
        raise sqlite3.OperationalError("disque plein")

    monkeypatch.setattr(magasin, "_decode", echec)
    resultat = magasin.store(trip_bytes(TRAJET), 7, 61000, now=NOW)
    assert not resultat.decoded
    assert (tmp_path / "sessions" / f"{resultat.session_id}.bin").exists()


@pytest.fixture
def serveur(magasin):
    server = make_ingest_server(magasin, TOKEN, "127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


def appel(server, method, path, body=b"", *, token=TOKEN):
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    conn.request(method, path, body=body, headers={"Authorization": f"Bearer {token}"})
    reponse = conn.getresponse()
    contenu = json.loads(reponse.read())
    conn.close()
    return reponse.status, contenu


def chemin(corps, boot=7, uptime=61000):
    return f"/api/trip?sha256={hashlib.sha256(corps).hexdigest()}&boot={boot}&uptime_ms={uptime}"


def test_envoi_complet(serveur, tmp_path):
    corps = trip_bytes(TRAJET)
    code, reponse = appel(serveur, "PUT", chemin(corps), corps)
    assert code == 200 and reponse["sha256"] == hashlib.sha256(corps).hexdigest() and reponse["decoded"]
    assert (tmp_path / "sessions" / f"{reponse['session']}.sqlite").exists()


def test_jeton_refuse_rien_n_est_ecrit(serveur, tmp_path):
    corps = trip_bytes(TRAJET)
    assert appel(serveur, "PUT", chemin(corps), corps, token="faux")[0] == 401
    assert appel(serveur, "POST", "/api/device", b"{}", token="faux")[0] == 401
    assert list((tmp_path / "sessions").iterdir()) == []


def test_empreinte_fausse_refusee_la_carte_garde_son_exemplaire(serveur, tmp_path):
    corps = trip_bytes(TRAJET)
    code, reponse = appel(serveur, "PUT", chemin(corps), corps[:-1] + b"\x00")
    assert code == 422 and "sha256" not in reponse
    assert list((tmp_path / "sessions").iterdir()) == []


@pytest.mark.parametrize(
    "requete",
    ["/api/trip", "/api/trip?sha256=abc&boot=1&uptime_ms=1", f"/api/trip?sha256={'a' * 64}&boot=x&uptime_ms=1"],
)
def test_parametres_invalides(serveur, requete):
    assert appel(serveur, "PUT", requete, b"x")[0] == 400


def test_taille_refusee(serveur, monkeypatch):
    monkeypatch.setattr("dcipher.server.ingest.MAX_TRIP_BYTES", 10)
    corps = trip_bytes(TRAJET)
    assert appel(serveur, "PUT", chemin(corps), corps)[0] == 413


def test_etat_de_la_carte_enregistre(serveur, tmp_path):
    assert appel(serveur, "POST", "/api/device", json.dumps({"fw": "t1"}).encode()) == (200, {"ok": True})
    assert json.loads((tmp_path / "status" / "device.json").read_text())["fw"] == "t1"
    assert appel(serveur, "POST", "/api/device", b"[1]")[0] == 400
    assert appel(serveur, "POST", "/api/device", b"pas du json")[0] == 400


def test_chemins_inconnus_et_sante(serveur):
    assert appel(serveur, "GET", "/api/health")[0] == 200
    assert appel(serveur, "GET", "/autre")[0] == 404
    assert appel(serveur, "PUT", "/autre", b"x")[0] == 404
    assert appel(serveur, "POST", "/autre", b"x")[0] == 404


def test_lecture_seule_sur_dossier_non_inscriptible(tmp_path, magasin):
    resultat = magasin.store(trip_bytes(TRAJET), 7, 61000, now=NOW)
    dossier = tmp_path / "sessions"
    dossier.chmod(0o555)
    try:
        lecteur = SessionStore(dossier, load(REELLES))
        assert lecteur.find(resultat.session_id)["samples"] > 0
    finally:
        dossier.chmod(0o755)


def test_commande_ingest(monkeypatch, tmp_path, capsys):
    jeton = tmp_path / "jeton"
    jeton.write_text("court")
    with pytest.raises(cli.CliError, match="too short"):
        server_commands.cmd_ingest(type("A", (), {"token_file": jeton})())
    jeton.write_text(TOKEN)

    class FauxServeur:
        server_address = ("127.0.0.1", 8766)

        def serve_forever(self):
            raise KeyboardInterrupt

        def server_close(self):
            pass

    monkeypatch.setattr(server_commands, "make_ingest_server", lambda *a: FauxServeur())
    assert cli.main(["ingest", "--root", str(tmp_path / "d"), "--token-file", str(jeton)]) == 0
    assert "trip reception" in capsys.readouterr().out
