from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from simbuild import SIM_BUILD, SIM_DIR

from dcipher.domain.signals.definitions import Definitions
from dcipher.infrastructure.definitions.definitions_file import DefinitionsFile

DEFS_PATH = Path(__file__).resolve().parents[1] / "definitions.yaml"


def segment(payload: bytes, pad: int = 0x55) -> list[bytes]:
    """Splits a message into 8-byte ISO-TP frames (sender side)."""
    if len(payload) <= 7:
        return [bytes([len(payload), *payload]).ljust(8, bytes([pad]))]
    frames = [bytes([0x10 | (len(payload) >> 8), len(payload) & 0xFF, *payload[:6]])]
    rest, sn = payload[6:], 1
    while rest:
        frames.append(bytes([0x20 | sn, *rest[:7]]).ljust(8, bytes([pad])))
        rest, sn = rest[7:], (sn + 1) & 0x0F
    return frames


@pytest.fixture(scope="session")
def defs() -> Definitions:
    return DefinitionsFile(DEFS_PATH).read()


@pytest.fixture(scope="session")
def sim_trip() -> Path:
    """The simulated firmware (firmware/test/sim), built once per session (make, about ten seconds the first time).
    Its coverage counts this session's runs only."""
    build = SIM_BUILD
    subprocess.run(["make", "-s", "-C", str(SIM_DIR)], check=True, timeout=600)
    for stale in (build / "main").glob("*.gcda"):
        stale.unlink(missing_ok=True)  # another test session may have removed it first
    return build / "sim_trip"
