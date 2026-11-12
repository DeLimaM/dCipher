"""État de la carte pour le tableau de bord : résumé calculé ici, l'interface ne fait que l'afficher.

Source : `device.json`, écrit par `ingest` à chaque `POST /api/device`. Pendant un envoi, la carte ajoute `state` à
"uploading", `upload_done` et `upload_total` ; pendant l'envoi au fil de l'eau, `state` à "live" ; pendant l'envoi de
l'archive du bus entier (microSD du WiCAN), `state` à "archive". L'état de la microSD est dans `archive`.
Le contenu vient du réseau : tout champ peut manquer ou être faux.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

UPLOAD_STALE_SECONDS = 120.0  # coupure pendant un envoi : la carte n'a pas pu dire qu'il était fini
MINUTE, HOUR, DAY = 60, 3600, 86400
NEVER, UPLOADING, LIVE, ALERT, WAITING, OK = "never", "uploading", "live", "alert", "waiting", "ok"
# Par gravité : la première présente donne son nom à l'alerte.
ALERTS = (
    ("write_errors", "flash write errors", "Flash write errors"),
    ("overwritten", "trips overwritten", "Overwritten sectors"),
    ("bus_off", "CAN bus-off", "Bus-off events"),
    ("rx_dropped", "frames dropped", "Dropped frames"),
)


def read_status(path: Path) -> dict[str, Any] | None:
    try:
        status = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return status if isinstance(status, dict) else None


def _count(status: dict[str, Any], key: str) -> int:
    value = status.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _age_seconds(status: dict[str, Any], now: float) -> float | None:
    try:
        return max(0.0, now - datetime.fromisoformat(status["received"]).timestamp())
    except (KeyError, TypeError, ValueError):
        return None


def age_text(seconds: float | None) -> str:
    if seconds is None:
        return "unknown"
    if seconds < MINUTE:
        return "just now"
    if seconds < HOUR:
        return f"{int(seconds // MINUTE)} min ago"
    if seconds < DAY:
        return f"{int(seconds // HOUR)} h ago"
    return f"{int(seconds // DAY)} d ago"


def _state(status: dict[str, Any], age: float | None) -> tuple[str, str]:
    if status.get("state") == "uploading" and age is not None and age < UPLOAD_STALE_SECONDS:
        done, total = _count(status, "upload_done"), _count(status, "upload_total")
        return UPLOADING, f"Board: uploading {min(done + 1, total)}/{total}" if total else "Board: uploading"
    if status.get("state") == "live" and age is not None and age < UPLOAD_STALE_SECONDS:
        return LIVE, "Board: streaming"
    if status.get("state") == "archive" and age is not None and age < UPLOAD_STALE_SECONDS:
        return UPLOADING, "Board: sending bus archive"
    for key, short, _ in ALERTS:
        if _count(status, key):
            return ALERT, f"Board: {short}"
    pending = _count(status, "pending")
    if pending:
        return WAITING, f"Board: {pending} trip{'s' if pending > 1 else ''} waiting"
    return OK, "Board: all sent"


SECTOR_KIB = 4  # secteur de l'archive (core/archive.py)


def _archive_facts(status: dict[str, Any]) -> list[dict[str, Any]]:
    """Rien sans lecteur : la Waveshare n'envoie pas ce champ."""
    archive = status.get("archive")
    if not isinstance(archive, dict):
        return []
    state = str(archive.get("state", "–"))
    size = _count(archive, "card_mb")
    errors = _count(archive, "write_errors")
    card = f"{state}, {size / 1024:.1f} GB" if size else state
    if errors:
        card += f", {errors} write errors"
    lost = _count(status, "archive_lost")
    return [
        {"label": "SD card", "value": card, "alert": state == "failed" or errors > 0},
        {"label": "Bus archive to send", "value": f"{_count(archive, 'unsent') * SECTOR_KIB / 1024:.1f} MB"},
        {
            "label": "Archive uploads",
            "value": f"{_count(status, 'archive_uploads_ok')} ok, {_count(status, 'archive_uploads_failed')} failed",
        },
        {"label": "Archive records lost", "value": str(lost), "alert": lost > 0},
    ]


def _facts(status: dict[str, Any], age: float | None) -> list[dict[str, Any]]:
    facts: list[dict[str, Any]] = [
        {"label": "Last contact", "value": age_text(age)},
        {"label": "Trips waiting", "value": str(_count(status, "pending"))},
        {"label": "Trips since start", "value": str(_count(status, "trips"))},
        {
            "label": "Uploads since start",
            "value": f"{_count(status, 'uploads_ok')} ok, {_count(status, 'uploads_failed')} failed",
        },
        {"label": "Wi-Fi signal", "value": f"{status['rssi']} dBm" if _count(status, "rssi") else "–"},
        {"label": "Mode", "value": str(status.get("mode", "–"))},
        {"label": "Frames kept", "value": f"{_count(status, 'kept')} of {_count(status, 'frames')}"},
    ]
    facts += [
        {"label": label, "value": str(_count(status, key)), "alert": _count(status, key) > 0}
        for key, _, label in ALERTS
    ]
    facts += _archive_facts(status)
    facts.append({"label": "Last error", "value": str(status.get("last_error") or "none")})
    facts.append({"label": "Firmware", "value": f"{status.get('firmware', '–')} ({status.get('defs', '–')})"})
    return facts


def summarize(status: dict[str, Any] | None, now: float) -> dict[str, Any]:
    if status is None:
        return {"state": NEVER, "label": "Board: no contact yet", "age": "", "facts": []}
    age = _age_seconds(status, now)
    state, label = _state(status, age)
    return {"state": state, "label": label, "age": age_text(age), "facts": _facts(status, age)}
