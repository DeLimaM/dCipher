"""Ce que le tableau de bord attend d'un service vidéo. Le service est dans `dcipher.server`, branché sur le NAS."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol


class VideoError(ValueError):
    """Demande invalide."""


class VideoBusy(RuntimeError):
    """Trop de vidéos en attente."""


class VideoBackend(Protocol):
    def request(self, info: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]: ...

    def status(self, key: str) -> dict[str, Any] | None: ...

    def cancel(self, key: str) -> bool: ...

    def path_of(self, key: str) -> Path: ...

    def name_of(self, key: str) -> str: ...
