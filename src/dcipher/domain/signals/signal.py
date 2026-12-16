"""A value asked from the engine computer."""

from dataclasses import dataclass

from .formula import Formula

OBD_CURRENT_DATA = 0x01
UDS_READ_DID = 0x22


@dataclass(frozen=True)
class Signal:
    """Polled signal: request, answer bytes and formula."""

    name: str
    label: str
    unit: str
    service: int  # 0x01 (OBD PID) or 0x22 (UDS identifier)
    ident: int
    nbytes: int
    formula: Formula
    period: float
    status: str = ""  # empty: trusted; unseen, unverified, reduced_scale, refuted: see definitions.yaml
    poll: bool = True  # False: decoded (older trips carry its answers), not requested

    @property
    def request(self) -> bytes:
        """Request bytes that read this signal."""
        if self.service == OBD_CURRENT_DATA:
            return bytes([OBD_CURRENT_DATA, self.ident])
        return bytes([UDS_READ_DID, self.ident >> 8, self.ident & 0xFF])
