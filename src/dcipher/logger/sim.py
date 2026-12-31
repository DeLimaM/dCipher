"""Simulated engine ECU, for the bench without a car (vcan only).

Answers over ISO-TP on 0x7E8 to physical (0x7E0) and functional (0x7DF)
requests. Values change over time to imitate a trip.
"""

from __future__ import annotations

import math
import select
import threading
from collections.abc import Callable

from .dids import MASK_SET
from .transport import IsoTpSocket, iface_kind, open_isotp_socket

SIM_VIN = "SIMULATEUR0000001"  # 17 characters, obviously fake
SIM_ECU_NAME = "ECM-SIMULATEUR"
SIM_CALID = "SIMCAL0001"


def _u16(value: float) -> list[int]:
    v = max(0, min(0xFFFF, round(value)))
    return [v >> 8, v & 0xFF]


def _u8(value: float) -> list[int]:
    return [max(0, min(0xFF, round(value)))]


class SimulatedEcu:
    """Pure logic: request → answer, without a socket (directly testable)."""

    def __init__(self) -> None:
        self.pids: dict[int, Callable[[float], list[int]]] = {
            0x04: lambda t: _u8((30 + 25 * math.sin(t / 3)) * 255 / 100),
            0x05: lambda t: _u8(min(90.0, 20 + t) + 40),
            0x0B: lambda t: _u8((101 + 60 * max(0.0, math.sin(t / 3))) / 10),  # 10 kPa steps, like the car
            0x0C: lambda t: _u16((1800 + 1000 * math.sin(t / 3)) * 4),
            0x0D: lambda t: _u8(70 + 30 * math.sin(t / 7)),
            0x0F: lambda t: _u8(25 + 40),
            0x10: lambda t: _u16((25 + 20 * math.sin(t / 3)) * 100),
            0x23: lambda t: _u16((60000 + 40000 * math.sin(t / 3)) / 10),
            0x2F: lambda t: _u8(62 * 255 / 100),
            0x33: lambda t: _u8(101),
            0x42: lambda t: _u16(14100),
            0x46: lambda t: _u8(12 + 40),
            0x5C: lambda t: _u8(85 + 40),
            0x49: lambda t: _u8((20 + 20 * math.sin(t / 3)) * 255 / 100),
            0x4F: lambda t: [0, 0, 0, 255],  # byte D: maximum 2550 kPa, like the car
            0x5E: lambda t: _u16(max(0.0, 3 + 2.5 * math.sin(t / 3)) * 20),
        }
        self.dids: dict[int, Callable[[float], list[int]]] = {
            0xF190: lambda t: list(SIM_VIN.encode()),
            0xF186: lambda t: [0x01],  # default session
            0xF187: lambda t: list(b"SIM-0000000000"),
            0xF188: lambda t: list(b"SIMSW-00001"),
            0xF18C: lambda t: list(b"SN0000000001".ljust(16, b"\x00")),
            0xF197: lambda t: list(b"K9K SIMULE"),
            0x2001: lambda t: _u16(max(0.0, 12 + 8 * math.sin(t / 3)) * 100),  # "manufacturer" example
            # To test `dcipher dids`: ECU inventory and identity
            0xF1A0: lambda t: [65],
            0xF18A: lambda t: list(b"SIMBOSCH".ljust(12, b"\x00")),
            0xF194: lambda t: list(b"170B"),
            0xF195: lambda t: list(b"7H00"),
            0x2002: lambda t: _u16((1800 + 1000 * math.sin(t / 3)) * 4),
            0x2004: lambda t: _u16((60 + 40 * math.sin(t / 3)) * 32 + 12800),
            0x2007: lambda t: _u16((80 + 273) * 10),
            0x22BD: lambda t: [1],
            0x2401: lambda t: _u16(1010 + 600 * max(0.0, math.sin(t / 3))),
            0x2402: lambda t: _u16(1050 + 600 * max(0.0, math.sin(t / 3))),
            0x240B: lambda t: _u16(1010 + 600 * max(0.0, math.sin(t / 3))),
            0x242C: lambda t: _u16(12.34 * 100),
            0x2481: lambda t: [7],
            0x2806: lambda t: _u16(max(0.0, 12 + 8 * math.sin(t / 3)) * 100),
        }

    def supported_mask(self, base: int) -> list[int]:
        """Bytes of the PID support mask that starts after `base`."""
        bits = 0
        for i in range(32):
            pid = base + i + 1
            # the last bit announces the next mask if there are PIDs beyond
            chained = pid % 0x20 == 0 and any(p > pid for p in self.pids)
            if pid in self.pids or chained:
                bits |= 1 << (31 - i)
        return list(bits.to_bytes(4, "big"))

    def respond(self, req: bytes, t: float) -> bytes | None:
        """The simulated answer to `req` at time `t`, or None when the engine computer would stay silent."""
        if not req:
            return None
        sid = req[0]
        if sid == 0x01 and len(req) >= 2:
            out = [0x41]
            for pid in req[1:]:
                if pid % 0x20 == 0:
                    out += [pid, *self.supported_mask(pid)]
                elif pid in self.pids:
                    out += [pid, *self.pids[pid](t)]
            return bytes(out) if len(out) > 1 else bytes([0x7F, 0x01, 0x12])
        if sid == 0x09 and len(req) == 2:
            if req[1] == 0x02:
                return bytes([0x49, 0x02, 0x01, *SIM_VIN.encode()])
            if req[1] == 0x04:
                return bytes([0x49, 0x04, 0x01, *SIM_CALID.encode().ljust(16, b"\0")])
            if req[1] == 0x0A:
                return bytes([0x49, 0x0A, 0x01, *SIM_ECU_NAME.encode().ljust(20, b"\0")])
            return bytes([0x7F, 0x09, 0x12])
        if sid == 0x03:
            return bytes([0x43, 0x00])
        if sid == 0x22 and len(req) >= 3:
            did = int.from_bytes(req[1:3], "big")
            if did in self.dids:
                return bytes([0x62, req[1], req[2], *self.dids[did](t)])
            if did in MASK_SET:
                announced = sum(1 << (31 - (d - did - 1)) for d in self.dids if did < d <= did + 0x20)
                return bytes([0x62, req[1], req[2], *announced.to_bytes(4, "big")])
            return bytes([0x7F, 0x22, 0x31])
        return bytes([0x7F, sid, 0x11])


def serve(
    physical: IsoTpSocket,
    functional: IsoTpSocket,
    ecu: SimulatedEcu,
    stop: threading.Event,
    clock: Callable[[], float],
) -> int:
    """Service loop; returns the number of requests handled."""
    start = clock()
    handled = 0
    while not stop.is_set():
        readable, _, _ = select.select([physical, functional], [], [], 0.1)
        for sock in readable:
            req = sock.recv(4095)
            resp = ecu.respond(req, clock() - start)
            handled += 1
            if resp is not None:
                # always through the physical socket: the flow control of a
                # long answer comes back on 0x7E0
                physical.send(resp)
    return handled


class SimulatorRefused(OSError):
    """The simulator transmits answers: never anywhere but on vcan."""


def open_sim_sockets(iface: str, kind: Callable[[str], str] = iface_kind) -> tuple[IsoTpSocket, IsoTpSocket]:
    """ISO-TP sockets of the simulator (physical and functional requests), on a vcan interface only."""
    found = kind(iface)
    if found != "vcan":
        raise SimulatorRefused(f"simulator refused on {iface} (type: {found}): vcan only")
    physical = open_isotp_socket(iface, tx_id=0x7E8, rx_id=0x7E0, padding=0x55)
    functional = open_isotp_socket(iface, tx_id=0x7E8, rx_id=0x7DF, padding=0x55)
    return physical, functional
