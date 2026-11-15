"""Liste d'interrogation de la carte, tirée de definitions.yaml et servie par le NAS (`GET /api/poll`).

La carte la garde jusqu'à la suivante : changer les requêtes ne demande plus de flasher. Chaque requête repasse ici
par la liste blanche (`whitelist.py`) ; la carte applique la sienne, figée dans le firmware, quoi que dise le NAS.
Les bornes reprennent celles du firmware (`tripcore.h`) : une liste que la carte refuserait n'est jamais servie.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from .definitions import OBD_CURRENT_DATA, UDS_READ_DID, Definitions
from .whitelist import ForbiddenRequest, check_request, check_tx_id

POLL_MAX = 48  # TC_POLL_MAX
MIN_INTERVAL_MS = 50  # TC_POLL_MIN_INTERVAL_MS : la carte n'interroge jamais plus vite
PERIOD_MAX_MS = 0xFFFF  # période sur 16 bits dans la table de la carte
TIMEOUT_MAX_MS = 0xFFFF
POLL_SERVICES = (OBD_CURRENT_DATA, UDS_READ_DID)  # la carte n'émet que ces deux formes de requête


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
    if len(defs.signals) > POLL_MAX:
        raise PollPlanError(f"{len(defs.signals)} requests (> {POLL_MAX})")
    min_interval_ms = _ms(defs.min_interval)
    if min_interval_ms < MIN_INTERVAL_MS:
        raise PollPlanError(f"min_interval {min_interval_ms} ms (< {MIN_INTERVAL_MS})")
    timeout_ms = _ms(defs.timeout)
    if timeout_ms > TIMEOUT_MAX_MS:
        raise PollPlanError(f"timeout {timeout_ms} ms (> {TIMEOUT_MAX_MS})")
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
    plan: dict[str, Any] = {
        "version": defs.version,
        "defs_sha256": defs.sha256,
        "ecu": {"tx_id": defs.tx_id, "rx_id": defs.rx_id, "padding": defs.padding},
        "min_interval_ms": min_interval_ms,
        "timeout_ms": timeout_ms,
        "engine": None
        if engine is None
        else {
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
    return plan
