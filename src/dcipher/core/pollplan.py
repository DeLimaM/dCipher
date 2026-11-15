"""Liste d'interrogation de la carte, tirée de definitions.yaml et servie par le NAS (`GET /api/poll`).

La carte la garde jusqu'à la suivante : changer les requêtes ne demande plus de flasher. Chaque requête repasse ici
par la liste blanche (`whitelist.py`) ; la carte applique la sienne, figée dans le firmware, quoi que dise le NAS.
Les bornes reprennent celles du firmware (`tripcore.h`) : une liste que la carte refuserait n'est jamais servie.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from .definitions import OBD_CURRENT_DATA, UDS_READ_DID, Definitions
from .whitelist import ForbiddenRequest, check_request, check_tx_id

POLL_MAX = 48  # TC_POLL_MAX
MIN_INTERVAL_MS = 50  # TC_POLL_MIN_INTERVAL_MS : la carte n'interroge jamais plus vite
PERIOD_MAX_MS = 0xFFFF  # période sur 16 bits dans la table de la carte
TIMEOUT_MAX_MS = 0xFFFF
POLL_SERVICES = (OBD_CURRENT_DATA, UDS_READ_DID)  # la carte n'émet que ces deux formes de requête
RX_IDS = (0x7E8, 0x7EF)  # réponses que la carte accepte
PLAN_MAX_TEXT = 4096  # TC_POLL_PLAN_MAX_TEXT : place réservée par la carte pour garder la liste
VERSION_TEXT = re.compile(r"[A-Za-z0-9._:-]{1,23}")  # un seul mot, plus court que TC_POLL_VERSION_SIZE
TEXT_FORMAT = "dcipher-poll 1"


class PollPlanError(ValueError):
    """Liste d'interrogation que la carte ne doit pas recevoir."""


def _ms(seconds: float) -> int:
    return round(seconds * 1000)


def poll_plan(defs: Definitions) -> dict[str, Any]:
    """La liste, prête à servir en JSON. `etag` : empreinte du reste, pour ne la renvoyer que si elle change."""
    try:
        check_tx_id(defs.tx_id)
    except ForbiddenRequest as exc:
        raise PollPlanError(str(exc)) from exc
    if not RX_IDS[0] <= defs.rx_id <= RX_IDS[1]:
        raise PollPlanError(f"rx_id 0x{defs.rx_id:03X} outside 0x{RX_IDS[0]:03X}..0x{RX_IDS[1]:03X}")
    if len(defs.signals) > POLL_MAX:
        raise PollPlanError(f"{len(defs.signals)} requests (> {POLL_MAX})")
    min_interval_ms = _ms(defs.min_interval)
    if min_interval_ms < MIN_INTERVAL_MS:
        raise PollPlanError(f"min_interval {min_interval_ms} ms (< {MIN_INTERVAL_MS})")
    timeout_ms = _ms(defs.timeout)
    if not 1 <= timeout_ms <= TIMEOUT_MAX_MS:
        raise PollPlanError(f"timeout {timeout_ms} ms outside 1..{TIMEOUT_MAX_MS}")
    requests = []
    for s in defs.signals:
        if s.service not in POLL_SERVICES:
            raise PollPlanError(f"{s.name} : service 0x{s.service:02X} not polled by the card")
        try:
            check_request(s.request)
        except ForbiddenRequest as exc:
            raise PollPlanError(f"{s.name} : {exc}") from exc
        period_ms = _ms(s.period)
        if not min_interval_ms <= period_ms <= PERIOD_MAX_MS:
            raise PollPlanError(f"{s.name} : period {period_ms} ms outside {min_interval_ms}..{PERIOD_MAX_MS}")
        requests.append({"name": s.name, "service": s.service, "ident": s.ident, "period_ms": period_ms})
    engine = defs.engine
    if engine is None:
        raise PollPlanError("poll.engine missing : the card polls only with the engine running")
    if not VERSION_TEXT.fullmatch(defs.version):
        raise PollPlanError(f"version {defs.version!r} : one word of 1 to 23 characters [A-Za-z0-9._:-]")
    plan: dict[str, Any] = {
        "version": defs.version,
        "defs_sha256": defs.sha256,
        "ecu": {"tx_id": defs.tx_id, "rx_id": defs.rx_id, "padding": defs.padding},
        "min_interval_ms": min_interval_ms,
        "timeout_ms": timeout_ms,
        "engine": {
            "can_id": engine.can_id,
            "first_byte": engine.first_byte,
            "bytes": engine.nbytes,
            "min_raw": engine.min_raw,
        },
        "requests": requests,
    }
    # Sans defs_sha256 : un commentaire changé dans le fichier ne fait pas recharger la carte.
    content = {k: v for k, v in plan.items() if k != "defs_sha256"}
    canonical = json.dumps(content, sort_keys=True, separators=(",", ":")).encode()
    plan["etag"] = hashlib.sha256(canonical).hexdigest()[:16]
    if len(poll_plan_text(plan).encode()) > PLAN_MAX_TEXT:
        raise PollPlanError(f"text form over {PLAN_MAX_TEXT} bytes")
    return plan


def poll_plan_text(plan: dict[str, Any]) -> str:
    """La même liste au format texte lu par la carte (`tc_poll_plan_parse`, `tripcore.h`) : une directive par ligne,
    nombres en hexadécimal sans préfixe pour les identifiants, en décimal pour les durées et les seuils."""
    ecu, engine = plan["ecu"], plan["engine"]
    padding = "-" if ecu["padding"] is None else f"{ecu['padding']:02X}"
    lines = [
        TEXT_FORMAT,
        f"etag {plan['etag']}",
        f"version {plan['version']}",
        f"ecu {ecu['tx_id']:03X} {ecu['rx_id']:03X} {padding}",
        f"timing {plan['min_interval_ms']} {plan['timeout_ms']}",
        f"engine {engine['can_id']:03X} {engine['first_byte']} {engine['bytes']} {engine['min_raw']}",
    ]
    for r in plan["requests"]:
        width = 4 if r["service"] == UDS_READ_DID else 2
        lines.append(f"req {r['service']:02X} {r['ident']:0{width}X} {r['period_ms']}")
    lines.append(f"end {len(plan['requests'])}")
    return "\n".join(lines) + "\n"
