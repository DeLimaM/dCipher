"""Section "Board" of the board's details."""

import dataclasses
from typing import Any

from ....domain.board.board_status import BoardStatus
from .fact import Fact

SECTION = "Board"
CPU_TIP = "CPU: core 0 / core 1; peak: busiest second"
RESTARTS = {  # `reset` of the status: text, fault or not
    "sleep": ("wake-up, battery voltage", False),
    "sleep_bus": ("wake-up, CAN bus", False),
    "sleep_scheduled": ("wake-up, scheduled", False),
    "poweron": ("power on", False),
    "sw": ("software restart", False),
    "settings": ("restart to apply the NAS settings", False),
    "host_left": ("restart after the computer left the bridge", False),
    "update": ("restart on a firmware update", False),
    "brownout": ("supply voltage drop (brownout)", True),
    "pwr_glitch": ("power glitch", True),
    "panic": ("crash", True),
    "int_wdt": ("crash (interrupt watchdog)", True),
    "task_wdt": ("crash (task watchdog)", True),
    "wdt": ("crash (watchdog)", True),
    "cpu_lockup": ("crash (CPU lockup)", True),
}


class BoardFacts:
    """The health of the board itself: memory, processor, last restart, last error."""

    def __init__(self, status: BoardStatus) -> None:
        self._content = status.content

    def facts(self) -> list[Fact]:
        """The lines of the section."""
        return [
            *self._memory_facts(),
            *self._processor_facts(),
            *self._restart_facts(),
            Fact(SECTION, "Last error", str(self._content.get("last_error") or "none")),
        ]

    def _memory_facts(self) -> list[Fact]:
        """Nothing for a firmware that does not report its memory."""
        heap = self._content.block("heap")
        if "internal_free" not in heap:
            return []
        refused = heap.count("refused")
        return [
            Fact(SECTION, "RAM free", f"{heap.count('internal_free') // 1024} KiB"),
            Fact(SECTION, "RAM free, lowest", f"{heap.count('internal_min') // 1024} KiB"),
            *([Fact(SECTION, "Allocations refused", str(refused), alert=True)] if refused else []),
        ]

    def _processor_facts(self) -> list[Fact]:
        """Nothing for a firmware that does not report its load."""
        facts = []
        for phase in ("capture", "link"):
            if load := self._content.block("cpu").block(phase):
                mean, peak = self._per_core(load.get("load_permille")), self._per_core(load.get("peak_permille"))
                facts += [
                    Fact(SECTION, f"CPU {phase}, mean", mean),
                    Fact(SECTION, f"CPU {phase}, peak", peak),
                ]
        if facts:
            facts[-1] = dataclasses.replace(facts[-1], tip=CPU_TIP)
        return facts

    @staticmethod
    def _per_core(permille: Any) -> str:
        """`[core 0, core 1]` in thousandths, as "12 / 3 %"."""
        if not (isinstance(permille, list) and len(permille) == 2 and all(type(load) is int for load in permille)):
            return "–"
        return f"{permille[0] / 10:.0f} / {permille[1] / 10:.0f} %"

    def _restart_facts(self) -> list[Fact]:
        cause = self._content.get("reset")
        if not isinstance(cause, str):
            return [Fact(SECTION, "Last restart", "–")]
        text, fault = RESTARTS.get(cause, (cause, False))
        crash = self._content.block("crash")
        reason, backtrace = crash.get("reason"), crash.get("backtrace")
        if isinstance(reason, str) and reason:
            text += f": {reason}"
        facts = [Fact(SECTION, "Last restart", text, alert=fault)]
        if isinstance(backtrace, list) and backtrace:
            facts.append(Fact(SECTION, "Crash backtrace", " ".join(str(address) for address in backtrace)))
        return facts
