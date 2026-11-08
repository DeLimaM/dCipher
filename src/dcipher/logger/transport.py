"""Transport ISO-TP par le module noyau `can-isotp`, avec liste blanche.

`IsoTpClient.request` est le **seul** chemin d'émission du logger : chaque
requête y passe par `check_request` avant d'atteindre la socket.
"""

from __future__ import annotations

import errno
import json
import select
import socket
import struct
import subprocess
import time
from typing import Protocol

from ..core.whitelist import check_request, check_tx_id

SOL_CAN_ISOTP = 106  # SOL_CAN_BASE (100) + CAN_ISOTP (6)
CAN_ISOTP_OPTS = 1
CAN_ISOTP_TX_PADDING = 0x004
P2_STAR_SECONDS = 5.0  # délai accordé après « réponse en attente » (NRC 0x78)
MAX_ISOTP_PAYLOAD = 4095
# Échange ISO-TP raté, signalé par le noyau sur la socket (suite de réponse jamais
# reçue, contrôle de flux absent, séquence fausse) : une réponse perdue, pas une
# panne du logger. La socket reste utilisable pour la requête suivante.
ISOTP_EXCHANGE_ERRORS = frozenset({errno.ETIMEDOUT, errno.ECOMM, errno.EILSEQ, errno.EBADMSG})


class IsoTpSocket(Protocol):  # pragma: no cover - interface
    def send(self, data: bytes, /) -> int: ...
    def recv(self, bufsize: int, /) -> bytes: ...
    def fileno(self) -> int: ...
    def close(self) -> None: ...


def open_isotp_socket(iface: str, tx_id: int, rx_id: int, padding: int | None) -> socket.socket:
    sock = socket.socket(socket.AF_CAN, socket.SOCK_DGRAM, socket.CAN_ISOTP)
    flags = CAN_ISOTP_TX_PADDING if padding is not None else 0
    opts = struct.pack("=IIBBBB", flags, 0, 0, padding or 0, 0, 0)
    sock.setsockopt(SOL_CAN_ISOTP, CAN_ISOTP_OPTS, opts)
    sock.bind((iface, rx_id, tx_id))
    return sock


def iface_kind(iface: str) -> str:
    """Type de lien d'après `ip -d -j link` : « vcan », « slcan »… ou « inconnu »."""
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
    # slcan (discipline de ligne) n'expose pas de info_kind
    return "can" if info.get("link_type") == "can" else "unknown"


def _is_reply(request: bytes, data: bytes) -> bool:
    if not data:
        return False
    if data[0] == request[0] + 0x40:
        return True
    return len(data) >= 2 and data[0] == 0x7F and data[1] == request[0]


class IsoTpClient:
    def __init__(self, sock: IsoTpSocket, tx_id: int, *, clock=time.monotonic) -> None:
        check_tx_id(tx_id)
        self._sock = sock
        self._clock = clock
        self.tx_id = tx_id

    def _wait_readable(self, timeout: float) -> bool:
        readable, _, _ = select.select([self._sock], [], [], max(timeout, 0.0))
        return bool(readable)

    def _drain(self) -> None:
        """Jette les réponses tardives d'une requête précédente."""
        while self._wait_readable(0):
            try:
                self._sock.recv(MAX_ISOTP_PAYLOAD)
            except OSError as exc:  # erreur d'un échange précédent : déjà compté comme manqué
                if exc.errno not in ISOTP_EXCHANGE_ERRORS:
                    raise

    def request(self, payload: bytes, timeout: float) -> bytes | None:
        check_request(payload)  # lève ForbiddenRequest : rien n'est émis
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
        self._sock.close()
