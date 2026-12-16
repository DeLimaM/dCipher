"""The folder of the published trips."""

import sqlite3
from pathlib import Path

from ...domain.trip.clock_reading import ClockReading
from ...domain.trip.trip_time import TripTime
from .decoded_trip import DecodedTrip
from .trip_decoder import TripDecoder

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
