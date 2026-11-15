"""Whitelist of diagnostic requests: read-only, enforced by the code.

Every request sent by the logger goes through `check_request`. Whatever is not
explicitly allowed here is refused. The bridge firmware applies the same
rule (slcan_tx_allowed) as defence in depth.
"""

from __future__ import annotations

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
    n = len(payload)
    if sid == 0x01 and not 2 <= n <= 7:
        raise ForbiddenRequest("mode 01: 1 to 6 PIDs expected")
    if sid == 0x03 and n != 1:
        raise ForbiddenRequest("mode 03: no parameter expected")
    if sid == 0x09 and n != 2:
        raise ForbiddenRequest("mode 09: a single InfoType expected")
    if sid == 0x22 and (n < 3 or n % 2 == 0):
        raise ForbiddenRequest("UDS 0x22: 2-byte identifiers expected")
    if sid == 0x19 and n < 2:
        raise ForbiddenRequest("UDS 0x19: sub-function expected")
