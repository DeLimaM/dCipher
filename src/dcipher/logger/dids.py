"""Inventory of the UDS identifiers announced by the ECU, and comparison with a database.

The "DIDs supported in range" masks work like PIDs 0x00, 0x20… of
mode 01: 4 bytes in which each bit announces an identifier. The only read allowed:
service 0x22, through the usual path `IsoTpClient.request`.

The comparison shows which identifiers exist, not what they mean.
"""

from __future__ import annotations

import json
import time
import zipfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from ..domain.signals.decoder import supported_pids

UDS_READ_DID = 0x22
MAX_SILENT = 5  # silences in a row: ignition off or silent ECU

# Mask ranges (start, end, step of 0x20) found in the database's EDC17C84 170B files.
MASK_RUNS = (
    (0x0100, 0x0100),
    (0x2000, 0x22A0),
    (0x2400, 0x2620),
    (0x2800, 0x2A20),
    (0x2C00, 0x2C80),
    (0x2D00, 0x2DA0),
    (0x2E00, 0x2E00),
    (0x3400, 0x3440),
    (0xEF00, 0xEF80),
    (0xF000, 0xF000),
    (0xF0E0, 0xF0E0),
    (0xF120, 0xF140),
    (0xF1C0, 0xF1C0),
    (0xF400, 0xF480),
    (0xF600, 0xF6E0),
    (0xF800, 0xF800),
    (0xFD00, 0xFEA0),
    (0xFEE0, 0xFEE0),
)
MASK_DIDS = tuple(d for start, end in MASK_RUNS for d in range(start, end + 1, 0x20))
MASK_SET = frozenset(MASK_DIDS)

# The 4 values that identify a database file (same logic as DDT4All).
IDENT_DIDS = {"diagnostic": 0xF1A0, "fournisseur": 0xF18A, "logiciel": 0xF194, "version": 0xF195}


class Requester(Protocol):  # pragma: no cover - interface
    """Sends one diagnostic request and returns the answer."""

    def request(self, payload: bytes, timeout: float) -> bytes | None:
        """The answer to `payload`, or None after `timeout` seconds."""


@dataclass
class DidScan:
    """Result of an identifier scan: identity, support masks, refused and silent identifiers."""

    ident: dict[str, str] = field(default_factory=dict)
    masks: dict[int, str] = field(default_factory=dict)
    refused: list[int] = field(default_factory=list)
    silent: list[int] = field(default_factory=list)
    stopped: str = ""

    @property
    def announced(self) -> set[int]:
        """Identifiers the support masks announce."""
        out: set[int] = set()
        for base, mask in self.masks.items():
            out.update(supported_pids(base, bytes.fromhex(mask)))
        return out

    def to_json(self) -> dict[str, Any]:
        """JSON form, identifiers in hexadecimal."""
        return {
            "ident": self.ident,
            "masks": {f"{k:04X}": v for k, v in sorted(self.masks.items())},
            "refused": [f"{d:04X}" for d in self.refused],
            "silent": [f"{d:04X}" for d in self.silent],
            "stopped": self.stopped,
        }

    @classmethod
    def from_json(cls, doc: dict[str, Any]) -> DidScan:
        """Scan read back from its JSON form."""
        return cls(
            ident=dict(doc.get("ident", {})),
            masks={int(k, 16): v for k, v in doc.get("masks", {}).items()},
            refused=[int(d, 16) for d in doc.get("refused", [])],
            silent=[int(d, 16) for d in doc.get("silent", [])],
            stopped=str(doc.get("stopped", "")),
        )


def _text(data: bytes) -> str:
    return data.rstrip(b"\x00\xff ").decode("ascii", "replace").strip()


class _Pace:
    def __init__(self, interval: float, clock: Callable[[], float], sleep: Callable[[float], None]) -> None:
        self.interval = interval
        self.clock = clock
        self.sleep = sleep
        self.last = float("-inf")

    def wait(self) -> None:
        pause = self.last + self.interval - self.clock()
        if pause > 0:
            self.sleep(pause)
        self.last = self.clock()


def scan_dids(
    client: Requester,
    *,
    timeout: float,
    min_interval: float,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> DidScan:
    """Reads the identity identifiers and the support masks; stops after MAX_SILENT silent masks in a row."""
    scan = DidScan()
    pace = _Pace(min_interval, clock, sleep)

    def read(did: int) -> bytes | None:
        pace.wait()
        request = bytes([UDS_READ_DID, did >> 8, did & 0xFF])
        response = client.request(request, timeout)
        if response is None:
            scan.silent.append(did)
            return None
        if response[:3] != bytes([0x62, did >> 8, did & 0xFF]):
            scan.refused.append(did)
            return None
        return response[3:]

    for name, did in IDENT_DIDS.items():
        data = read(did)
        if data:
            scan.ident[name] = str(data[0]) if name == "diagnostic" else _text(data)

    silent_in_a_row = 0
    for base in MASK_DIDS:
        before = len(scan.silent)
        data = read(base)
        silent_in_a_row = silent_in_a_row + 1 if len(scan.silent) > before else 0
        if silent_in_a_row >= MAX_SILENT:
            scan.stopped = f"{MAX_SILENT} silent in a row: ignition on?"
            break
        if data is not None and len(data) >= 4:
            scan.masks[base] = data[:4].hex().upper()
    return scan


def report(scan: DidScan, known: dict[str, int] | None = None) -> str:
    """Text report of a scan."""
    lines = ["== Identifier inventory =="]
    for name in IDENT_DIDS:
        lines.append(f"{name:<12}: {scan.ident.get(name, 'not read')}")
    announced = scan.announced
    lines.append(
        f"masks: {len(scan.masks)} read, {len(scan.refused)} refused, {len(scan.silent)} silent"
        f"; {len(announced)} identifiers advertised"
    )
    if scan.stopped:
        lines.append(f"STOPPED: {scan.stopped}")
    if known:
        for name, did in sorted(known.items()):
            state = "advertised" if did in announced else "not advertised"
            lines.append(f"  {name:<14} {did:04X} : {state}")
    return "\n".join(lines)


@dataclass(frozen=True)
class Candidate:
    """A database file compared with the engine computer: identifiers in common and on one side only."""

    name: str
    exact: bool
    common: int
    only_ecu: tuple[int, ...]
    only_file: tuple[int, ...]

    @property
    def gap(self) -> int:
        """Number of identifiers on one side only."""
        return len(self.only_ecu) + len(self.only_file)


def _ident_matches(entry: dict[str, Any], ident: dict[str, str]) -> bool:
    if set(ident) != set(IDENT_DIDS):
        return False
    return (
        str(entry.get("diagnostic_version", "")).strip() == ident["diagnostic"]
        and ident["fournisseur"].startswith(str(entry.get("supplier_code", "\0")).strip())
        and str(entry.get("soft_version", "")).strip() == ident["logiciel"]
        and str(entry.get("version", "")).strip() == ident["version"]
    )


def _file_dids(document: dict[str, Any]) -> set[int]:
    out = set()
    for req in document.get("requests", []):
        sent = str(req.get("sentbytes", "")).upper()
        if len(sent) == 6 and sent.startswith("22"):
            out.add(int(sent[2:], 16))
    return out - MASK_SET


def compare_with_base(scan: DidScan, base_zip: Path) -> list[Candidate]:
    """Compares the inventory with the files of the same software, without extracting anything to disk."""
    announced = scan.announced
    covered = {base + i + 1 for base in scan.masks for i in range(32)}
    candidates = []
    with zipfile.ZipFile(base_zip) as archive:
        index = json.loads(archive.read("db.json"))
        for name, entry in index.items():
            idents = entry.get("autoidents", [])
            if not any(str(a.get("soft_version", "")).strip() == scan.ident.get("logiciel") for a in idents):
                continue
            dids = _file_dids(json.loads(archive.read(name))) & covered
            candidates.append(
                Candidate(
                    name=name,
                    exact=any(_ident_matches(a, scan.ident) for a in idents),
                    common=len(dids & announced),
                    only_ecu=tuple(sorted(announced - dids - MASK_SET)),
                    only_file=tuple(sorted(dids - announced)),
                )
            )
    return sorted(candidates, key=lambda c: (not c.exact, c.gap, c.name))


def compare_report(scan: DidScan, candidates: list[Candidate], top: int = 12) -> str:
    """Text report of the comparison, closest files first."""
    wanted = ", ".join(f"{k}={scan.ident.get(k, '?')}" for k in IDENT_DIDS)
    lines = [f"ECU: {wanted}", f"{len(candidates)} file(s) with the same software"]
    if not candidates:
        return "\n".join(lines)
    if not any(c.exact for c in candidates):
        lines.append("NO exact match on the 4 identifiers")
    for c in candidates[:top]:
        flag = "EXACT " if c.exact else "      "
        lines.append(
            f"{flag}{c.name}\n       common {c.common}, ECU only {len(c.only_ecu)}, file only {len(c.only_file)}"
        )
    best = candidates[0]
    lines.append(f"Closest, ECU only: {_listed(best.only_ecu)}")
    lines.append(f"Closest, file only: {_listed(best.only_file)}")
    return "\n".join(lines)


def _listed(dids: Sequence[int]) -> str:
    return " ".join(f"{did:04X}" for did in dids[:40]) or "none"
