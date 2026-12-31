"""The file format of a recording, read back in blocks."""

import io

import pytest
from tripdata import SHORT_DRIVE, capture, engine, event, frame, other, recording

from dcipher.domain.recording import RecordingHeader, TripEvent, TripFrame
from dcipher.infrastructure import tripformat
from dcipher.infrastructure.tripformat import HEADER, MAGIC, TripFormatError, TripReader, TripWriter


@pytest.fixture
def read(tmp_path):
    """Reads bytes as a recording: (reader, its records)."""

    def _read(body):
        path = tmp_path / "trip.bin"
        path.write_bytes(body)
        reader = TripReader(path)
        return reader, list(reader)

    return _read


def test_a_recording_gives_its_header_its_frames_and_its_events(read):
    reader, records = read(recording(SHORT_DRIVE))
    assert reader.header == RecordingHeader("poll", 7, 3, 1000, "t1")
    frames = [record for record in records if isinstance(record, TripFrame)]
    assert [f.can_id for f in frames] == [0x186, 0x354, 0x186, 0x7E8, 0x5DE]
    assert [f.ms for f in frames] == [0, 0, 100, 200, 300]
    assert [record for record in records if isinstance(record, TripEvent)] == [TripEvent(250, "rx_overrun", "02000000")]
    assert not reader.truncated


@pytest.mark.parametrize("block", [1, 3, 7, 41])
def test_the_size_of_the_blocks_changes_nothing(read, monkeypatch, block):
    body = capture(engine(0) + other(10) + engine(90) + event(300, 5, bytes(8)))
    _, whole = read(body)
    monkeypatch.setattr(tripformat, "READ_BLOCK", block)
    reader, records = read(body)
    assert records == whole and len(records) == 4 and not reader.truncated


@pytest.mark.parametrize("missing", range(1, 11))
def test_a_power_cut_keeps_what_comes_before(read, missing):
    body = recording(frame(10, 0x354, b"\x01\x02") + frame(10, 0x354, bytes(8)))
    reader, records = read(body[:-missing])
    assert reader.truncated and records == [TripFrame(10, 0x354, b"\x01\x02")]


@pytest.mark.parametrize("damage", [(9 << 11 | 1).to_bytes(2, "little").rjust(3, b"\0"), b"\xff" * 9])
def test_reading_stops_at_bytes_that_are_not_a_record(read, damage):
    reader, records = read(recording(engine(5) + damage + engine(5)))
    assert reader.truncated and len(records) == 1


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (b"short", "shorter"),
        (HEADER.pack(b"XXXX", 1, 0, 0, 1, 1, 1, b""), "signature"),
        (HEADER.pack(MAGIC, 9, 0, 0, 1, 1, 1, b""), "version"),
    ],
)
def test_what_is_not_a_recording_is_refused(read, body, message):
    with pytest.raises(TripFormatError, match=message):
        read(body)


def test_an_unknown_event_or_mode_does_not_stop_the_reading(read):
    reader, records = read(recording(event(0, 99), mode=8))
    assert reader.header.mode == "unknown" and records[0].kind == "event_99"


def test_a_recording_written_again_is_the_same(read):
    body = recording(SHORT_DRIVE + event(5, 42, b"\x09") + engine(100_000))
    reader, records = read(body)
    out = io.BytesIO()
    writer = TripWriter(out, reader.header)
    for record in records:
        writer.add(record)
    assert out.getvalue() == body


def test_a_time_going_back_becomes_that_of_the_previous_record(read):
    out = io.BytesIO()
    writer = TripWriter(out, RecordingHeader("poll", 7, 3, 1000, "x"))
    writer.add(TripFrame(100, 0x186, b"\x01"))
    writer.add(TripFrame(90, 0x187, b"\x02"))
    writer.add(TripEvent(150, "bus_off", "00"))
    assert [record.ms for record in read(out.getvalue())[1]] == [100, 100, 150]
