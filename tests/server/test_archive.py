"""Whole-bus archive received from the microSD: sectors checked, captures recomposed, resends and gaps."""

import hashlib
import http.client
import json
import struct
import zlib
from pathlib import Path

import pytest
from tripdata import BOARD_TOKEN, ingest_server

from dcipher.application.ports.archive_format_error import ArchiveFormatError
from dcipher.core.tripstore import TripStore
from dcipher.infrastructure.archive.archive_store import STATE, ArchiveStore
from dcipher.infrastructure.archive.sector_parser import FLAG_FIRST, HEADER_SIZE, PAYLOAD_MAX, SECTOR_SIZE, SectorParser
from dcipher.infrastructure.definitions.definitions_file import DefinitionsFile
from dcipher.infrastructure.tripformat.trip_parser import HEADER, MAGIC, TripParser

REELLES = Path(__file__).resolve().parents[2] / "definitions.yaml"
TOKEN = BOARD_TOKEN
CARD = "0a0b0c0d"
CARD_ID = 0x0A0B0C0D


def frame(delay, can_id, data):
    assert delay < 0x80  # delay on one varint byte: enough for these tests
    return bytes([delay]) + (len(data) << 11 | can_id).to_bytes(2, "little") + data


def sector(seq, payload, session=1, flags=0, card=CARD_ID):
    head = struct.pack("<IIIIHBB", 0x52414344, card, seq, session, len(payload), flags, 0)
    crc = zlib.crc32(payload, zlib.crc32(head))
    raw = head + struct.pack("<I", crc) + b"\xff" * 8 + payload
    return raw + bytes(SECTOR_SIZE - len(raw))


def capture(records, session=1, boot=7):
    return HEADER.pack(MAGIC, 1, 0, 0, boot, session, 1000, b"auto-18-wican") + records


def chunks_of(body, first, session=1):
    """A capture split into sectors, the first one flagged: like the recorder stream."""
    parts = [body[i : i + PAYLOAD_MAX] for i in range(0, len(body), PAYLOAD_MAX)]
    return b"".join(sector(first + k, p, session, FLAG_FIRST if k == 0 else 0) for k, p in enumerate(parts))


BUS = b"".join(frame(1, 0x100 + (i % 40), bytes([i % 256] * 8)) for i in range(900))  # ~11 KB, three sectors


def test_meme_format_que_le_firmware():
    """Bytes written by test_tcarchive.c (test_reference_sector): signature, card, number, capture, CRC."""
    raw = bytes.fromhex("44434152040302010500000009000000070001004b476d56") + b"\xff" * 8 + b"dCipher"
    s = SectorParser(0x01020304).parse(raw + bytes(SECTOR_SIZE - len(raw)))
    assert (s.seq, s.session, s.flags, s.payload) == (5, 9, FLAG_FIRST, b"dCipher")
    assert sector(5, b"dCipher", 9, FLAG_FIRST, 0x01020304) == raw + bytes(SECTOR_SIZE - len(raw))


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (b"\0" * SECTOR_SIZE, "signature"),
        (sector(1, b"x", card=0x11111111), "another archive"),
        (sector(1, b"x")[:16] + b"\xff\xff" + sector(1, b"x")[18:], "impossible length"),
        (sector(1, b"x")[:HEADER_SIZE] + b"y" + sector(1, b"x")[HEADER_SIZE + 1 :], "CRC"),
    ],
)
def test_secteurs_refuses(raw, message):
    with pytest.raises(ArchiveFormatError, match=message):
        SectorParser(CARD_ID).parse(raw)


def test_capture_recomposee_en_deux_morceaux(tmp_path):
    store = ArchiveStore(tmp_path)
    body = capture(BUS)
    secteurs = chunks_of(body, 1)
    assert len(secteurs) == 3 * SECTOR_SIZE
    r1 = store.receive(CARD, 1, secteurs[: 2 * SECTOR_SIZE])
    r2 = store.receive(CARD, 3, secteurs[2 * SECTOR_SIZE :])
    assert (r1.next_seq, r1.stored, r2.next_seq, r2.stored) == (3, 2, 4, 1)
    fichier = tmp_path / CARD / "0000000001.bin"
    assert fichier.read_bytes() == body
    trip = TripParser.parse(fichier.read_bytes())
    assert len(trip.frames) == 900 and not trip.truncated and trip.firmware == "auto-18-wican"


def test_renvoi_apres_accuse_perdu(tmp_path):
    store = ArchiveStore(tmp_path)
    secteurs = chunks_of(capture(BUS), 1)
    store.receive(CARD, 1, secteurs[: 2 * SECTOR_SIZE])
    again = store.receive(CARD, 1, secteurs[: 2 * SECTOR_SIZE])
    assert (again.next_seq, again.stored, again.duplicate) == (3, 0, 2)
    chevauche = store.receive(CARD, 2, secteurs[SECTOR_SIZE:])  # one already received, one new
    assert (chevauche.stored, chevauche.duplicate, chevauche.next_seq) == (1, 1, 4)
    assert (tmp_path / CARD / "0000000001.bin").read_bytes() == capture(BUS)


def test_trou_ferme_la_capture_et_la_suite_orpheline_est_ecartee(tmp_path):
    store = ArchiveStore(tmp_path)
    a = chunks_of(capture(BUS, session=1), 1, session=1)
    b = chunks_of(capture(BUS[:500], session=2), 10, session=2)
    store.receive(CARD, 1, a[:SECTOR_SIZE])
    r = store.receive(CARD, 3, a[2 * SECTOR_SIZE :])  # no. 2 is missing (unreadable on the card)
    assert (r.gaps, r.stored, r.next_seq) == (1, 0, 4)
    r = store.receive(CARD, 10, b)  # another gap, then a new capture
    assert (r.gaps, r.stored) == (1, 1)
    state = json.loads((tmp_path / CARD / STATE).read_text())
    assert (state["gaps"], state["orphans"], state["open"]) == (2, 1, "0000000010.bin")
    premiere = TripParser.parse((tmp_path / CARD / "0000000001.bin").read_bytes())
    assert premiere.truncated and 0 < len(premiere.frames) < 900  # cut in the middle of a record
    assert TripParser.parse((tmp_path / CARD / "0000000010.bin").read_bytes()).session == 2


def test_capture_d_une_autre_session_sans_debut_ecartee(tmp_path):
    store = ArchiveStore(tmp_path)
    store.receive(CARD, 1, sector(1, capture(b""), session=1, flags=FLAG_FIRST))
    r = store.receive(CARD, 2, sector(2, b"suite", session=5))
    assert r.stored == 0 and json.loads((tmp_path / CARD / STATE).read_text())["orphans"] == 1


def test_coupure_entre_donnees_et_etat_reparee(tmp_path):
    store = ArchiveStore(tmp_path)
    secteurs = chunks_of(capture(BUS), 1)
    store.receive(CARD, 1, secteurs[:SECTOR_SIZE])
    fichier = tmp_path / CARD / "0000000001.bin"
    with fichier.open("ab") as fh:
        fh.write(b"reste d'un envoi coupe")  # data written, state not yet: the board will resend
    store.receive(CARD, 2, secteurs[SECTOR_SIZE:])
    assert fichier.read_bytes() == capture(BUS)


def test_fichier_retire_a_la_main(tmp_path):
    store = ArchiveStore(tmp_path)
    secteurs = chunks_of(capture(BUS), 1)
    store.receive(CARD, 1, secteurs[:SECTOR_SIZE])
    (tmp_path / CARD / "0000000001.bin").unlink()
    r = store.receive(CARD, 2, secteurs[SECTOR_SIZE:])
    assert r.stored == 0 and r.next_seq == 4


@pytest.mark.parametrize(
    ("card", "first", "body", "message"),
    [
        ("XYZ", 1, sector(1, b"x"), "card identifier"),
        (CARD, 1, b"", "whole number"),
        (CARD, 1, sector(1, b"x")[:100], "whole number"),
        (CARD, 2, sector(1, b"x"), "number 1 instead of 2"),
    ],
)
def test_morceaux_refuses(tmp_path, card, first, body, message):
    with pytest.raises(ArchiveFormatError, match=message):
        ArchiveStore(tmp_path).receive(card, first, body)
    assert not (tmp_path / CARD).exists()


# ----------------------------------------------------------------------------------------------------- HTTP ----


@pytest.fixture
def serveur(tmp_path):
    store = TripStore(tmp_path / "data", DefinitionsFile(REELLES).read())
    with ingest_server(store) as server:
        yield server, store


def put(server, query, body, token=TOKEN):
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    conn.request("PUT", f"/api/archive?{query}", body=body, headers={"Authorization": f"Bearer {token}"})
    reponse = conn.getresponse()
    contenu = json.loads(reponse.read())
    conn.close()
    return reponse.status, contenu


def requete(body, first=1, card=CARD, count=None):
    count = len(body) // SECTOR_SIZE if count is None else count
    return f"card={card}&first={first}&count={count}&sha256={hashlib.sha256(body).hexdigest()}&boot=7"


def test_http_morceau_accepte(serveur):
    server, store = serveur
    secteurs = chunks_of(capture(BUS), 1)
    statut, reponse = put(server, requete(secteurs), secteurs)
    assert statut == 200
    assert reponse == {
        "sha256": hashlib.sha256(secteurs).hexdigest(),
        "next": 4,
        "stored": 3,
        "duplicate": 0,
        "gaps": 0,
    }
    assert (store.archive.root / CARD / "0000000001.bin").read_bytes() == capture(BUS)
    assert put(server, requete(secteurs), secteurs)[1]["duplicate"] == 3


def test_http_refus(serveur):
    server, store = serveur
    secteurs = chunks_of(capture(BUS), 1)
    assert put(server, requete(secteurs), secteurs, token="faux")[0] == 401
    assert put(server, f"card={CARD}&first=1&count=3&sha256={'0' * 64}", secteurs)[0] == 422  # wrong hash
    assert put(server, requete(secteurs, count=2), secteurs)[0] == 400
    assert put(server, requete(secteurs, card="0A0B0C0D"), secteurs)[0] == 400
    assert put(server, requete(secteurs, first=0), secteurs)[0] == 400
    assert put(server, "card=0a0b0c0d&first=x&count=1&sha256=" + "0" * 64, secteurs[:SECTOR_SIZE])[0] == 400
    autre = sector(1, b"x", card=0x11111111)
    statut, reponse = put(server, requete(autre), autre)
    assert statut == 422 and "another archive" in reponse["error"]
    assert not (store.archive.root / CARD).exists()


def test_http_longueur_absente_et_envoi_coupe(serveur):
    server, _ = serveur
    secteurs = chunks_of(capture(BUS), 1)
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    conn.putrequest("PUT", f"/api/archive?{requete(secteurs)}")
    conn.putheader("Authorization", f"Bearer {TOKEN}")
    conn.endheaders()
    assert conn.getresponse().status == 411
    conn.close()
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    conn.putrequest("PUT", f"/api/archive?{requete(secteurs)}")
    conn.putheader("Authorization", f"Bearer {TOKEN}")
    conn.putheader("Content-Length", str(len(secteurs)))
    conn.endheaders()
    conn.send(secteurs[:5000])
    conn.close()  # Wi-Fi lost in the middle of an upload: nothing kept, the board will resend the whole chunk
    statut, reponse = put(server, requete(secteurs), secteurs)
    assert statut == 200 and reponse["stored"] == 3 and reponse["duplicate"] == 0
