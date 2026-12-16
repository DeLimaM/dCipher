"""A trip in the board's format decoded into its session."""

import sqlite3
from pathlib import Path

from ... import __version__
from ...domain.signals.definitions import Definitions
from ...domain.signals.event import Event
from ...domain.trip.trip_event import TIME_ANCHOR
from ...domain.trip.trip_frame import TripFrame
from ...domain.trip.trip_time import VEHICLE_CLOCK, TripTime
from ..tripformat.trip_reader import TripReader
from .decoded_trip import DecodedTrip
from .frame_recorder import FrameRecorder
from .raw_frame import RawFrame
from .raw_log import RawLog
from .session_db import SessionDb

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
