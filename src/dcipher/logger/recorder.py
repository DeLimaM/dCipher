"""What goes over the bus, written to a log as it arrives."""

from __future__ import annotations

import threading
from pathlib import Path

import can

from ..domain.signals.decoder import Event
from ..infrastructure.candump import event_line, frame_line


class Recorder(can.Listener):
    """Writes every frame python-can receives, and what the poller notices, to one log. Shared by threads."""

    def __init__(self, path: Path, iface: str) -> None:
        self.path = path
        self._iface = iface
        self._file = path.open("x", encoding="ascii", errors="replace")
        self._lock = threading.Lock()
        self.frames = 0
        self.error_frames = 0

    def on_message_received(self, msg: can.Message) -> None:
        """Writes one frame; an error frame becomes an event."""
        if msg.is_error_frame:
            self.error_frames += 1
            self.add_event(Event(msg.timestamp, "error_frame", f"{msg.arbitration_id:08X}"))
            return
        self.frames += 1
        extended, remote = msg.is_extended_id, msg.is_remote_frame
        line = frame_line(
            msg.timestamp, self._iface, msg.arbitration_id, bytes(msg.data), extended=extended, remote=remote
        )
        self._write(line)

    def add_event(self, event: Event) -> None:
        """Writes something that is not a frame."""
        self._write(event_line(event.ts, event.kind, event.detail))

    def flush(self) -> None:
        """Pushes what is buffered to the file."""
        with self._lock:
            self._file.flush()

    def close(self) -> None:
        """Closes the file."""
        with self._lock:
            self._file.close()

    def print_counts(self) -> None:
        """Prints the counters at the end of a recording."""
        print(f"frames: {self.frames}  error frames: {self.error_frames}")

    def _write(self, line: str) -> None:
        with self._lock:
            self._file.write(line)
