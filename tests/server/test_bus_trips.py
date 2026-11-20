"""Trips drawn from the whole-bus archive: block reading and writing, cutting, live, recovery, dating."""

import hashlib
import http.client
import io
import itertools
import json
import sqlite3
import struct
import threading
import zlib
from datetime import UTC, datetime
from pathlib import Path

import pytest

from dcipher import cli
from dcipher.core import captures as captures_module
from dcipher.core import tripfile
from dcipher.core.archive import FLAG_FIRST, PAYLOAD_MAX, SECTOR_SIZE
from dcipher.core.captures import SETTLE_SECONDS
from dcipher.core.definitions import load
from dcipher.core.tripfile import (
    HEADER,
    MAGIC,
    Trip,
    TripEvent,
    TripFormatError,
    TripFrame,
    TripReader,
    TripWriter,
    parse_trip,
)
from dcipher.core.tripstore import TRIPS_FROM_ARCHIVE, TripStore
from dcipher.server import commands as server_commands
from dcipher.server.ingest import make_ingest_server

REELLES = Path(__file__).resolve().parents[2] / "definitions.yaml"
TOKEN = "t" * 40
CARD = "0a0b0c0d"
CARD_ID = 0x0A0B0C0D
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


def moteur(delai, regime=1600):
    return frame(delai, 0x186, (regime * 8).to_bytes(2, "big") + bytes(6))


def autre(delai, can_id=0x123):
    """Frame missing from definitions.yaml: a filter would have dropped it."""
    return frame(delai, can_id, bytes(range(8)))


def capture(records, session=1, boot=7, start=1000):
    return HEADER.pack(MAGIC, 1, 0, 0, boot, session, start, b"auto-20-wican") + records


def sector(seq, payload, session=1, flags=0):
    head = struct.pack("<IIIIHBB", 0x52414344, CARD_ID, seq, session, len(payload), flags, 0)
    raw = head + struct.pack("<I", zlib.crc32(payload, zlib.crc32(head))) + b"\xff" * 8 + payload
    return raw + bytes(SECTOR_SIZE - len(raw))


def sectors(body, first, session=1):
    """A capture split into sectors, the first one flagged: (sectors, number of the next one)."""
    parts = [body[i : i + PAYLOAD_MAX] for i in range(0, len(body), PAYLOAD_MAX)]
    raw = b"".join(sector(first + k, p, session, FLAG_FIRST if k == 0 else 0) for k, p in enumerate(parts))
    return raw, first + len(parts)


# One minute of whole bus: engine speed every 100 ms, other frames in between.
ROULAGE = b"".join(moteur(50) + autre(25) + autre(25, 0x7FF) for _ in range(600))


def bus_store(tmp_path):
    return TripStore(tmp_path / "data", load(REELLES), trips_from=TRIPS_FROM_ARCHIVE)


def bins(store):
    return sorted(store.sessions.glob("*.bin"))


def rows(store, session_id):
    with sqlite3.connect(store.sessions / f"{session_id}.sqlite") as db:
        return db.execute("SELECT signal, value FROM sample ORDER BY rowid").fetchall()


# ------------------------------------------------------------ format, in blocks ----


@pytest.fixture
def petits_blocs(monkeypatch):
    """7-byte blocks: each record straddles several reads."""
    monkeypatch.setattr(tripfile, "READ_BLOCK", 7)
    monkeypatch.setattr(captures_module, "READ_BLOCK", 7)


def test_lecture_par_blocs_identique_a_la_lecture_entiere(tmp_path, petits_blocs):
    corps = capture(moteur(0) + autre(10) + moteur(90))
    chemin = tmp_path / "c.bin"
    chemin.write_bytes(corps)
    lecteur = TripReader(chemin)
    attendu = parse_trip(corps)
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
    with pytest.raises(TripFormatError, match="plus court"):
        TripReader(chemin)


def test_ecriture_au_fil_de_l_eau_et_temps_qui_recule():
    out = io.BytesIO()
    writer = TripWriter(out, Trip("poll", 7, 3, 1000, "x"))
    writer.add(TripFrame(100, 0x186, b"\x01"))
    writer.add(TripFrame(90, 0x187, b"\x02"))  # goes backwards: brought back to 100
    writer.add(TripEvent(150, "bus_off", "00"))
    relu = parse_trip(out.getvalue())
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
    trajet = parse_trip(publie.read_bytes())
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
    assert len(parse_trip(premier.read_bytes()).frames) == 3 * 600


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
    store.set_clock_offset(debut_b + erreur_compteur - minutes * 60, minutes)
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
    frames = parse_trip(trajet.read_bytes()).frames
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
    assert resultat.stored == 1 and "écartée du découpage" in capsys.readouterr().out
    store.receive_archive(CARD, 1, raw, now=NOW)  # resend: nothing more
    bonne, _ = sectors(capture(moteur(0) + moteur(100), session=2), suivant, session=2)
    store.receive_archive(CARD, suivant, bonne, now=NOW + 1)
    assert len(store.session_ids()) == 1  # the next capture is cut normally


def test_capture_sans_son_debut_ecartee(tmp_path, capsys):
    bus = bus_store(tmp_path)._bus_store(CARD)
    bus.received("0000000009", 4064, autre(0), 0, 0, NOW)
    assert "sans son début" in capsys.readouterr().out
    bus.received("0000000009", 4064, autre(0), 0, 0, NOW)  # already set aside: silent
    assert capsys.readouterr().out == ""


def test_captures_filtrees_gardees_sans_trajet_quand_l_archive_decide(tmp_path):
    store = bus_store(tmp_path)
    filtree = capture(moteur(0) + moteur(1000), session=3)
    gardee = store.store(filtree, 7, 61000, now=NOW)
    assert gardee.session_id == "capture-7-3" and bins(store) == []
    assert (store.root / "captures" / "7-3.bin").read_bytes() == filtree
    direct = store.captures.append(7, 4, 0, capture(moteur(0), session=4), 1500, NOW)
    assert direct.accepted and direct.session_id is None


def test_archive_seulement_gardee_quand_les_captures_decident(tmp_path):
    store = TripStore(tmp_path / "data", load(REELLES))
    store.receive_archive(CARD, 1, sectors(capture(ROULAGE), 1)[0], now=NOW)
    store.settle(NOW + SETTLE_SECONDS)
    assert bins(store) == [] and not (store.root / "bus").exists()
    assert (store.root / "archive" / CARD / "0000000001.bin").exists()


def test_source_de_trajets_inconnue(tmp_path):
    with pytest.raises(ValueError, match="inconnue"):
        TripStore(tmp_path / "data", load(REELLES), trips_from="laptop")


def test_reprise_ignore_ce_qui_n_est_pas_un_dossier_de_carte(tmp_path):
    (tmp_path / "data" / "bus").mkdir(parents=True)
    (tmp_path / "data" / "bus" / "note.txt").write_text("x")
    assert bus_store(tmp_path).session_ids() == set()


# ------------------------------------------------------------ HTTP and command ----


@pytest.fixture
def serveur(tmp_path):
    store = bus_store(tmp_path)
    server = make_ingest_server(store, TOKEN, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def put(server, query, body):
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
    conn.request("PUT", f"/api/archive?{query}", body=body, headers={"Authorization": f"Bearer {TOKEN}"})
    response = conn.getresponse()
    status, payload = response.status, json.loads(response.read() or b"{}")
    conn.close()
    return status, payload


def test_http_heure_de_la_carte_facultative(serveur):
    raw, _ = sectors(capture(moteur(0) + moteur(100)), 1)
    sha = hashlib.sha256(raw).hexdigest()
    count = len(raw) // SECTOR_SIZE
    status, _ = put(serveur, f"card={CARD}&first=1&count={count}&sha256={sha}&boot=7&uptime_ms=-1", raw)
    assert status == 400
    status, reponse = put(serveur, f"card={CARD}&first=1&count={count}&sha256={sha}&boot=7&uptime_ms=61000", raw)
    assert status == 200 and reponse["stored"] == count
    assert len(serveur.store.session_ids()) == 1


def test_commande_ingest_source_des_trajets(monkeypatch, tmp_path):
    jeton = tmp_path / "jeton"
    jeton.write_text(TOKEN)
    vus = []

    class FauxServeur:
        server_address = ("127.0.0.1", 8766)

        def serve_forever(self):
            raise KeyboardInterrupt

        def server_close(self):
            pass

    def faux(store, *args):
        vus.append(store.trips_from)
        return FauxServeur()

    monkeypatch.setattr(server_commands, "make_ingest_server", faux)
    racine = str(tmp_path / "d")
    assert cli.main(["ingest", "--root", racine, "--token-file", str(jeton), "--trips-from", "archive"]) == 0
    assert vus == ["archive"]


def test_reprise_quand_la_derniere_capture_a_disparu(tmp_path):
    raw, _ = sectors(capture(autre(0) * 20), 1)
    bus_store(tmp_path).receive_archive(CARD, 1, raw, now=NOW)
    (tmp_path / "data" / "archive" / CARD / "0000000001.bin").unlink()  # removed by hand
    assert bus_store(tmp_path).session_ids() == set()


# ------------------------------------------------- re-dating on the time anchor ----


def repere(delai, unix_s):
    """Time anchor written by the board when it receives the time from the NAS."""
    return (
        varint(delai)
        + (tripfile.EVENT_FLAG | 5).to_bytes(2, "little")
        + bytes([8])
        + round(unix_s * 1000).to_bytes(8, "little")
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
    frames = parse_trip(publie.read_bytes()).frames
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
    store.set_clock_offset(debut_b + 5.0 + 20 - minutes * 60, minutes)  # counter: 20 s of error
    raw, _ = sectors(capture(horloge(0, minutes) + ROULAGE, session=1, boot=8), suivant, session=1)
    store.receive_archive(CARD, suivant, raw, boot=9, uptime_ms=5_000, now=NOW)
    assert metas(store) == ["same_boot", "chained"]
    store.settle(NOW + SETTLE_SECONDS)
    (publie,) = bins(store)
    frames = parse_trip(publie.read_bytes()).frames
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
    frames = parse_trip(publie.read_bytes()).frames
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

    monkeypatch.setattr("dcipher.server.ingest.time", Horloge)
    raw, _ = sectors(capture(moteur(0) + moteur(100), start=1000), 1)
    sha = hashlib.sha256(raw).hexdigest()
    count = len(raw) // SECTOR_SIZE
    status, _ = put(serveur, f"card={CARD}&first=1&count={count}&sha256={sha}&boot=7&uptime_ms=61000", raw)
    assert status == 200
    (ouvert,) = serveur.store.session_ids()
    assert ouvert == datetime.fromtimestamp(NOW + 7.0 - 60, UTC).strftime("%Y%m%dT%H%M%SZ")
