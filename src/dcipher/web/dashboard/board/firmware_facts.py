"""Section "Firmware" of the board's details."""

from ....domain.board.board_status import BoardStatus
from .fact import Fact

SECTION = "Firmware"


class FirmwareFacts:
    """What runs on the board: firmware version, update under way, poll list, settings."""

    def __init__(self, status: BoardStatus) -> None:
        self._content = status.content

    def facts(self) -> list[Fact]:
        """The lines of the section."""
        return [
            Fact(SECTION, "Version", str(self._content.get("firmware", "–"))),
            *self._update_facts(),
            Fact(SECTION, "Poll list", f"{self._content.get('defs', '–')}{self._poll_list_origin()}"),
            *self._settings_facts(),
        ]

    def _poll_list_origin(self) -> str:
        source = self._content.block("plan").get("source")
        if not source:
            return ""
        return " (NAS)" if source == "nas" else " (firmware)"

    def _update_facts(self) -> list[Fact]:
        """Nothing for a firmware that cannot be updated over the air."""
        update = self._content.block("ota")
        if not update:
            return []
        parts = [str(update.get("last") or "–")]
        if update.get("pending") is True:
            parts.append("this image not confirmed yet")
        if update.get("offered") is True:
            parts.append("new image waiting, sleep held")
        rejected = update.get("rejected")
        rolled_back = isinstance(rejected, str) and bool(rejected)
        if rolled_back:
            parts.append(f"{rejected} rolled back")
        return [Fact(SECTION, "Update", ", ".join(parts), alert=rolled_back)]

    def _settings_facts(self) -> list[Fact]:
        """Nothing for a firmware that does not take its settings from the NAS."""
        settings = self._content.block("config")
        if not settings:
            return []
        applied, stored = settings.get("applied"), settings.get("stored")
        text = f"{applied} (NAS)" if applied else "provisioning only"
        if stored and stored != applied:
            text += f", {stored} at next restart"
        return [Fact(SECTION, "Settings", text)]
