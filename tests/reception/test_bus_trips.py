"""Trips drawn from the whole-bus archive: block reading and writing, cutting, live, recovery, dating."""

import hashlib
import io
import itertools
import json
import sqlite3
import threading
import time
from datetime import UTC, datetime

import pytest
from tripdata import (
    BOARD_TOKEN,
    CARD,
    NOW,
    ROULAGE,
    autre,
    bins,
    bus_store,
    call,
    capture,
    frame,
    ingest_server,
    moteur,
    sector,
    sectors,
    varint,
)

from dcipher.application.ports.written_piece import WrittenPiece
from dcipher.domain.dating.arrival import Arrival
from dcipher.domain.dating.clock_calibration import ClockCalibration
from dcipher.domain.trip.trip import Trip
from dcipher.domain.trip.trip_event import TripEvent
from dcipher.domain.trip.trip_frame import TripFrame
from dcipher.infrastructure.archive.sector_parser import FLAG_FIRST, PAYLOAD_MAX, SECTOR_SIZE
from dcipher.infrastructure.background.cutting_thread import CuttingThread
from dcipher.infrastructure.captures import capture_folder
from dcipher.infrastructure.captures.capture_store import SETTLE_SECONDS
from dcipher.infrastructure.tripformat import trip_reader
from dcipher.infrastructure.tripformat.trip_format_error import TripFormatError
from dcipher.infrastructure.tripformat.trip_parser import EVENT_FLAG, HEADER, TripParser
from dcipher.infrastructure.tripformat.trip_reader import TripReader
from dcipher.infrastructure.tripformat.trip_writer import TripWriter


def rows(store, session_id):
    with sqlite3.connect(store.sessions / f"{session_id}.sqlite") as db:
        return db.execute("SELECT signal, value FROM sample ORDER BY rowid").fetchall()


# ------------------------------------------------------------ format, in blocks ----


@pytest.fixture
def petits_blocs(monkeypatch):
    """7-byte blocks: each record straddles several reads."""
    monkeypatch.setattr(trip_reader, "READ_BLOCK", 7)
    monkeypatch.setattr(capture_folder, "READ_BLOCK", 7)


def test_lecture_par_blocs_identique_a_la_lecture_entiere(tmp_path, petits_blocs):
    corps = capture(moteur(0) + autre(10) + moteur(90))
    chemin = tmp_path / "c.bin"
    chemin.write_bytes(corps)
    lecteur = TripReader(chemin)
    attendu = TripParser.parse(corps)
    assert lecteur.header.boot_id == 7 and lecteur.header.firmware == "auto-20-wican"
    assert list(lecteur) == attendu.frames and not lecteur.truncated


def test_lecture_limitee_et_fin_coupee(tmp_path):
    corps = capture(moteur(0) + autre(10))
    chemin = tmp_path / "c.bin"
    chemin.write_bytes(corps)
    limite = TripReader(chemin, HEADER.size + 5)  # engine speed frame split in two
    assert list(limite) == [] and limite.truncated
    entier = TripReader(chemin, len(corps))
    assert len(list(entier)) == 2 and not entier.truncated
    chemin.write_bytes(corps[:10])
    with pytest.raises(TripFormatError, match="shorter"):
        TripReader(chemin)


def test_ecriture_au_fil_de_l_eau_et_temps_qui_recule():
    out = io.BytesIO()
    writer = TripWriter(out, Trip("poll", 7, 3, 1000, "x"))
    writer.add(TripFrame(100, 0x186, b"\x01"))
    writer.add(TripFrame(90, 0x187, b"\x02"))  # goes backwards: brought back to 100
    writer.add(TripEvent(150, "bus_off", "00"))
    relu = TripParser.parse(out.getvalue())
    assert [f.ms for f in relu.frames] == [100, 100] and relu.events == [TripEvent(150, "bus_off", "00")]
    assert relu.mode == "poll" and relu.session == 3


# ------------------------------------------------------------ archive: what is written ----


def test_archive_dit_ce_qu_elle_vient_d_ecrire_par_capture(tmp_path):
    store = bus_store(tmp_path)
    a, suivant = sectors(capture(ROULAGE[:6000], session=1), 1, session=1)
    b, _ = sectors(capture(ROULAGE[:100], session=2), suivant, session=2)
    resultat = store.archive.receive(CARD, 1, a + b)
    noms = [(stem, offset) for stem, offset, _ in resultat.written]
    assert noms == [("0000000001", 0), (f"{suivant:010d}", 0)]
    assert resultat.written[0][2] == capture(ROULAGE[:6000], session=1)
    assert store.archive.receive(CARD, 1, a).written == ()  # resend: nothing written


def test_suite_d_une_capture_ecrite_a_son_offset(tmp_path):
    store = bus_store(tmp_path)
    corps = capture(ROULAGE[:9000])
    raw, _ = sectors(corps, 1)
    store.archive.receive(CARD, 1, raw[:SECTOR_SIZE])
    suite = store.archive.receive(CARD, 2, raw[SECTOR_SIZE:])
    assert [(s, o) for s, o, _ in suite.written] == [("0000000001", PAYLOAD_MAX)]


# ------------------------------------------------------------ trips drawn from the archive ----


def test_trajet_tire_de_l_archive_garde_tout_le_bus(tmp_path, petits_blocs):
    store = bus_store(tmp_path)
    corps = capture(ROULAGE + autre(4000) + autre(2000))  # the last one, 6 s after the last engine speed: outside
    raw, _ = sectors(corps, 1)
    moitie = (len(raw) // SECTOR_SIZE // 2) * SECTOR_SIZE
    store.receive_archive(CARD, 1, raw[:moitie], now=NOW)
    (ouvert,) = store.session_ids()
    assert bins(store) == [] and rows(store, ouvert)  # live: the database fills up during reception
    store.receive_archive(CARD, moitie // SECTOR_SIZE + 1, raw[moitie:], now=NOW + 1)
    store.settle(NOW + 1 + SETTLE_SECONDS)
    (publie,) = bins(store)
    assert publie.stem == ouvert and store.session_ids() == set()
    trajet = TripParser.parse(publie.read_bytes())
    assert {f.can_id for f in trajet.frames} == {0x186, 0x123, 0x7FF}  # unfiltered
    assert len(trajet.frames) == 3 * 600 + 1  # all but what follows the last engine speed by more than TAIL_S
    assert (store.sessions / f"{ouvert}.sqlite").exists() and (store.sessions / f"{ouvert}.log").exists()
    assert not list(store.sessions.glob(".*.tmp"))


def test_capture_sans_moteur_ne_donne_aucun_trajet(tmp_path):
    store = bus_store(tmp_path)
    store.receive_archive(CARD, 1, sectors(capture(autre(0) * 50), 1)[0], now=NOW)
    store.settle(NOW + SETTLE_SECONDS)
    assert store.session_ids() == set() and bins(store) == []


def test_heure_de_la_carte_date_la_capture(tmp_path):
    store = bus_store(tmp_path)
    raw, _ = sectors(capture(moteur(0) + moteur(100), start=1000), 1)
    store.receive_archive(CARD, 1, raw, boot=7, uptime_ms=61000, now=NOW)
    (ouvert,) = store.session_ids()
    debut = NOW - (61000 - 1000) / 1000  # same board boot: exact time
    assert ouvert == datetime.fromtimestamp(debut, UTC).strftime("%Y%m%dT%H%M%SZ")


def test_trajet_recolle_quand_l_archive_reprend_apres_un_silence(tmp_path):
    store = bus_store(tmp_path)
    raw, _ = sectors(capture(ROULAGE), 1)
    store.receive_archive(CARD, 1, raw[:SECTOR_SIZE], now=NOW)
    store.settle(NOW + SETTLE_SECONDS)  # nothing more: closed as a precaution
    (premier,) = bins(store)
    store.receive_archive(CARD, 2, raw[SECTOR_SIZE:], now=NOW + 2 * SETTLE_SECONDS)
    assert store.session_ids() == {premier.stem}  # same capture, engine never off: reopened
    store.settle(NOW + 4 * SETTLE_SECONDS)
    assert [b.stem for b in bins(store)] == [premier.stem]
    assert len(TripParser.parse(premier.read_bytes()).frames) == 3 * 600


def horloge(delai, minutes):
    """Vehicle minute counter (0x350, bytes 1 to 3)."""
    return frame(delai, 0x350, b"\x00" + minutes.to_bytes(3, "big") + bytes(4))


def metas(store):
    """Date source of each capture, in archive order."""
    dossier = store.root / "bus" / CARD
    return [json.loads(m.read_text())["source"] for m in sorted(dossier.glob("*.json"))]


def route_coupee_par_des_redemarrages(store, ecart_reel=4.0, erreur_compteur=13.0, boot_b=8):
    """Three captures of the same drive, the board restarted between each one (boots 7, `boot_b`, 9).

    A is sent during its boot (exact time); B only arrives at the next boot (minute counter, `erreur_compteur` s
    late); C is sent during its boot. B starts `ecart_reel` s after A.
    Returns the real start of each capture.
    """
    debut_a = NOW - 70
    raw, suivant = sectors(capture(ROULAGE, session=1, boot=7, start=1000), 1, session=1)
    store.receive_archive(CARD, 1, raw, boot=7, uptime_ms=71_000, now=NOW)
    debut_b = debut_a + 60 + ecart_reel  # last record of A at 60 s
    minutes = 5_000_000
    store.clock.save(ClockCalibration(debut_b + erreur_compteur - minutes * 60, minutes))
    raw, apres = sectors(capture(horloge(0, minutes) + ROULAGE, session=1, boot=boot_b), suivant, session=1)
    store.receive_archive(CARD, suivant, raw, boot=9, uptime_ms=5_000, now=NOW + 1)
    debut_c = debut_b + 60 + 4.0
    raw, _ = sectors(capture(ROULAGE, session=1, boot=9, start=1000), apres, session=1)
    recu_c = debut_c + 70
    store.receive_archive(CARD, apres, raw, boot=9, uptime_ms=1000 + round((recu_c - debut_c) * 1000), now=recu_c)
    return debut_a, debut_b, debut_c


def test_capture_d_un_redemarrage_en_route_datee_a_la_suite_de_la_precedente(tmp_path):
    store = bus_store(tmp_path)
    debut_a, _, debut_c = route_coupee_par_des_redemarrages(store)
    assert metas(store) == ["same_boot", "chained", "same_boot"]
    store.settle(debut_c + 70 + SETTLE_SECONDS)
    (trajet,) = bins(store)  # without chaining, B would overlap C by 9 s: trip cut in two
    frames = TripParser.parse(trajet.read_bytes()).frames
    assert len(frames) == 3 * 3 * 600 + 1
    assert frames[-1].ms / 1000 == pytest.approx(debut_c + 60 - (debut_a + 0.05), abs=0.01)


def test_compteur_trop_loin_de_l_enchainement_garde_sa_date(tmp_path):
    """Board off much longer than a restart: B is not attached to A, two trips."""
    store = bus_store(tmp_path)
    *_, debut_c = route_coupee_par_des_redemarrages(store, ecart_reel=600.0, erreur_compteur=0.0)
    assert metas(store) == ["same_boot", "vehicle_clock", "same_boot"]
    store.settle(debut_c + 70 + SETTLE_SECONDS)
    assert len(bins(store)) == 2


def test_capture_du_meme_demarrage_jamais_enchainee(tmp_path):
    store = bus_store(tmp_path)
    route_coupee_par_des_redemarrages(store, boot_b=7)
    assert metas(store)[1] == "vehicle_clock"


def test_reprise_apres_redemarrage_du_service(tmp_path):
    raw, _ = sectors(capture(ROULAGE), 1)
    bus_store(tmp_path).receive_archive(CARD, 1, raw[:SECTOR_SIZE], now=NOW)
    store = bus_store(tmp_path)  # same folder, nothing left in memory
    (ouvert,) = store.session_ids()
    store.receive_archive(CARD, 2, raw[SECTOR_SIZE:], now=NOW + 1)
    store.settle(NOW + 1 + SETTLE_SECONDS)
    assert [b.stem for b in bins(store)] == [ouvert]


def test_capture_illisible_ecartee_sans_bloquer_l_archive(tmp_path, capsys):
    store = bus_store(tmp_path)
    abimee = capture(moteur(0) + varint(0) + (15 << 11 | 0x100).to_bytes(2, "little"))  # dlc 15 impossible
    raw, suivant = sectors(abimee, 1)
    resultat = store.receive_archive(CARD, 1, raw, now=NOW)
    assert resultat.stored == 1 and "left out of the cutting" in capsys.readouterr().out
    store.receive_archive(CARD, 1, raw, now=NOW)  # resend: nothing more
    bonne, _ = sectors(capture(moteur(0) + moteur(100), session=2), suivant, session=2)
    store.receive_archive(CARD, suivant, bonne, now=NOW + 1)
    assert len(store.session_ids()) == 1  # the next capture is cut normally


def test_capture_sans_son_debut_ecartee(tmp_path, capsys):
    bus = bus_store(tmp_path).cutting.cutter(CARD)
    bus.received(WrittenPiece("0000000009", 4064, autre(0)), Arrival(0, 0, NOW))
    assert "without its start" in capsys.readouterr().out
    bus.received(WrittenPiece("0000000009", 4064, autre(0)), Arrival(0, 0, NOW))  # already set aside: silent
    assert capsys.readouterr().out == ""


def test_reprise_ignore_ce_qui_n_est_pas_un_dossier_de_carte(tmp_path):
    (tmp_path / "data" / "bus").mkdir(parents=True)
    (tmp_path / "data" / "bus" / "note.txt").write_text("x")
    assert bus_store(tmp_path).session_ids() == set()


# ------------------------------------------------------------ HTTP and command ----


@pytest.fixture
def serveur(tmp_path):
    with ingest_server(bus_store(tmp_path)) as server:
        yield server


def put(server, query, body):
    return call(server, "PUT", f"/api/archive?{query}", body, token=BOARD_TOKEN)


def test_http_heure_de_la_carte_facultative(serveur):
    raw, _ = sectors(capture(moteur(0) + moteur(100)), 1)
    sha = hashlib.sha256(raw).hexdigest()
    count = len(raw) // SECTOR_SIZE
    status, _ = put(serveur, f"card={CARD}&first=1&count={count}&sha256={sha}&boot=7&uptime_ms=-1", raw)
    assert status == 400
    status, reponse = put(serveur, f"card={CARD}&first=1&count={count}&sha256={sha}&boot=7&uptime_ms=61000", raw)
    assert status == 200 and reponse["stored"] == count
    serveur.cutting.join()
    assert len(serveur.store.session_ids()) == 1


def test_reprise_quand_la_derniere_capture_a_disparu(tmp_path):
    raw, _ = sectors(capture(autre(0) * 20), 1)
    bus_store(tmp_path).receive_archive(CARD, 1, raw, now=NOW)
    (tmp_path / "data" / "archive" / CARD / "0000000001.bin").unlink()  # removed by hand
    assert bus_store(tmp_path).session_ids() == set()


# ------------------------------------------------- re-dating on the time anchor ----


def repere(delai, unix_s):
    """Time anchor written by the board when it receives the time from the NAS."""
    return (
        varint(delai) + (EVENT_FLAG | 5).to_bytes(2, "little") + bytes([8]) + round(unix_s * 1000).to_bytes(8, "little")
    )


# The anchor arrives after 20 s of driving: beyond the first sector, which has already dated the capture.
AVANT_REPERE = b"".join(moteur(50) + autre(25) + autre(25, 0x7FF) for _ in range(200))
APRES_REPERE = b"".join(moteur(50) + autre(25) + autre(25, 0x7FF) for _ in range(400))


def capture_avec_repere(debut, boot, erreur=0.0):
    """One minute of driving; the time anchor arrives after 20 s, wrong by `erreur` s."""
    corps = capture(AVANT_REPERE + repere(0, debut + 20 + erreur) + APRES_REPERE, session=1, boot=boot, start=1000)
    assert corps.index(APRES_REPERE) > PAYLOAD_MAX
    return corps


def envoie_en_retard(store, corps, premier, debut, boot, retard):
    """The first sector alone, dated by the boot with `retard` s of error (upload time), then the rest."""
    raw, suivant = sectors(corps, premier, session=1)
    recu = debut + 20
    store.receive_archive(CARD, premier, raw[:SECTOR_SIZE], boot=boot, uptime_ms=21_000, now=recu + retard)
    store.receive_archive(CARD, premier + 1, raw[SECTOR_SIZE:], boot=boot, uptime_ms=22_000, now=recu + 1)
    return suivant


def ecarts(frames, seuil=1.0):
    return [round((b.ms - a.ms) / 1000, 3) for a, b in itertools.pairwise(frames) if b.ms - a.ms > seuil * 1000]


def debut_publie(store, session_id):
    with sqlite3.connect(store.sessions / f"{session_id}.sqlite") as db:
        return db.execute("SELECT * FROM session").fetchone()[1]


def test_trajet_publie_redate_sur_les_reperes_arrives_apres_la_datation(tmp_path):
    """The different errors of the two captures hid the real 2.8 s gap between them."""
    store = bus_store(tmp_path)
    debut_a = NOW - 200
    debut_b = debut_a + 60 + 2.8
    suivant = envoie_en_retard(store, capture_avec_repere(debut_a, 7), 1, debut_a, 7, retard=5.0)
    envoie_en_retard(store, capture_avec_repere(debut_b, 8), suivant, debut_b, 8, retard=3.0)
    (ouvert,) = store.session_ids()
    assert ouvert == datetime.fromtimestamp(debut_a + 5.05, UTC).strftime("%Y%m%dT%H%M%SZ")
    store.settle(NOW + SETTLE_SECONDS)
    (publie,) = bins(store)
    assert publie.stem == ouvert  # same identifier: the replayed trip lands on its manifest
    frames = TripParser.parse(publie.read_bytes()).frames
    assert ecarts(frames) == [2.85]  # last record of A at 60 s, first engine speed of B at 50 ms
    assert len(frames) == 2 * 3 * 600
    assert debut_publie(store, ouvert) == datetime.fromtimestamp(debut_a + 0.05, UTC).isoformat(timespec="milliseconds")
    assert [json.loads(m.read_text())["source"] for m in sorted((store.root / "bus" / CARD).glob("0*.json"))] == [
        "same_boot",
        "same_boot",
    ]  # the metadata keep the cutting time


def test_capture_enchainee_sans_repere_suit_le_decalage_de_la_precedente(tmp_path):
    store = bus_store(tmp_path)
    debut_a = NOW - 200
    suivant = envoie_en_retard(store, capture_avec_repere(debut_a, 7), 1, debut_a, 7, retard=5.0)
    minutes = 5_000_000
    debut_b = debut_a + 60 + 4.0
    store.clock.save(ClockCalibration(debut_b + 5.0 + 20 - minutes * 60, minutes))  # counter: 20 s of error
    raw, _ = sectors(capture(horloge(0, minutes) + ROULAGE, session=1, boot=8), suivant, session=1)
    store.receive_archive(CARD, suivant, raw, boot=9, uptime_ms=5_000, now=NOW)
    assert metas(store) == ["same_boot", "chained"]
    store.settle(NOW + SETTLE_SECONDS)
    (publie,) = bins(store)
    frames = TripParser.parse(publie.read_bytes()).frames
    assert ecarts(frames) == [4.0]  # B stays CHAIN_GAP_S from A, both moved back by 5 s
    assert debut_publie(store, publie.stem) == datetime.fromtimestamp(debut_a + 0.05, UTC).isoformat(
        timespec="milliseconds"
    )


def test_repere_trop_loin_de_l_heure_du_decoupage_ignore(tmp_path):
    store = bus_store(tmp_path)
    debut_a = NOW - 200
    envoie_en_retard(store, capture_avec_repere(debut_a, 7, erreur=-300.0), 1, debut_a, 7, retard=5.0)
    store.settle(NOW + SETTLE_SECONDS)
    (publie,) = bins(store)
    assert debut_publie(store, publie.stem) == datetime.fromtimestamp(debut_a + 5.05, UTC).isoformat(
        timespec="milliseconds"
    )


def test_capture_redatee_sur_la_precedente_repoussee_a_sa_suite(tmp_path):
    """B's anchor wrong by 3 s backwards: B would overlap A, it starts right after."""
    store = bus_store(tmp_path)
    debut_a = NOW - 200
    debut_b = debut_a + 60 + 2.0
    suivant = envoie_en_retard(store, capture_avec_repere(debut_a, 7), 1, debut_a, 7, retard=0.0)
    envoie_en_retard(store, capture_avec_repere(debut_b, 8, erreur=-3.0), suivant, debut_b, 8, retard=0.0)
    store.settle(NOW + SETTLE_SECONDS)
    (publie,) = bins(store)
    frames = TripParser.parse(publie.read_bytes()).frames
    assert ecarts(frames, seuil=0.06) == [] and all(a.ms <= b.ms for a, b in itertools.pairwise(frames))
    assert len(frames) == 2 * 3 * 600


def test_http_heure_de_reception_prise_avant_le_corps(serveur, monkeypatch):
    """The body takes time to arrive over the hotspot: dating takes the time at the start of the request."""
    debut = [NOW]

    class Horloge:
        @staticmethod
        def time():
            debut[0] += 7.0  # each time reading arrives 7 s later
            return debut[0]

        monotonic = staticmethod(lambda: 0.0)

    monkeypatch.setattr("dcipher.web.http.service_handler.time", Horloge)
    raw, _ = sectors(capture(moteur(0) + moteur(100), start=1000), 1)
    sha = hashlib.sha256(raw).hexdigest()
    count = len(raw) // SECTOR_SIZE
    status, _ = put(serveur, f"card={CARD}&first=1&count={count}&sha256={sha}&boot=7&uptime_ms=61000", raw)
    assert status == 200
    serveur.cutting.join()
    (ouvert,) = serveur.store.session_ids()
    assert ouvert == datetime.fromtimestamp(NOW + 7.0 - 60, UTC).strftime("%Y%m%dT%H%M%SZ")


# ------------------------------------------------- reattach, restart, captures straddled ----


def envoi(store, body, first, session, now=NOW, uptime_ms=61000):
    """Sends a capture without letting the trip close; returns the number of the next sector."""
    raw, following = sectors(body, first, session)
    store.receive_archive(CARD, first, raw, 7, uptime_ms, now)
    return following


def morceaux(first, session, *payloads):
    """A capture in sectors of chosen payloads (the board writes partial sectors when it syncs)."""
    return [sector(first + k, p, session, FLAG_FIRST if k == 0 else 0) for k, p in enumerate(payloads)]


def frames_publiees(store):
    return [[f.ms for f in TripParser.parse(b.read_bytes()).frames] for b in bins(store)]


def test_trajet_a_cheval_sur_deux_captures_survit_a_un_redemarrage_du_service(tmp_path):
    store = bus_store(tmp_path)
    suivant = envoi(store, capture(moteur(0) + moteur(1000), session=1, start=1000), 1, 1)
    envoi(store, capture(moteur(0) + moteur(1000), session=2, start=5000), suivant, 2)
    (ouvert,) = store.session_ids()
    relance = bus_store(tmp_path)  # same folder, nothing left in memory: replayed from both captures
    assert relance.session_ids() == {ouvert}
    relance.settle(NOW + SETTLE_SECONDS)
    assert [b.stem for b in bins(relance)] == [ouvert]
    assert frames_publiees(relance) == [[0, 1000, 4000, 5000]]
    avant = bins(relance)[0].stat().st_mtime_ns
    encore = bus_store(tmp_path)  # published since: replayed without being written again
    assert encore.session_ids() == set() and bins(encore)[0].stat().st_mtime_ns == avant


def test_reprise_ne_republie_pas_un_trajet_fini(tmp_path):
    store = bus_store(tmp_path)
    envoi(store, capture(moteur(0) + autre(130000)), 1, 1, uptime_ms=200_000)
    (publie,) = bins(store)  # engine off for more than CUT_AFTER_S inside the capture: published on reception
    avant = publie.stat().st_mtime_ns
    relance = bus_store(tmp_path)
    relance.settle(NOW + SETTLE_SECONDS)
    assert bins(relance) == [publie] and publie.stat().st_mtime_ns == avant


def test_redemarrage_du_service_pendant_la_pause_recolle_aussi(tmp_path):
    raw, _ = sectors(capture(ROULAGE), 1)
    store = bus_store(tmp_path)
    store.receive_archive(CARD, 1, raw[:SECTOR_SIZE], now=NOW)
    store.settle(NOW + SETTLE_SECONDS)
    (premier,) = bins(store)
    relance = bus_store(tmp_path)  # restarted before the rest arrived
    assert relance.session_ids() == set()
    relance.receive_archive(CARD, 2, raw[SECTOR_SIZE:], now=NOW + 2 * SETTLE_SECONDS)
    assert relance.session_ids() == {premier.stem}
    relance.settle(NOW + 4 * SETTLE_SECONDS)
    assert [b.stem for b in bins(relance)] == [premier.stem]
    assert len(TripParser.parse(premier.read_bytes()).frames) == 3 * 600


def test_morceau_sans_trame_entiere_attend_le_suivant_pour_recoller(tmp_path):
    store = bus_store(tmp_path)
    suite = moteur(30000)
    a, b, c = morceaux(1, 1, capture(autre(0) + moteur(1000)), suite[:2], suite[2:])
    store.receive_archive(CARD, 1, a, now=NOW)
    store.settle(NOW + SETTLE_SECONDS)
    store.receive_archive(CARD, 2, b, now=NOW + SETTLE_SECONDS + 1)
    assert store.session_ids() == set()  # nothing whole yet: no decision
    store.receive_archive(CARD, 3, c, now=NOW + SETTLE_SECONDS + 2)
    store.settle(NOW + 3 * SETTLE_SECONDS)
    assert frames_publiees(store) == [[0, 30000]]  # what preceded the engine stays out, even when replayed


def test_suite_en_retard_apres_l_arret_du_moteur_ouvre_un_autre_trajet(tmp_path):
    store = bus_store(tmp_path)
    a, b = morceaux(1, 1, capture(moteur(0)), moteur(130000))
    store.receive_archive(CARD, 1, a, now=NOW)
    store.settle(NOW + SETTLE_SECONDS)
    avant = bins(store)[0].stat().st_mtime_ns
    store.receive_archive(CARD, 2, b, now=NOW + SETTLE_SECONDS + 1)
    store.settle(NOW + 3 * SETTLE_SECONDS)
    assert frames_publiees(store) == [[0], [0]]
    assert bins(store)[0].stat().st_mtime_ns == avant  # the first one is not published again


def test_recollage_d_un_trajet_a_cheval_sur_deux_captures(tmp_path):
    store = bus_store(tmp_path)
    suivant = envoi(store, capture(moteur(0), session=1, start=1000), 1, 1)
    a, b = morceaux(suivant, 2, capture(moteur(0), session=2, start=5000), moteur(20000))
    store.receive_archive(CARD, suivant, a, 7, 61000, NOW)
    store.settle(NOW + SETTLE_SECONDS)
    store.receive_archive(CARD, suivant + 1, b, 7, 61000, NOW + SETTLE_SECONDS + 1)
    store.settle(NOW + 3 * SETTLE_SECONDS)
    assert frames_publiees(store) == [[0, 4000, 24000]]


def test_reprise_sans_capture_lisible(tmp_path):
    store = bus_store(tmp_path)
    abimee = capture(moteur(0) + varint(0) + (15 << 11 | 0x100).to_bytes(2, "little"))
    store.receive_archive(CARD, 1, sectors(abimee, 1)[0], now=NOW)  # set aside: no state written
    assert bus_store(tmp_path).session_ids() == set()


@pytest.mark.parametrize("contenu", ["{not json", "[1]"])
def test_etat_abime_ignore_au_demarrage(tmp_path, contenu):
    store = bus_store(tmp_path)
    envoi(store, capture(ROULAGE[:600]), 1, 1)
    dossier = store.root / "bus" / CARD
    (dossier / "0000000001.json").write_text(contenu, encoding="utf-8")
    assert bus_store(tmp_path).session_ids() == set()


def test_morceau_d_une_capture_precedente_ignore(tmp_path):
    store = bus_store(tmp_path)
    suivant = envoi(store, capture(moteur(0), session=1, start=1000), 1, 1)
    envoi(store, capture(moteur(0), session=2, start=5000), suivant, 2)
    bus = store.cutting.cutter(CARD)
    bus.received(
        WrittenPiece("0000000001", 4000, moteur(10)), Arrival(7, 61000, NOW)
    )  # the archive never writes behind: ignored
    store.settle(NOW + SETTLE_SECONDS)
    assert frames_publiees(store) == [[0, 4000]]


# ------------------------------------------------- cutting after the acknowledgement ----


def test_http_accuse_sans_attendre_le_decoupage(serveur, monkeypatch):
    """Decoding a long trip takes a minute or more: the board has its acknowledgement before."""
    libre = threading.Event()
    coupe = serveur.store.cutting.execute
    monkeypatch.setattr(serveur.store.cutting, "execute", lambda *args: (libre.wait(10), coupe(*args)))
    raw, _ = sectors(capture(moteur(0) + moteur(100)), 1)
    sha = hashlib.sha256(raw).hexdigest()
    count = len(raw) // SECTOR_SIZE
    status, reponse = put(serveur, f"card={CARD}&first=1&count={count}&sha256={sha}", raw)
    assert status == 200 and reponse["next"] == 1 + count and serveur.store.session_ids() == set()
    libre.set()
    serveur.cutting.join()
    assert len(serveur.store.session_ids()) == 1


def test_cloture_derriere_le_decoupage_jamais_empilee():
    libre = threading.Event()
    faits = []

    class Cutting:
        def execute(self, card, *_):
            libre.wait(10)
            faits.append(("cut", card))

        def settle(self, now):
            faits.append(("settle", now))

    cutting = CuttingThread(Cutting(), faits.append)
    cutting.cut(CARD, (), Arrival(0, 0, NOW))
    cutting.settle(NOW + 1)
    cutting.settle(NOW + 2)  # the first one still waits behind the cutting: it covers this one
    libre.set()
    cutting.join()
    cutting.settle(NOW + 3)
    cutting.stop()
    assert faits == [("cut", CARD), ("settle", NOW + 1), ("settle", NOW + 3)]


def test_reprise_decoupe_la_capture_acquittee_jamais_decoupee(tmp_path):
    """Service restarted with the cutting still queued: the board never sends an acknowledged sector again."""
    raw, _ = sectors(capture(ROULAGE), 1)
    bus_store(tmp_path).archive.receive(CARD, 1, raw)
    store = bus_store(tmp_path)
    assert len(store.session_ids()) == 1 and metas(store) == ["reception"]
    store.settle(time.time() + SETTLE_SECONDS)
    assert len(bins(store)) == 1


def test_reprise_decoupe_seulement_les_captures_apres_la_derniere(tmp_path):
    store = bus_store(tmp_path)
    raw, suivant = sectors(capture(moteur(0) + moteur(100)), 1)
    store.receive_archive(CARD, 1, raw, boot=7, uptime_ms=61000, now=NOW)
    raw, _ = sectors(capture(moteur(0) + moteur(100), session=2, boot=8), suivant, session=2)
    store.archive.receive(CARD, suivant, raw)
    assert metas(bus_store(tmp_path)) == ["same_boot", "reception"]
    assert metas(bus_store(tmp_path)) == ["same_boot", "reception"]  # cut once: the next restart leaves it


def test_captures_de_deux_demarrages_recues_ensemble_jamais_melangees(tmp_path):
    """A capture of an earlier boot, without the board's time, and the next boot's capture arrive in one chunk: the
    first is dated on the reception, the second on the board's uptime. Each keeps its own frames, in its own trip."""
    store = bus_store(tmp_path)
    a, suivant = sectors(capture(ROULAGE, session=1, boot=7), 1, session=1)
    b, _ = sectors(capture(ROULAGE, session=2, boot=9, start=1000), suivant, session=2)
    store.receive_archive(CARD, 1, a + b, boot=9, uptime_ms=1000 + 60_000 + 30_000, now=NOW)
    store.settle(NOW + SETTLE_SECONDS)
    trajets = [TripParser.parse(chemin.read_bytes()) for chemin in bins(store)]
    assert [len(t.frames) for t in trajets] == [3 * 600] * 2  # each capture whole, nothing of the other
    assert sorted(t.boot_id for t in trajets) == [7, 9]
