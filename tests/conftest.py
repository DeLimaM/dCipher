from __future__ import annotations

from pathlib import Path

import pytest

from dcipher.core.definitions import Definitions, load

DEFS_PATH = Path(__file__).resolve().parents[1] / "definitions.yaml"


def segment(payload: bytes, pad: int = 0x55) -> list[bytes]:
    """Découpe un message en trames ISO-TP de 8 octets (côté émetteur)."""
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
    return load(DEFS_PATH)
