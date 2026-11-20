"""Reception of the board's trips: format, integrity, recovery after a cut."""

import dataclasses
import hashlib
import http.client
import json
import sqlite3
import threading
import time
from pathlib import Path

import pytest

from dcipher import cli
from dcipher.core.boardconfig import BoardConfigFile
from dcipher.core.captures import SETTLE_SECONDS
from dcipher.core.definitions import load
from dcipher.core.tripfile import HEADER, MAGIC, TripFormatError, TripFrame, TripStream, encode_trip, parse_trip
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
        frame(0, 0x186, bytes.fromhex("3200400000000000")),  # 1600 rpm: the trip starts here
        frame(0, 0x354, bytes.fromhex("0FA0")),  # 40.00 km/h
        frame(100, 0x186, bytes.fromhex("3200400000000000")),
        frame(100, 0x7E8, bytes.fromhex("03410D2A55555555")),  # PID 0D: 42 km/h
        event(50, 1, b"\x02\x00\x00\x00"),
        frame(50, 0x5DE, bytes.fromhex("0000000000000002")),
    ]
)


def test_lecture_d_un_trajet():
    trip = parse_trip(trip_bytes(TRAJET))
    assert trip.mode == "poll" and trip.boot_id == 7 and trip.session == 3 and trip.firmware == "t1"
    assert [f.can_id for f in trip.frames] == [0x186, 0x354, 0x186, 0x7E8, 0x5DE]
    assert [f.ms for f in trip.frames] == [0, 0, 100, 200, 300]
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
    assert trip_start(trip, 8, 61000, NOW)[:2] == (NOW - 0.3, True)  # restarted: only the duration stays reliable
    assert trip_start(trip, 7, 500, NOW)[:2] == (NOW - 0.3, True)  # inconsistent clock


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
    assert db.execute("PRAGMA journal_mode").fetchone()[0] == "delete"  # readable on a read-only mount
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
    assert tableau["speed"]["name"] == "speed"  # the PID takes precedence over the broadcast frame


def test_session_en_ecoute_seule_sans_pid(magasin, tmp_path):
    routes = frame(0, 0x186, bytes.fromhex("3200")) + frame(0, 0x354, bytes.fromhex("1770"))
    routes += frame(15000, 0x186, bytes.fromhex("3200")) + frame(14900, 0x186, bytes.fromhex("3200"))
    corps = trip_bytes(routes + frame(100, 0x354, bytes.fromhex("1771")), mode=0)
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
    conn.close()  # the server sees the end of the connection: nothing is written, it carries on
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
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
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


def test_chaque_demarrage_de_la_carte_garde_dans_l_historique(serveur, tmp_path):
    """One line per boot: the reason for a restart on the road survives the following statuses."""
    plante = {"boot": 1, "uptime_ms": 31000, "reset": "panic", "crash": {"reason": "LoadProhibited"}, "rssi": -40}
    for etat in (plante, {**plante, "uptime_ms": 61000}, {"boot": 2, "reset": "sleep"}, {"fw": "sans boot"}):
        assert appel(serveur, "POST", "/api/device", json.dumps(etat).encode())[0] == 200
    lignes = [json.loads(x) for x in (tmp_path / "status" / "boots.jsonl").read_text().splitlines()]
    assert [(x["boot"], x["reset"]) for x in lignes] == [(1, "panic"), (2, "sleep")]
    assert lignes[0]["crash"] == {"reason": "LoadProhibited"} and lignes[0]["uptime_ms"] == 31000
    assert "rssi" not in lignes[0] and lignes[0]["received"]
    assert appel(serveur, "POST", "/api/device", json.dumps({"boot": 2}).encode())[0] == 200  # after a status, no boot
    assert len((tmp_path / "status" / "boots.jsonl").read_text().splitlines()) == 3


def test_historique_des_demarrages_malgre_un_etat_illisible(serveur, tmp_path):
    (tmp_path / "status").mkdir(exist_ok=True)
    (tmp_path / "status" / "device.json").write_text("{abîmé")
    assert appel(serveur, "POST", "/api/device", json.dumps({"boot": 5}).encode())[0] == 200
    assert json.loads((tmp_path / "status" / "boots.jsonl").read_text())["boot"] == 5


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


# ------------------------------------------------------------ captures and cutting ----


def trip_store(tmp_path):
    return TripStore(tmp_path / "data", load(REELLES))


def moteur(delai, regime=1600):
    return frame(delai, 0x186, (regime * 8).to_bytes(2, "big") + bytes(6))


def vitesse(delai):
    return frame(delai, 0x354, bytes.fromhex("0FA0"))


def bins(store):
    return sorted(store.sessions.glob("*.bin"))


def live_rows(store, session_id):
    with sqlite3.connect(store.sessions / f"{session_id}.sqlite") as db:
        return db.execute("SELECT signal, value FROM sample ORDER BY rowid").fetchall()


def test_flux_coupe_n_importe_ou_donne_les_memes_enregistrements():
    corps = trip_bytes(TRAJET)
    entier = parse_trip(corps)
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
    assert encode_trip(parse_trip(corps)) == corps


def test_capture_sans_moteur_ne_donne_aucun_trajet(tmp_path):
    store = trip_store(tmp_path)
    corps = trip_bytes(vitesse(0) + vitesse(1000))
    resultat = store.store(corps, 7, 61000, now=NOW)
    assert resultat.session_id == "capture-7-3" and bins(store) == []
    assert (store.captures.folder / "7-3.bin").read_bytes() == corps  # the raw capture stays
    assert store.known_trip(hashlib.sha256(corps).hexdigest()) == "capture-7-3"


def test_ce_qui_precede_le_moteur_reste_hors_du_trajet(tmp_path):
    store = trip_store(tmp_path)
    resultat = store.store(trip_bytes(vitesse(0) + moteur(2000) + vitesse(100)), 7, 61000, now=NOW)
    trip = parse_trip(bins(store)[0].read_bytes())
    assert [(f.ms, f.can_id) for f in trip.frames] == [(0, 0x186), (100, 0x354)]
    assert resultat.session_id == bins(store)[0].stem


def test_deux_trajets_dans_une_capture(tmp_path):
    store = trip_store(tmp_path)
    store.store(trip_bytes(moteur(0) + moteur(1000) + vitesse(130000) + moteur(1000)), 7, 300000, now=NOW)
    assert len(bins(store)) == 2


def test_la_fin_s_arrete_peu_apres_le_dernier_regime(tmp_path):
    store = trip_store(tmp_path)
    store.store(trip_bytes(moteur(0) + vitesse(3000) + vitesse(10000)), 7, 61000, now=NOW)
    assert [f.ms for f in parse_trip(bins(store)[0].read_bytes()).frames] == [0, 3000]


def test_trajet_fini_dans_le_morceau_recu(tmp_path):
    store = trip_store(tmp_path)
    store.captures.append(7, 3, 0, trip_bytes(moteur(0)) + vitesse(130000) + moteur(10)[:4], 300000, NOW)
    assert len(bins(store)) == 1  # the cut end of the capture does not concern this trip
    with sqlite3.connect(store.sessions / f"{bins(store)[0].stem}.sqlite") as db:
        assert db.execute("SELECT count(*) FROM event WHERE kind = 'truncated_trip'").fetchone() == (0,)


def test_capture_coupee_marque_le_trajet_tronque(tmp_path):
    store = trip_store(tmp_path)
    store.store(trip_bytes(moteur(0) + moteur(1000))[:-3], 7, 61000, now=NOW)
    with sqlite3.connect(store.sessions / f"{bins(store)[0].stem}.sqlite") as db:
        assert db.execute("SELECT count(*) FROM event WHERE kind = 'truncated_trip'").fetchone() == (1,)


def test_coupure_de_courant_ne_coupe_pas_le_trajet(tmp_path):
    store = trip_store(tmp_path)
    store.store(trip_bytes(moteur(0) + moteur(1000), boot=7), 7, 61000, now=NOW, settle=False)
    store.store(trip_bytes(moteur(0) + moteur(1000), boot=8), 8, 31000, now=NOW, settle=False)
    store.captures.flush()
    assert len(bins(store)) == 1
    assert [f.ms for f in parse_trip(bins(store)[0].read_bytes()).frames] == [0, 1000, 30000, 31000]


def test_longue_coupure_deux_trajets(tmp_path):
    store = trip_store(tmp_path)
    store.store(trip_bytes(moteur(0), boot=7), 7, 301000, now=NOW, settle=False)
    store.store(trip_bytes(moteur(0), boot=8), 8, 1000, now=NOW, settle=False)
    store.captures.flush()
    assert len(bins(store)) == 2


def test_capture_mal_datee_ne_se_recolle_pas(tmp_path):
    store = trip_store(tmp_path)
    store.store(trip_bytes(moteur(0), boot=7), 7, 1000, now=NOW, settle=False)
    fin = store.store(trip_bytes(moteur(0), boot=8), 99, 1, now=NOW, settle=False)
    assert fin.approximate_time
    store.captures.flush()
    assert len(bins(store)) == 2


def test_direct_remplit_le_trajet_au_fil_de_l_eau(tmp_path):
    store = trip_store(tmp_path)
    corps = trip_bytes(TRAJET)
    moitie = 60  # the first engine speed arrived whole
    a = store.captures.append(7, 3, 0, corps[:moitie], 1500, NOW)
    assert a.accepted and a.offset == moitie and a.session_id
    b = store.captures.append(7, 3, moitie, corps[moitie:], 1500, NOW + 1)
    assert b.accepted and b.offset == len(corps) and b.session_id == a.session_id
    assert ("speed_can", 40.0) in live_rows(store, a.session_id)
    assert bins(store) == []


def test_direct_sans_moteur_n_ouvre_pas_de_trajet(tmp_path):
    resultat = trip_store(tmp_path).captures.append(7, 3, 0, trip_bytes(vitesse(0)), 1500, NOW)
    assert resultat.accepted and resultat.session_id is None


def test_direct_decale_rend_l_offset_du_nas(tmp_path):
    store = trip_store(tmp_path)
    corps = trip_bytes(TRAJET)
    assert store.captures.append(7, 3, 5, corps, 1500, NOW) == (0, None, False)
    premier = store.captures.append(7, 3, 0, corps[:50], 1500, NOW)
    renvoi = store.captures.append(7, 3, 0, corps[:50], 1500, NOW)  # acknowledgement lost: the board resends
    assert not renvoi.accepted and renvoi.offset == 50 and renvoi.session_id == premier.session_id


def test_direct_refuse_l_en_tete_d_une_autre_capture(tmp_path):
    store = trip_store(tmp_path)
    with pytest.raises(TripFormatError):
        store.captures.append(8, 3, 0, trip_bytes(TRAJET), 1500, NOW)
    with pytest.raises(TripFormatError):
        store.captures.append(7, 3, 0, b"court", 1500, NOW)


def test_direct_refuse_une_capture_trop_longue(tmp_path, monkeypatch):
    monkeypatch.setattr("dcipher.core.captures.MAX_CAPTURE_BYTES", 10)
    with pytest.raises(TripFormatError):
        trip_store(tmp_path).captures.append(7, 3, 0, trip_bytes(TRAJET), 1500, NOW)


def test_direct_donnees_invalides_capture_refusee_ensuite(tmp_path):
    store = trip_store(tmp_path)
    corps = trip_bytes(TRAJET)
    store.captures.append(7, 3, 0, corps, 1500, NOW)
    invalide = varint(0) + (9 << 11 | 0x100).to_bytes(2, "little")
    with pytest.raises(TripFormatError):
        store.captures.append(7, 3, len(corps), invalide, 1500, NOW)
    assert (store.captures.folder / "7-3.bin").read_bytes() == corps  # and recovery does not trip over it
    assert trip_store(tmp_path).captures.session_ids()
    with pytest.raises(TripFormatError, match="déjà refusée"):
        store.captures.append(7, 3, len(corps), moteur(10), 1500, NOW)


def test_capture_entiere_n_ajoute_que_ce_qui_manque(tmp_path):
    store = trip_store(tmp_path)
    corps = trip_bytes(TRAJET)
    a = store.captures.append(7, 3, 0, corps[:60], 1500, NOW)
    stored = store.store(corps, 7, 2000, NOW + 300)
    assert stored.session_id == a.session_id and not stored.approximate_time
    assert (store.captures.folder / "7-3.bin").read_bytes() == corps
    assert bins(store) == [store.sessions / f"{a.session_id}.bin"]
    assert bins(store)[0].read_bytes() == corps
    with sqlite3.connect(store.sessions / f"{a.session_id}.sqlite") as db:
        assert db.execute("SELECT ended_utc FROM session").fetchone()[0]
    assert store.captures.session_ids() == set()


def test_capture_deja_recue_en_entier(tmp_path):
    store = trip_store(tmp_path)
    corps = trip_bytes(TRAJET)
    store.captures.append(7, 3, 0, corps, 1500, NOW)
    assert store.store(corps, 7, 2000, NOW + 300).decoded and len(bins(store)) == 1


def test_capture_differente_de_ce_qui_a_ete_recu(tmp_path):
    store = trip_store(tmp_path)
    store.captures.append(7, 3, 0, trip_bytes(TRAJET)[:60], 1500, NOW)
    resultat = store.store(trip_bytes(moteur(0, 900) + TRAJET), 7, 2000, NOW + 300)
    assert resultat.session_id.startswith("rejected-") and not resultat.decoded


def test_capture_en_retard_gardee_sans_toucher_le_trajet_ouvert(tmp_path):
    store = trip_store(tmp_path)
    a = trip_bytes(moteur(0), boot=7)
    store.captures.append(7, 3, 0, a, 1500, NOW)
    store.captures.append(8, 3, 0, trip_bytes(moteur(0), boot=8), 1500, NOW + 1)
    assert store.captures.append(7, 3, len(a), moteur(10), 1500, NOW + 2).accepted
    assert (store.captures.folder / "7-3.bin").read_bytes() == a + moteur(10)
    complet = a + moteur(10) + moteur(10)
    store.store(complet, 7, 1500, NOW + 3, settle=False)
    assert (store.captures.folder / "7-3.bin").read_bytes() == complet


def test_trajet_referme_quand_plus_rien_n_arrive(tmp_path):
    store = trip_store(tmp_path)
    store.captures.append(7, 3, 0, trip_bytes(moteur(0)), 1500, NOW)
    store.captures.settle(NOW + SETTLE_SECONDS - 1)
    assert bins(store) == []
    store.captures.settle(NOW + SETTLE_SECONDS)
    assert len(bins(store)) == 1
    store.captures.settle(NOW + 2 * SETTLE_SECONDS)  # nothing open: nothing to do
    assert len(bins(store)) == 1


def frames_publiees(store):
    return [[f.ms for f in parse_trip(b.read_bytes()).frames] for b in bins(store)]


def test_direct_en_retard_apres_le_silence_recolle_le_trajet(tmp_path):
    """Reception cut for more than SETTLE_SECONDS, engine never off: a single trip, same identifier."""
    store = trip_store(tmp_path)
    a = trip_bytes(moteur(0) + moteur(1000))
    premier = store.captures.append(7, 3, 0, a, 1500, NOW)
    store.captures.settle(NOW + SETTLE_SECONDS)
    assert frames_publiees(store) == [[0, 1000]]
    suite = store.captures.append(7, 3, len(a), moteur(60000) + moteur(1000), 1500, NOW + SETTLE_SECONDS + 20)
    assert suite.accepted and suite.session_id == premier.session_id
    assert store.captures.session_ids() == {premier.session_id}  # in progress again: excluded from sync
    assert ("rpm_can", 1600.0) in live_rows(store, premier.session_id)
    store.captures.flush()
    assert frames_publiees(store) == [[0, 1000, 61000, 62000]]
    manifeste = json.loads(next(store.captures.trips.glob("7-3-*.json")).read_text(encoding="utf-8"))
    assert manifeste == {"session": premier.session_id, "done": True}


def test_direct_en_retard_apres_l_arret_du_moteur_ouvre_un_autre_trajet(tmp_path):
    store = trip_store(tmp_path)
    a = trip_bytes(moteur(0))
    store.captures.append(7, 3, 0, a, 1500, NOW)
    store.captures.settle(NOW + SETTLE_SECONDS)
    avant = bins(store)[0].stat().st_mtime_ns
    store.captures.append(7, 3, len(a), moteur(130000), 1500, NOW + SETTLE_SECONDS + 1)
    store.captures.flush()
    assert frames_publiees(store) == [[0], [0]]
    assert bins(store)[0].stat().st_mtime_ns == avant  # the first one is not published again


def test_morceau_sans_trame_entiere_attend_le_suivant_pour_recoller(tmp_path):
    store = trip_store(tmp_path)
    a = trip_bytes(moteur(0))
    store.captures.append(7, 3, 0, a, 1500, NOW)
    store.captures.settle(NOW + SETTLE_SECONDS)
    suite = moteur(30000)
    store.captures.append(7, 3, len(a), suite[:2], 1500, NOW + SETTLE_SECONDS + 1)
    store.captures.append(7, 3, len(a) + 2, suite[2:], 1500, NOW + SETTLE_SECONDS + 2)
    store.captures.flush()
    assert frames_publiees(store) == [[0, 30000]]


def test_fin_envoyee_d_un_bloc_apres_le_silence_recolle_le_trajet(tmp_path):
    store = trip_store(tmp_path)
    a = trip_bytes(moteur(0))
    store.captures.append(7, 3, 0, a, 1500, NOW)
    store.captures.settle(NOW + SETTLE_SECONDS)
    store.store(a + moteur(30000), 7, 31500, NOW + SETTLE_SECONDS + 5)
    assert frames_publiees(store) == [[0, 30000]]


def test_trajet_recolle_survit_a_un_redemarrage_du_service(tmp_path):
    a = trip_bytes(moteur(0))
    store = trip_store(tmp_path)
    store.captures.append(7, 3, 0, a, 1500, NOW)
    store.captures.settle(NOW + SETTLE_SECONDS)
    store.captures.append(7, 3, len(a), moteur(30000), 1500, NOW + SETTLE_SECONDS + 1)
    relance = trip_store(tmp_path)  # same folder, nothing left in memory
    relance.captures.flush()
    assert frames_publiees(relance) == [[0, 30000]]


def test_redemarrage_du_service_pendant_la_pause_recolle_aussi(tmp_path):
    a = trip_bytes(moteur(0))
    store = trip_store(tmp_path)
    store.captures.append(7, 3, 0, a, 1500, NOW)
    store.captures.settle(NOW + SETTLE_SECONDS)
    relance = trip_store(tmp_path)  # restarted before the rest arrived
    assert relance.captures.session_ids() == set()
    suite = relance.captures.append(7, 3, len(a), moteur(30000), 1500, NOW + SETTLE_SECONDS + 5)
    assert suite.session_id is not None and relance.captures.session_ids() == {suite.session_id}
    relance.captures.flush()
    assert frames_publiees(relance) == [[0, 30000]]


def test_recollage_d_un_trajet_a_cheval_sur_deux_captures(tmp_path):
    store = trip_store(tmp_path)
    store.captures.append(7, 3, 0, trip_bytes(moteur(0), boot=7), 1500, NOW)
    b = trip_bytes(moteur(0), boot=8)
    store.captures.append(8, 3, 0, b, 1500, NOW + 10)  # power cut: the next capture continues
    store.captures.settle(NOW + 10 + SETTLE_SECONDS)
    store.captures.append(8, 3, len(b), moteur(20000), 1500, NOW + 10 + SETTLE_SECONDS + 1)
    store.captures.flush()
    assert len(bins(store)) == 1
    assert len(frames_publiees(store)[0]) == 3


def test_reprise_apres_redemarrage_du_service(tmp_path):
    corps = trip_bytes(TRAJET)
    moitie = 60  # the first engine speed arrived whole
    a = trip_store(tmp_path).captures.append(7, 3, 0, corps[:moitie], 1500, NOW)
    store = trip_store(tmp_path)  # same folder, nothing left in memory
    assert store.captures.session_ids() == {a.session_id}
    b = store.captures.append(7, 3, moitie, corps[moitie:], 1500, NOW + 1)
    assert b.accepted and b.session_id == a.session_id
    assert ("speed_can", 40.0) in live_rows(store, a.session_id)


def test_reprise_d_un_trajet_a_cheval_sur_deux_captures(tmp_path):
    premier = trip_store(tmp_path)
    premier.store(trip_bytes(moteur(0) + moteur(1000), boot=7), 7, 61000, now=NOW, settle=False)
    premier.store(trip_bytes(moteur(0), boot=8), 8, 31000, now=NOW, settle=False)
    store = trip_store(tmp_path)
    store.captures.flush()
    assert len(bins(store)) == 1
    assert [f.ms for f in parse_trip(bins(store)[0].read_bytes()).frames] == [0, 1000, 30000]


def test_reprise_ne_republie_pas_un_trajet_fini(tmp_path):
    premier = trip_store(tmp_path)
    premier.store(trip_bytes(moteur(0) + vitesse(130000)), 7, 150000, now=NOW, settle=False)
    assert len(bins(premier)) == 1
    avant = bins(premier)[0].stat().st_mtime_ns
    store = trip_store(tmp_path)
    store.captures.flush()
    assert len(bins(store)) == 1 and bins(store)[0].stat().st_mtime_ns == avant


def test_reprise_trajet_fini_dans_la_capture_suivante(tmp_path):
    premier = trip_store(tmp_path)
    premier.store(trip_bytes(moteur(0), boot=7), 7, 61000, now=NOW, settle=False)
    premier.store(trip_bytes(vitesse(1000), boot=8), 8, 6000, now=NOW + 65, settle=False)
    assert len(bins(premier)) == 1
    store = trip_store(tmp_path)
    store.captures.flush()
    assert len(bins(store)) == 1


@pytest.mark.parametrize("contenu", ["{pas du json", "[1]"])
def test_etat_abime_ignore_au_demarrage(tmp_path, contenu):
    store = trip_store(tmp_path)
    (store.captures.folder / "latest").write_text("1-1", encoding="ascii")
    (store.captures.folder / "1-1.json").write_text(contenu, encoding="utf-8")
    assert trip_store(tmp_path).captures.session_ids() == set()


def test_decodage_impossible_signale(tmp_path, monkeypatch):
    store = trip_store(tmp_path)
    monkeypatch.setattr(store, "_decode", lambda *a: (_ for _ in ()).throw(sqlite3.Error("x")))
    resultat = store.store(trip_bytes(TRAJET), 7, 61000, now=NOW)
    assert not resultat.decoded and len(bins(store)) == 1


def test_synchro_ignore_le_trajet_ouvert_jusqu_a_sa_fin(tmp_path):
    store = trip_store(tmp_path)
    corps = trip_bytes(TRAJET)
    a = store.captures.append(7, 3, 0, corps, 1500, NOW)
    assert store.list_files() == []
    store.store(corps, 7, 2000, NOW + 300)
    assert {f"{a.session_id}.bin", f"{a.session_id}.sqlite", f"{a.session_id}.log"} <= {
        f["name"] for f in store.list_files()
    }


def test_direct_lu_comme_sur_le_montage_du_nas(tmp_path, monkeypatch):
    """Read-only folder: the database with a classic journal is read without immutable, and sees additions."""
    store = trip_store(tmp_path)
    corps = trip_bytes(TRAJET)
    a = store.captures.append(7, 3, 0, corps[:60], 1500, time.time())
    vue = SessionStore(store.sessions, store.defs)
    monkeypatch.setattr("dcipher.viewer.sessions.os.access", lambda *_: False)
    info = vue.find(a.session_id)
    assert info["live"] and not info["ended"]
    avant = info["samples"]
    store.captures.append(7, 3, 60, corps[60:], 1500, time.time())
    assert vue.find(a.session_id)["samples"] > avant


class Http:
    def __init__(self, port):
        self.port = port

    def post(self, query, body, token=TOKEN):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("POST", f"/api/trip/live?{query}", body, {"Authorization": f"Bearer {token}"})
        response = conn.getresponse()
        return response.status, json.loads(response.read())


@pytest.fixture
def serveur_direct(tmp_path):
    store = trip_store(tmp_path)
    server = make_ingest_server(store, TOKEN, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    yield Http(server.server_address[1]), store
    server.shutdown()
    server.server_close()


def test_http_direct_accepte_puis_signale_le_decalage(serveur_direct):
    client, store = serveur_direct
    corps = trip_bytes(TRAJET)
    statut, reponse = client.post("boot=7&session=3&offset=0&uptime_ms=1500", corps)
    assert statut == 200 and reponse["offset"] == len(corps)
    statut, reponse = client.post("boot=7&session=3&offset=0&uptime_ms=1500", corps)
    assert statut == 409 and reponse["offset"] == len(corps)
    assert store.captures.session_ids() == {reponse["session"]}


@pytest.mark.parametrize(
    ("query", "attendu"),
    [("boot=7&session=3&offset=x&uptime_ms=1", 400), ("boot=7&session=3&offset=-1&uptime_ms=1", 400)],
)
def test_http_direct_refuse_les_parametres_invalides(serveur_direct, query, attendu):
    assert serveur_direct[0].post(query, b"x")[0] == attendu


def test_http_direct_exige_le_jeton_et_un_trajet_valable(serveur_direct):
    client, _ = serveur_direct
    assert client.post("boot=7&session=3&offset=0&uptime_ms=1", b"x", token="mauvais")[0] == 401
    assert client.post("boot=7&session=3&offset=0&uptime_ms=1", b"x")[0] == 422


def test_serveur_referme_les_trajets_et_survit_a_une_erreur(tmp_path, monkeypatch, capsys):
    store = trip_store(tmp_path)
    server = make_ingest_server(store, TOKEN, "127.0.0.1", 0)
    appels = []
    monkeypatch.setattr(store, "settle", lambda: appels.append(1))
    server.service_actions()
    server.service_actions()  # too early: once is enough
    assert appels == [1]
    server._settled_at = -1e9
    monkeypatch.setattr(store, "settle", lambda: (_ for _ in ()).throw(ValueError("x")))
    server.service_actions()
    assert "fin de trajet impossible" in capsys.readouterr().out
    server.server_close()


def lire_liste(server, etag=None, token=TOKEN, fmt=None):
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    headers = {"Authorization": f"Bearer {token}"}
    if etag is not None:
        headers["If-None-Match"] = etag
    conn.request("GET", "/api/poll" + (f"?format={fmt}" if fmt else ""), headers=headers)
    reponse = conn.getresponse()
    corps = reponse.read()
    conn.close()
    if fmt == "text" and reponse.status == 200:
        return reponse.status, reponse.getheader("ETag"), corps.decode()
    return reponse.status, reponse.getheader("ETag"), json.loads(corps) if corps else None


def test_liste_d_interrogation_servie_a_la_carte(serveur):
    code, etag, liste = lire_liste(serveur)
    assert code == 200 and etag == f'"{liste["etag"]}"'
    assert liste["requests"][0] == {"name": "rpm", "service": 1, "ident": 0x0C, "period_ms": 500}
    assert lire_liste(serveur, etag) == (304, etag, None)
    assert lire_liste(serveur, liste["etag"])[0] == 304
    assert lire_liste(serveur, '"autre"')[0] == 200
    assert lire_liste(serveur, token="x" * 40)[0] == 401


def test_liste_d_interrogation_au_format_de_la_carte(serveur):
    _, etag_json, liste = lire_liste(serveur)
    code, etag, texte = lire_liste(serveur, fmt="text")
    assert code == 200 and etag == etag_json  # same content, same hash
    assert texte.startswith("dcipher-poll 1\n") and f"etag {liste['etag']}\n" in texte
    assert "\nreq 01 0C 500\n" in texte and texte.endswith(f"end {len(liste['requests'])}\n")
    assert lire_liste(serveur, etag, fmt="text") == (304, etag, None)
    code, _, reponse = lire_liste(serveur, fmt="xml")
    assert code == 400 and "format" in reponse["error"]


def test_liste_d_interrogation_invalide_non_servie(magasin, capsys):
    magasin.defs = dataclasses.replace(magasin.defs, min_interval=0.01)
    server = make_ingest_server(magasin, TOKEN, "127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        code, _, reponse = lire_liste(server)
    finally:
        server.shutdown()
        server.server_close()
    assert code == 503 and "min_interval" in reponse["error"]
    assert "la carte garde la sienne" in capsys.readouterr().out


def lire_reglages(server, etag=None, token=TOKEN, fmt="text"):
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    headers = {"Authorization": f"Bearer {token}"}
    if etag is not None:
        headers["If-None-Match"] = etag
    conn.request("GET", "/api/config" + (f"?format={fmt}" if fmt else ""), headers=headers)
    reponse = conn.getresponse()
    corps = reponse.read().decode()
    conn.close()
    return reponse.status, reponse.getheader("ETag"), corps


@pytest.fixture
def serveur_reglages(magasin, tmp_path):
    chemin = tmp_path / "config" / "board.env"
    server = make_ingest_server(magasin, TOKEN, "127.0.0.1", 0, BoardConfigFile(chemin, TOKEN.encode()))
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    yield server, chemin
    server.shutdown()
    server.server_close()


def test_reglages_de_la_carte(serveur_reglages, capsys):
    server, chemin = serveur_reglages
    assert lire_reglages(server)[0] == 404  # no file: the board keeps what it has
    chemin.parent.mkdir()
    chemin.write_text("WIFI_SSID=Home\nWIFI_PASS=secret-password\nPOLL=0\n")
    code, etag, texte = lire_reglages(server)
    assert code == 200 and texte.startswith("dcipher-config 1\n") and etag == f'"{texte.splitlines()[1][5:]}"'
    assert b"secret-password".hex() in texte and texte.endswith("poll 0\nend 1\n")
    assert lire_reglages(server, etag) == (304, etag, "")
    assert lire_reglages(server, token="x" * 40)[0] == 401
    code, _, corps = lire_reglages(server, fmt="json")  # no JSON form: secrets only in the board's format
    assert code == 400 and "text" in corps
    assert lire_reglages(server, fmt=None)[0] == 400
    chemin.write_text("WIFI_SSID=Home\nWIFI_PASS=short\n")
    code, _, corps = lire_reglages(server)
    assert code == 503 and "WIFI_PASS" in corps and "short" not in corps
    sortie = capsys.readouterr().out
    assert "elle garde les siens" in sortie and "secret" not in sortie and "short" not in sortie


def test_reglages_sans_fichier_configure(serveur):
    assert lire_reglages(serveur)[0] == 404


def test_option_board_config(monkeypatch, tmp_path):
    vus = {}

    class Faux:
        server_address = ("127.0.0.1", 1)

        def serve_forever(self):
            raise KeyboardInterrupt

        def server_close(self):
            pass

    def faux_serveur(store, token, host, port, config):
        vus["config"] = config
        return Faux()

    monkeypatch.setattr(server_commands, "make_ingest_server", faux_serveur)
    jeton = tmp_path / "token"
    jeton.write_text(TOKEN)
    chemin = tmp_path / "board.env"
    racine = tmp_path / "root"
    assert (
        cli.main(
            [
                "ingest",
                "--root",
                str(racine),
                "--token-file",
                str(jeton),
                "--defs",
                str(REELLES),
                "--board-config",
                str(chemin),
            ]
        )
        == 0
    )
    assert vus["config"].path == chemin and vus["config"]._secret == TOKEN.encode()
