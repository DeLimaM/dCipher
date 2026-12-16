#!/usr/bin/env python3
"""Transmission probe: do our requests reach the bus, and who answers?

SocketCAN echoes locally what is transmitted: seeing 7E0 in a capture does not
prove that the frame went out. This probe talks slcan directly to the bridge,
transmits two OBD 01 00 requests (0x7DF then 0x7E0) and reads after each one the
firmware flags (F command), which can0 does not report.

To be run by me, never by Claude, with can0 down:

    sudo bench/bridge.sh down
    .venv/bin/python bench/tx_probe.py --transmit-on-real-bus

The bridge is closed at the end in every case.
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import serial

from dcipher.domain.signals.whitelist import check_request, check_tx_id

REQUESTS = ((0x7DF, bytes([0x01, 0x00])), (0x7E0, bytes([0x01, 0x00])))
PADDING = 0x55
FLAG_WARNING = 0x04
FLAG_OVERRUN = 0x08
FLAG_PASSIVE = 0x20
FLAG_BUS_ERROR = 0x80
ERROR_FLAGS = FLAG_WARNING | FLAG_PASSIVE | FLAG_BUS_ERROR
RESPONSE_WAIT = 0.3
COMMAND_WAIT = 0.1
FRAME = re.compile(r"^t([0-9A-F]{3})([0-8])([0-9A-F]*)$")
STATE = re.compile(r"^F([0-9A-F]{2})$")


@dataclass
class Reading:
    """What the bridge sent back during a listening window."""

    frames: list[tuple[int, str]] = field(default_factory=list)
    accepted: int = 0
    refused: int = 0
    states: list[int] = field(default_factory=list)
    rest: bytes = b""

    def absorb(self, data: bytes) -> None:
        buffer = self.rest + data
        self.refused += buffer.count(b"\a")
        pieces = buffer.replace(b"\a", b"").split(b"\r")
        self.rest = pieces.pop()
        for piece in pieces:
            token = piece.decode("ascii", "replace")
            if token == "z":
                self.accepted += 1
            elif state := STATE.match(token):
                self.states.append(int(state.group(1), 16))
            elif frame := FRAME.match(token):
                nbytes = int(frame.group(2)) * 2
                self.frames.append((int(frame.group(1), 16), frame.group(3)[:nbytes]))


@dataclass
class Result:
    tx_id: int
    accepted: bool
    flags: int | None
    responses: list[tuple[int, str]]
    frames_seen: int


def request_frame(tx_id: int, service_pid: bytes) -> bytes:
    """Single-frame ISO-TP request, checked against the logger whitelist."""
    check_tx_id(tx_id)
    check_request(service_pid)
    data = bytes([len(service_pid)]) + service_pid
    data = data.ljust(8, bytes([PADDING]))
    return f"t{tx_id:03X}8{data.hex().upper()}\r".encode("ascii")


def listen(ser, duration: float) -> Reading:
    reading = Reading()
    end = time.monotonic() + duration
    while time.monotonic() < end:
        reading.absorb(ser.read(4096))
    return reading


def open_bridge(ser, wait: float) -> None:
    ser.write(b"C\rS6\rO\r")
    if listen(ser, wait).refused:
        raise RuntimeError("the bridge refused to open in normal mode")
    ser.write(b"F\r")  # clears the flags before the first transmission
    listen(ser, wait)


def probe(
    ser,
    response_wait: float = RESPONSE_WAIT,
    command_wait: float = COMMAND_WAIT,
) -> list[Result]:
    open_bridge(ser, command_wait)
    results = []
    for tx_id, request in REQUESTS:
        ser.write(request_frame(tx_id, request))
        reading = listen(ser, response_wait)
        ser.write(b"F\r")
        after = listen(ser, command_wait)
        frames = reading.frames + after.frames
        states = reading.states + after.states
        results.append(
            Result(
                tx_id=tx_id,
                accepted=reading.accepted > 0,
                flags=states[-1] if states else None,
                responses=[t for t in frames if t[0] >= 0x700],
                frames_seen=len(frames),
            )
        )
    return results


def verdict(r: Result) -> str:
    if r.responses:
        return "response received: the ECU talks on this address"
    if not r.accepted:
        return "request refused by the bridge: nothing was sent"
    if r.flags is None:
        return "bridge state unreadable: no conclusion possible"
    if r.flags & ERROR_FLAGS:
        return "bus error reported in this window, no response: transmission not confirmed"
    return "frame sent with no reported error, but nothing answers on this address"


def show(results: list[Result]) -> None:
    for r in results:
        flags = "unreadable" if r.flags is None else f"0x{r.flags:02X}"
        accepted = "yes" if r.accepted else "no"
        print(f"0x{r.tx_id:03X}: accepted={accepted}  flags={flags}  frames seen={r.frames_seen}")
        for ident, data in r.responses:
            print(f"    response 0x{ident:03X}: {data}")
        print(f"    → {verdict(r)}")


def can0_up(root: Path = Path("/sys/class/net")) -> bool:
    return (root / "can0").exists()


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - hardware
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("port", nargs="?", default="/dev/ttyACM0")
    parser.add_argument(
        "--transmit-on-real-bus",
        action="store_true",
        help="required: sends two OBD requests",
    )
    args = parser.parse_args(argv)
    if not args.transmit_on_real_bus:
        parser.error("--transmit-on-real-bus is required")
    if can0_up():
        print("can0 is up: run 'sudo bench/bridge.sh down' first", file=sys.stderr)
        return 1

    with serial.Serial(args.port, 115200, timeout=0.05) as ser:
        try:
            show(probe(ser))
        finally:
            ser.write(b"C\r")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
