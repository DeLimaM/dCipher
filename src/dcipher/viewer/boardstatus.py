"""État de la carte pour le tableau de bord : résumé calculé ici, l'interface ne fait que l'afficher.

Source : `device.json`, écrit par `ingest` à chaque `POST /api/device`. La carte n'envoie que le bus entier, gardé dans
son archive (microSD, ou mémoire interne sans carte) : l'état de l'archive est dans `archive`, `unsent` en secteurs.
Pendant un envoi, elle ajoute `state` à "uploading" (archive en retard), `upload_done` et `upload_total` en secteurs ;
pendant une capture suivie au fil de l'eau, `state` à "live". `plan` dit d'où vient la liste d'interrogation.
`reset` dit pourquoi le démarrage en cours a eu lieu, `crash` la cause et la pile d'appels du plantage qui l'a causé.
Le contenu vient du réseau : tout champ peut manquer ou être faux.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

UPLOAD_STALE_SECONDS = 120.0  # coupure pendant un envoi : la carte n'a pas pu dire qu'il était fini
MINUTE, HOUR, DAY = 60, 3600, 86400
SECTOR_KIB = 4  # secteur de l'archive (tcarchive.h, core/archive.py)
NEVER, UPLOADING, LIVE, ALERT, WAITING, OK = "never", "uploading", "live", "alert", "waiting", "ok"
STORES = {"sd": "SD card", "flash": "internal flash", "none": "none"}
# Par gravité : la première présente donne son nom à l'alerte. (bloc, champ) : bloc None pour la racine.
ALERTS = (
    (("archive", "write_errors"), "archive write errors", "Archive write errors"),
    (("archive", "overwritten"), "unsent data overwritten", "Sectors overwritten unsent"),
    ((None, "archive_lost"), "records lost", "Records lost"),
    ((None, "bus_off"), "CAN bus-off", "Bus-off events"),
    ((None, "rx_dropped"), "frames dropped", "Dropped frames"),
)

# Raison du démarrage en cours (`reset` : nom d'esp_reset_reason, "sleep" au réveil de veille) : libellé, panne ou non.
RESETS = {
    "sleep": ("woke from sleep", False),
    "poweron": ("power on", False),
    "sw": ("software restart", False),
    "brownout": ("supply voltage drop (brownout)", True),
    "pwr_glitch": ("power glitch", True),
    "panic": ("crash", True),
    "int_wdt": ("crash (interrupt watchdog)", True),
    "task_wdt": ("crash (task watchdog)", True),
    "wdt": ("crash (watchdog)", True),
    "cpu_lockup": ("crash (CPU lockup)", True),
}


def read_status(path: Path) -> dict[str, Any] | None:
    try:
        status = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return status if isinstance(status, dict) else None


def _block(status: dict[str, Any], key: str | None) -> dict[str, Any]:
    if key is None:
        return status
    value = status.get(key)
    return value if isinstance(value, dict) else {}


def _count(status: dict[str, Any], key: str) -> int:
    value = status.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _mb(sectors: int) -> str:
    return f"{sectors * SECTOR_KIB / 1024:.1f}"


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


def _archive_failed(archive: dict[str, Any]) -> bool:
    """Rien n'est gardé : ni microSD ni mémoire interne utilisable."""
    return archive.get("state") == "failed"


def _state(status: dict[str, Any], age: float | None) -> tuple[str, str]:
    fresh = age is not None and age < UPLOAD_STALE_SECONDS
    if status.get("state") == "uploading" and fresh:
        done, total = _count(status, "upload_done"), _count(status, "upload_total")
        return UPLOADING, f"Board: uploading {_mb(done)} of {_mb(total)} MB" if total else "Board: uploading"
    if status.get("state") == "live" and fresh:
        return LIVE, "Board: streaming"
    archive = _block(status, "archive")
    if _archive_failed(archive):
        return ALERT, "Board: archive failed"
    for (block, key), short, _ in ALERTS:
        if _count(_block(status, block), key):
            return ALERT, f"Board: {short}"
    unsent = _count(archive, "unsent")
    if unsent:
        return WAITING, f"Board: {_mb(unsent)} MB waiting"
    return OK, "Board: all sent"


def _store_fact(archive: dict[str, Any]) -> dict[str, Any]:
    store = str(archive.get("store", "–"))
    value = STORES.get(store, store)
    size = _count(archive, "card_mb")
    if store == "sd" and size:
        value += f", {size / 1024:.1f} GB"
    sd = archive.get("sd")
    if store != "sd" and sd not in (None, "none"):  # repli sur la mémoire interne : dire pourquoi
        value += f" (SD card {sd})"
    if archive.get("state") not in (None, "ready"):
        value += f", {archive['state']}"
    return {"label": "Archive", "value": value, "alert": _archive_failed(archive)}


def _plan_fact(status: dict[str, Any]) -> dict[str, Any]:
    plan = _block(status, "plan")
    source = plan.get("source")
    value = str(status.get("defs", "–"))
    if source:
        value += f" (from {'the NAS' if source == 'nas' else 'the firmware'})"
    return {"label": "Poll list", "value": value}


def _reset_facts(status: dict[str, Any]) -> list[dict[str, Any]]:
    reset = status.get("reset")
    if not isinstance(reset, str):
        return [{"label": "Last restart", "value": "–"}]
    text, fault = RESETS.get(reset, (reset, False))
    crash = _block(status, "crash")
    reason = crash.get("reason")
    if isinstance(reason, str) and reason:
        text += f": {reason}"
    facts = [{"label": "Last restart", "value": text, "alert": fault}]
    backtrace = crash.get("backtrace")
    if isinstance(backtrace, list) and backtrace:
        facts.append({"label": "Crash backtrace", "value": " ".join(str(pc) for pc in backtrace)})
    return facts


def _facts(status: dict[str, Any], age: float | None) -> list[dict[str, Any]]:
    archive = _block(status, "archive")
    poll = _block(status, "poll")
    facts: list[dict[str, Any]] = [{"label": "Last contact", "value": age_text(age)}]
    if archive:
        facts.append(_store_fact(archive))
    facts += [
        {"label": "Waiting for the NAS", "value": f"{_mb(_count(archive, 'unsent'))} MB"},
        {
            "label": "Uploads since start",
            "value": f"{_count(status, 'archive_uploads_ok')} ok, {_count(status, 'archive_uploads_failed')} failed",
        },
        {"label": "Captures since start", "value": str(_count(status, "captures"))},
        {"label": "Frames received", "value": str(_count(status, "frames"))},
        {"label": "Wi-Fi signal", "value": f"{status['rssi']} dBm" if _count(status, "rssi") else "–"},
        {"label": "Mode", "value": str(status.get("mode", "–"))},
        _plan_fact(status),
        {
            "label": "Poll answers",
            "value": f"{_count(poll, 'answers')} of {_count(poll, 'requests')}, {_count(poll, 'timeouts')} timeouts",
        },
    ]
    for (block, key), _, label in ALERTS:
        count = _count(_block(status, block), key)
        facts.append({"label": label, "value": str(count), "alert": count > 0})
    facts.append({"label": "Last error", "value": str(status.get("last_error") or "none")})
    facts += _reset_facts(status)
    facts.append({"label": "Firmware", "value": str(status.get("firmware", "–"))})
    return facts


def summarize(status: dict[str, Any] | None, now: float) -> dict[str, Any]:
    if status is None:
        return {"state": NEVER, "label": "Board: no contact yet", "age": "", "facts": []}
    age = _age_seconds(status, now)
    state, label = _state(status, age)
    return {"state": state, "label": label, "age": age_text(age), "facts": _facts(status, age)}
