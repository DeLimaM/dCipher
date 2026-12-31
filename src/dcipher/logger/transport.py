"""ISO-TP transport through the `can-isotp` kernel module, with a whitelist.

`IsoTpClient.request` is the logger's **only** transmission path: every
request goes through `check_request` there before reaching the socket.
"""

from __future__ import annotations

import errno
import json
import select
import socket
import struct
import subprocess
import time
from collections.abc import Callable
from typing import Protocol

from ..domain.signals.whitelist import check_request, check_tx_id

SOL_CAN_ISOTP = 106  # SOL_CAN_BASE (100) + CAN_ISOTP (6)
CAN_ISOTP_OPTS = 1
CAN_ISOTP_TX_PADDING = 0x004
P2_STAR_SECONDS = 5.0  # delay granted after "response pending" (NRC 0x78)
MAX_ISOTP_PAYLOAD = 4095
# Failed ISO-TP exchange, reported by the kernel on the socket (rest of the answer never
# received, missing flow control, wrong sequence): a lost answer, not a
# logger failure. The socket stays usable for the next request.
ISOTP_EXCHANGE_ERRORS = frozenset({errno.ETIMEDOUT, errno.ECOMM, errno.EILSEQ, errno.EBADMSG})


class IsoTpSocket(Protocol):  # pragma: no cover - interface
    """The part of an ISO-TP socket the client uses."""

    def send(self, data: bytes, /) -> int:
        """Sends one ISO-TP message."""

    def recv(self, _bufsize: int, /) -> bytes:
        """Receives one ISO-TP message."""

    def fileno(self) -> int:
        """File descriptor, for select."""

    def close(self) -> None:
        """Closes the socket."""


def open_isotp_socket(iface: str, tx_id: int, rx_id: int, padding: int | None) -> socket.socket:
    """Kernel ISO-TP socket on `iface`, sending to `tx_id` and receiving from `rx_id`."""
    sock = socket.socket(socket.AF_CAN, socket.SOCK_DGRAM, socket.CAN_ISOTP)
    flags = CAN_ISOTP_TX_PADDING if padding is not None else 0
    opts = struct.pack("=IIBBBB", flags, 0, 0, padding or 0, 0, 0)
    sock.setsockopt(SOL_CAN_ISOTP, CAN_ISOTP_OPTS, opts)
    sock.bind((iface, rx_id, tx_id))
    return sock


def iface_kind(iface: str) -> str:
    """Link type according to `ip -d -j link`: "vcan", "slcan"… or "unknown"."""
    try:
        out = subprocess.run(
            ["ip", "-details", "-json", "link", "show", "dev", iface],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        ).stdout
        info = json.loads(out)[0]
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return "unknown"
    kind = info.get("linkinfo", {}).get("info_kind")
    if kind:
        return str(kind)
    # slcan (line discipline) does not expose info_kind
    return "can" if info.get("link_type") == "can" else "unknown"


def _is_reply(request: bytes, data: bytes) -> bool:
    if not data:
        return False
    if data[0] == request[0] + 0x40:
        return True
    return len(data) >= 2 and data[0] == 0x7F and data[1] == request[0]


class IsoTpClient:
    """Diagnostic client over ISO-TP: only whitelisted requests are transmitted."""

    def __init__(self, sock: IsoTpSocket, tx_id: int, *, clock: Callable[[], float] = time.monotonic) -> None:
        check_tx_id(tx_id)
        self._sock = sock
        self._clock = clock
        self.tx_id = tx_id

    def _wait_readable(self, timeout: float) -> bool:
        readable, _, _ = select.select([self._sock], [], [], max(timeout, 0.0))
        return bool(readable)

    def _drain(self) -> None:
        """Discards late answers to a previous request."""
        while self._wait_readable(0):
            try:
                self._sock.recv(MAX_ISOTP_PAYLOAD)
            except OSError as exc:  # error from a previous exchange: already counted as missed
                if exc.errno not in ISOTP_EXCHANGE_ERRORS:
                    raise

    def request(self, payload: bytes, timeout: float) -> bytes | None:
        """The answer to `payload`, or None after `timeout`; ForbiddenRequest before anything is sent."""
        check_request(payload)  # raises ForbiddenRequest: nothing is transmitted
        self._drain()
        try:
            return self._exchange(payload, timeout)
        except OSError as exc:
            if exc.errno in ISOTP_EXCHANGE_ERRORS:
                return None
            raise

    def _exchange(self, payload: bytes, timeout: float) -> bytes | None:
        self._sock.send(payload)
        deadline = self._clock() + timeout
        while True:
            remaining = deadline - self._clock()
            if remaining <= 0 or not self._wait_readable(remaining):
                return None
            data = self._sock.recv(MAX_ISOTP_PAYLOAD)
            if not _is_reply(payload, data):
                continue
            if data[0] == 0x7F and len(data) >= 3 and data[2] == 0x78:
                deadline = self._clock() + P2_STAR_SECONDS
                continue
            return data

    def close(self) -> None:
        """Closes the socket."""
        self._sock.close()
