"""Liste blanche des requêtes de diagnostic : lecture seule, imposée par le code.

Toute requête émise par le logger passe par `check_request`. Ce qui n'est pas
explicitement autorisé ici est refusé. Le firmware du pont applique la même
règle (slcan_tx_allowed) en défense en profondeur.
"""

from __future__ import annotations

# Identifiants CAN autorisés en émission : requêtes OBD fonctionnelles et
# physiques (ISO 15765-4). Les réponses (0x7E8–0x7EF) ne sont jamais émises.
FUNCTIONAL_REQUEST_ID = 0x7DF
PHYSICAL_REQUEST_IDS = range(0x7E0, 0x7E8)

ALLOWED_SERVICES: dict[int, str] = {
    0x01: "OBD mode 01 — current data",
    0x03: "OBD mode 03 — stored DTCs",
    0x09: "OBD mode 09 — vehicle identification",
    0x19: "UDS ReadDTCInformation",
    0x22: "UDS ReadDataByIdentifier",
}

# Pour un message d'erreur explicite ; tout service absent d'ALLOWED_SERVICES
# est refusé, qu'il figure ici ou non.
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

# Une requête tient dans une trame unique ISO-TP (7 octets utiles).
MAX_REQUEST_LEN = 7


class ForbiddenRequest(Exception):
    """Requête refusée par la liste blanche."""


def check_tx_id(can_id: int) -> None:
    if can_id != FUNCTIONAL_REQUEST_ID and can_id not in PHYSICAL_REQUEST_IDS:
        raise ForbiddenRequest(f"identifier 0x{can_id:X} outside diagnostics (0x7DF, 0x7E0–0x7E7)")


def check_request(payload: bytes) -> None:
    """Lève ForbiddenRequest si la requête n'est pas une lecture autorisée."""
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
