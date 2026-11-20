"""Whitelist of diagnostic requests: read-only, enforced by the code.

Every request sent by the logger goes through `check_request`. Whatever is not
explicitly allowed here is refused. The bridge firmware applies the same
rule (slcan_tx_allowed, from the header generated out of this module) as defence in depth.
"""

from __future__ import annotations

from typing import NamedTuple

# CAN identifiers allowed for transmission: functional and physical OBD
# requests (ISO 15765-4). Answers (0x7E8–0x7EF) are never transmitted.
FUNCTIONAL_REQUEST_ID = 0x7DF
PHYSICAL_REQUEST_IDS = range(0x7E0, 0x7E8)

ALLOWED_SERVICES: dict[int, str] = {
    0x01: "OBD mode 01 — current data",
    0x03: "OBD mode 03 — stored DTCs",
    0x09: "OBD mode 09 — vehicle identification",
    0x19: "UDS ReadDTCInformation",
    0x22: "UDS ReadDataByIdentifier",
}


class LengthRule(NamedTuple):
    """Allowed request lengths for one service, service byte included."""

    min_len: int
    max_len: int
    odd_only: bool  # 0x22: service byte + whole 2-byte identifiers
    message: str


# The same table drives the bridge firmware (generated `slcan_whitelist.h`, firmware/tools/gen_tables.py).
LENGTH_RULES: dict[int, LengthRule] = {
    0x01: LengthRule(2, 7, False, "mode 01: 1 to 6 PIDs expected"),
    0x03: LengthRule(1, 1, False, "mode 03: no parameter expected"),
    0x09: LengthRule(2, 2, False, "mode 09: a single InfoType expected"),
    0x19: LengthRule(2, 7, False, "UDS 0x19: sub-function expected"),
    0x22: LengthRule(3, 7, True, "UDS 0x22: 2-byte identifiers expected"),
}

# For an explicit error message; any service missing from ALLOWED_SERVICES
# is refused, whether it is listed here or not.
KNOWN_FORBIDDEN: dict[int, str] = {
    0x04: "OBD mode 04 — clear DTCs",
    0x10: "UDS DiagnosticSessionControl",
    0x11: "UDS ECUReset",
    0x14: "UDS ClearDiagnosticInformation",
    0x27: "UDS SecurityAccess",
    0x2E: "UDS WriteDataByIdentifier",
    0x2F: "UDS InputOutputControlByIdentifier",
    0x31: "UDS RoutineControl",
    0x34: "UDS RequestDownload",
    0x3E: "UDS TesterPresent",
}

# A request fits in a single ISO-TP frame (7 payload bytes).
MAX_REQUEST_LEN = 7


class ForbiddenRequest(Exception):
    """Request refused by the whitelist."""


def check_tx_id(can_id: int) -> None:
    """ForbiddenRequest unless `can_id` is a diagnostic request identifier."""
    if can_id != FUNCTIONAL_REQUEST_ID and can_id not in PHYSICAL_REQUEST_IDS:
        raise ForbiddenRequest(f"identifier 0x{can_id:X} outside diagnostics (0x7DF, 0x7E0–0x7E7)")


def check_request(payload: bytes) -> None:
    """Raises ForbiddenRequest if the request is not an allowed read."""
    if not payload:
        raise ForbiddenRequest("empty request")
    if len(payload) > MAX_REQUEST_LEN:
        raise ForbiddenRequest(f"request of {len(payload)} bytes (> {MAX_REQUEST_LEN})")
    sid = payload[0]
    if sid not in ALLOWED_SERVICES:
        name = KNOWN_FORBIDDEN.get(sid, "service not allowed")
        raise ForbiddenRequest(f"service 0x{sid:02X} refused ({name})")
    rule = LENGTH_RULES[sid]
    n = len(payload)
    if not rule.min_len <= n <= rule.max_len or (rule.odd_only and n % 2 == 0):
        raise ForbiddenRequest(rule.message)
