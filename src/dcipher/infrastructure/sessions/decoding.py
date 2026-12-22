"""A recording of the board turned into the files of a trip."""

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from ... import __version__
from ...domain.dating import VEHICLE_CLOCK, TripTime
from ...domain.recording import TIME_ANCHOR, ClockReading, TripFrame
from ...domain.signals.decoder import Event
from ...domain.signals.definitions import Definitions
from ..tripformat import TripReader
from .recording import FrameRecorder, RawFrame, RawLog, SessionDb


@dataclass
class DecodedTrip:
    """Filled while a trip is decoded, so that a decoding that fails still gives what it read."""

    clock_reading: ClockReading | None = None
    duration_s: float = 0.0


IFACE = "esp32"


class TripDecoder:
    """Reads a trip back in blocks from its file, and writes its raw log and its database next to it."""

    def __init__(self, defs: Definitions) -> None:
        self._defs = defs

    def decode(self, trip_file: Path, truncated: bool, when: TripTime, found: DecodedTrip) -> None:
        """Decodes `trip_file`; `found` receives what is read along the way, even if decoding fails."""
        session_id = trip_file.stem
        reader = TripReader(trip_file)
        temporary = self._temporary(trip_file)
        db = SessionDb(
            temporary,
            self._defs,
            iface=IFACE,
            mode=reader.header.mode,
            raw_file=f"{session_id}.log",
            tool_version=f"{__version__} board {reader.header.firmware}",
            started_utc=SessionDb.utc_iso(when.start),
        )
        raw = RawLog(trip_file.with_suffix(".log"))
        recorder = FrameRecorder(self._defs, raw, db, IFACE)
        events = self._record(reader, recorder, when.start, found)
        raw.close()
        recorder.add_events([*events, *self._remarks(truncated, when, found.duration_s)])
        db.close(ended_utc=SessionDb.utc_iso(when.start + found.duration_s))
        # The dashboard reads from a read-only mount: no more WAL on a finished trip.
        with sqlite3.connect(temporary) as connection:
            connection.execute("PRAGMA journal_mode=DELETE")
        connection.close()
        temporary.replace(trip_file.with_suffix(".sqlite"))

    @staticmethod
    def _temporary(trip_file: Path) -> Path:
        """Where the database is built, cleared of what an interrupted decoding left."""
        temporary = trip_file.with_name(f".{trip_file.stem}.sqlite.tmp")
        for leftover in ("", "-wal", "-shm"):
            temporary.with_name(temporary.name + leftover).unlink(missing_ok=True)
        return temporary

    @staticmethod
    def _record(reader: TripReader, recorder: FrameRecorder, start: float, found: DecodedTrip) -> list[Event]:
        """Records every frame; returns the events of the trip."""
        events = []
        for record in reader:
            if isinstance(record, TripFrame):
                recorder.handle(RawFrame(start + record.ms / 1000, IFACE, record.can_id, False, False, record.data))
                found.duration_s = record.ms / 1000
                if found.clock_reading is None:
                    found.clock_reading = record.clock_reading
            elif record.kind != TIME_ANCHOR:
                events.append(Event(start + record.ms / 1000, record.kind, record.detail))
        return events

    @staticmethod
    def _remarks(truncated: bool, when: TripTime, duration_s: float) -> list[Event]:
        """What the reader of the trip must know about its end and its date."""
        remarks = []
        if truncated:
            remarks.append(Event(when.start + duration_s, "truncated_trip", "last record cut"))
        if when.approximate:
            remarks.append(Event(when.start, "time_approx", "board restarted since the trip: approximate time"))
        if when.source == VEHICLE_CLOCK:
            remarks.append(Event(when.start, "time_vehicle_clock", "date drawn from the vehicle minute counter"))
        return remarks


SESSION_SUFFIXES = (".bin", ".sqlite", ".log")


class SessionFolder:
    """One set of files per trip: the board's format, the raw log, the database."""

    def __init__(self, path: Path, decoder: TripDecoder) -> None:
        self.path = path
        self._decoder = decoder

    def holds(self, session_id: str) -> bool:
        """Whether this identifier is already used."""
        return any((self.path / f"{session_id}{suffix}").exists() for suffix in SESSION_SUFFIXES)

    def publish(self, session_id: str, built: Path, truncated: bool, when: TripTime) -> ClockReading | None:
        """Keeps the trip rebuilt in the file `built`, then decodes it; a decoding that fails leaves the original.

        Returns the trip's first reading of the vehicle's minute counter, if it was found.
        """
        trip_file = self.path / f"{session_id}.bin"
        built.replace(trip_file)
        found = DecodedTrip()
        try:
            self._decoder.decode(trip_file, truncated, when, found)
        except (sqlite3.Error, OSError, ValueError) as exc:
            print(f"ingest: cannot decode {session_id}: {exc}", flush=True)
        return found.clock_reading
