"""What the head unit did during a recording: the log of the program on it, and its use of the key."""

from collections.abc import Iterable, Iterator
from typing import NamedTuple

from .recording import SCREEN, SCREEN_LOG, TripEvent

# KEY_UNIT_* of the board (firmware/components/key/key_usb.h)
KEY_USES = {
    1: "key mounted",
    2: "key unmounted",
    3: "head unit asleep or off",
    4: "head unit back",
    5: "screen reads the values",
    6: "screen stopped reading the values",
}


class ScreenNote(NamedTuple):
    """One line of the program's log, or one use of the key (`by_board`), `ms` after the start of the recording."""

    ms: int
    by_board: bool
    text: str


def screen_journal(events: Iterable[TripEvent]) -> Iterator[ScreenNote]:
    """The notes of a recording, in order. A line is dated by its first piece; the last one may be cut."""
    line = bytearray()
    started = 0
    for event in events:
        if event.kind == SCREEN:
            yield ScreenNote(event.ms, True, _key_use(event.detail))
        elif event.kind == SCREEN_LOG:
            for piece in bytes.fromhex(event.detail).splitlines(keepends=True):
                if not line:
                    started = event.ms
                line += piece
                if piece.endswith(b"\n"):
                    yield ScreenNote(started, False, _text(line))
                    line.clear()
    if line:
        yield ScreenNote(started, False, _text(line))


def _key_use(detail: str) -> str:
    code = int(detail or "0", 16)
    return KEY_USES.get(code, f"use {code} of the key")


def _text(line: bytes | bytearray) -> str:
    return line.decode("ascii", "replace").rstrip("\r\n")
