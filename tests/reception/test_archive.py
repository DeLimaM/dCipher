"""Whole-bus archive received from the microSD: sectors checked, captures recomposed, resends and gaps."""

import hashlib
import http.client
import json

import pytest
from tripdata import (
    BOARD_TOKEN,
    CARD,
    CARD_ID,
    NOW,
    call,
    capture,
    frame,
    ingest_server,
    sector,
    sectors,
    trip_store,
)

from dcipher.application.reception import ArchiveFormatError
from dcipher.domain.dating import Arrival
from dcipher.infrastructure.archive import FLAG_FIRST, HEADER_SIZE, SECTOR_SIZE, STATE, ArchiveStore, parse_sector
from dcipher.infrastructure.tripformat import TripReader

ARRIVAL = Arrival(7, 61_000, NOW)


def chunks_of(body, first, session=1):
    return sectors(body, first, session)[0]


BUS = b"".join(frame(1, 0x100 + (i % 40), bytes([i % 256] * 8)) for i in range(900))  # ~11 KB, three sectors


def test_the_format_is_that_of_the_firmware():
    """Bytes written by test_tcarchive.c (test_reference_sector): signature, card, number, capture, CRC."""
    raw = bytes.fromhex("44434152040302010500000009000000070001004b476d56") + b"\xff" * 8 + b"dCipher"
    s = parse_sector(0x01020304, raw + bytes(SECTOR_SIZE - len(raw)))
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
def test_a_wrong_sector_is_refused(raw, message):
    with pytest.raises(ArchiveFormatError, match=message):
        parse_sector(CARD_ID, raw)


def test_a_capture_is_recomposed_from_two_chunks(tmp_path):
    store = ArchiveStore(tmp_path)
    body = capture(BUS)
    raw = chunks_of(body, 1)
    assert len(raw) == 3 * SECTOR_SIZE
    r1 = store.receive(CARD, 1, raw[: 2 * SECTOR_SIZE], ARRIVAL)
    r2 = store.receive(CARD, 3, raw[2 * SECTOR_SIZE :], ARRIVAL)
    assert (r1.next_seq, r1.stored, r2.next_seq, r2.stored) == (3, 2, 4, 1)
    path = tmp_path / CARD / "0000000001.bin"
    assert path.read_bytes() == body
    reader = TripReader(path)
    assert len(list(reader)) == 900 and not reader.truncated and reader.header.firmware == "auto-20-wican"


def test_a_chunk_sent_again_after_a_lost_acknowledgement_changes_nothing(tmp_path):
    store = ArchiveStore(tmp_path)
    raw = chunks_of(capture(BUS), 1)
    store.receive(CARD, 1, raw[: 2 * SECTOR_SIZE], ARRIVAL)
    again = store.receive(CARD, 1, raw[: 2 * SECTOR_SIZE], ARRIVAL)
    assert (again.next_seq, again.stored, again.duplicate) == (3, 0, 2)
    overlap = store.receive(CARD, 2, raw[SECTOR_SIZE:], ARRIVAL)  # one already received, one new
    assert (overlap.stored, overlap.duplicate, overlap.next_seq) == (1, 1, 4)
    assert (tmp_path / CARD / "0000000001.bin").read_bytes() == capture(BUS)


def test_a_gap_closes_the_capture_and_leaves_out_what_follows(tmp_path):
    store = ArchiveStore(tmp_path)
    a = chunks_of(capture(BUS, session=1), 1, session=1)
    b = chunks_of(capture(BUS[:500], session=2), 10, session=2)
    store.receive(CARD, 1, a[:SECTOR_SIZE], ARRIVAL)
    r = store.receive(CARD, 3, a[2 * SECTOR_SIZE :], ARRIVAL)  # no. 2 is missing (unreadable on the card)
    assert (r.gaps, r.stored, r.next_seq) == (1, 0, 4)
    r = store.receive(CARD, 10, b, ARRIVAL)  # another gap, then a new capture
    assert (r.gaps, r.stored) == (1, 1)
    state = json.loads((tmp_path / CARD / STATE).read_text())
    assert (state["gaps"], state["orphans"], state["open"]) == (2, 1, "0000000010.bin")
    first = TripReader(tmp_path / CARD / "0000000001.bin")
    assert 0 < len(list(first)) < 900 and first.truncated  # cut in the middle of a record
    assert TripReader(tmp_path / CARD / "0000000010.bin").header.session == 2


def test_a_capture_without_its_start_is_left_out(tmp_path):
    store = ArchiveStore(tmp_path)
    store.receive(CARD, 1, sector(1, capture(b""), session=1, flags=FLAG_FIRST), ARRIVAL)
    r = store.receive(CARD, 2, sector(2, b"rest", session=5), ARRIVAL)
    assert r.stored == 0 and json.loads((tmp_path / CARD / STATE).read_text())["orphans"] == 1


def test_a_cut_between_the_data_and_the_state_is_repaired(tmp_path):
    store = ArchiveStore(tmp_path)
    raw = chunks_of(capture(BUS), 1)
    store.receive(CARD, 1, raw[:SECTOR_SIZE], ARRIVAL)
    path = tmp_path / CARD / "0000000001.bin"
    with path.open("ab") as fh:
        fh.write(b"rest of a cut upload")  # data written, state not yet: the board will resend
    store.receive(CARD, 2, raw[SECTOR_SIZE:], ARRIVAL)
    assert path.read_bytes() == capture(BUS)


def test_a_capture_removed_by_hand(tmp_path):
    store = ArchiveStore(tmp_path)
    raw = chunks_of(capture(BUS), 1)
    store.receive(CARD, 1, raw[:SECTOR_SIZE], ARRIVAL)
    (tmp_path / CARD / "0000000001.bin").unlink()
    r = store.receive(CARD, 2, raw[SECTOR_SIZE:], ARRIVAL)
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
def test_a_wrong_chunk_is_refused(tmp_path, card, first, body, message):
    with pytest.raises(ArchiveFormatError, match=message):
        ArchiveStore(tmp_path).receive(card, first, body, ARRIVAL)
    assert not (tmp_path / CARD).exists()


# ----------------------------------------------------------------------------------------------------- HTTP ----


@pytest.fixture
def service(tmp_path):
    store = trip_store(tmp_path)
    with ingest_server(store) as server:
        yield server, store


def put(server, query, body, token=BOARD_TOKEN):
    return call(server, "PUT", f"/api/archive?{query}", body, token=token)


def query(body, first=1, card=CARD, count=None):
    count = len(body) // SECTOR_SIZE if count is None else count
    return f"card={card}&first={first}&count={count}&sha256={hashlib.sha256(body).hexdigest()}&boot=7"


def test_http_chunk_accepted(service):
    server, store = service
    raw = chunks_of(capture(BUS), 1)
    status, answer = put(server, query(raw), raw)
    assert status == 200
    assert answer == {
        "sha256": hashlib.sha256(raw).hexdigest(),
        "next": 4,
        "stored": 3,
        "duplicate": 0,
        "gaps": 0,
    }
    assert (store.archive.root / CARD / "0000000001.bin").read_bytes() == capture(BUS)
    assert put(server, query(raw), raw)[1]["duplicate"] == 3


def test_http_refusals(service):
    server, store = service
    raw = chunks_of(capture(BUS), 1)
    assert put(server, query(raw), raw, token="wrong")[0] == 401
    assert put(server, f"card={CARD}&first=1&count=3&sha256={'0' * 64}", raw)[0] == 422  # wrong hash
    assert put(server, query(raw, count=2), raw)[0] == 400
    assert put(server, query(raw, card="0A0B0C0D"), raw)[0] == 400
    assert put(server, query(raw, first=0), raw)[0] == 400
    assert put(server, "card=0a0b0c0d&first=x&count=1&sha256=" + "0" * 64, raw[:SECTOR_SIZE])[0] == 400
    foreign = sector(1, b"x", card=0x11111111)
    status, answer = put(server, query(foreign), foreign)
    assert status == 422 and "another archive" in answer["error"]
    assert not (store.archive.root / CARD).exists()


def test_http_missing_length_and_interrupted_upload(service):
    server, _ = service
    raw = chunks_of(capture(BUS), 1)
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    conn.putrequest("PUT", f"/api/archive?{query(raw)}")
    conn.putheader("Authorization", f"Bearer {BOARD_TOKEN}")
    conn.endheaders()
    assert conn.getresponse().status == 411
    conn.close()
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    conn.putrequest("PUT", f"/api/archive?{query(raw)}")
    conn.putheader("Authorization", f"Bearer {BOARD_TOKEN}")
    conn.putheader("Content-Length", str(len(raw)))
    conn.endheaders()
    conn.send(raw[:5000])
    conn.close()  # Wi-Fi lost in the middle of an upload: nothing kept, the board will resend the whole chunk
    status, answer = put(server, query(raw), raw)
    assert status == 200 and answer["stored"] == 3 and answer["duplicate"] == 0
