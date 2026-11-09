"""Où commencent et finissent les trajets : seule règle du projet, appliquée sur le NAS, en temps absolu.

La carte n'en sait rien : elle transmet des captures. Un trajet commence au premier régime moteur vu et finit quand
le moteur est resté coupé assez longtemps, que la coupure soit visible dans les trames ou que les données manquent.
Une coupure de courant n'est donc pas une fin de trajet : la capture suivante le continue si elle arrive à temps.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import NamedTuple

RPM_CAN_ID = 0x186  # trame diffusée, gardée à 10 Hz par la carte
RPM_RUNNING = 300.0
CUT_AFTER_S = 120.0  # régime nul 2 min : trajet fini (le start/stop coupe moins longtemps)
TAIL_S = 5.0  # gardé après le dernier régime vu : la coupure du moteur reste visible
BACKWARDS_S = 1.0  # temps qui recule plus que ça : captures mal datées, on ne les recolle pas


class Cut(NamedTuple):
    started: bool  # sinon : fin
    ts: float


@dataclass
class TripCutter:
    in_trip: bool = False
    last_engine: float = 0.0
    last_ts: float = 0.0

    def stop(self) -> Cut | None:
        """Plus de données à attendre, ou captures impossibles à recoller : le trajet ouvert s'arrête là."""
        if not self.in_trip:
            return None
        self.in_trip = False
        return Cut(False, self.last_engine)

    def feed(self, ts: float, can_id: int, data: bytes) -> list[Cut]:
        cuts = []
        if self.in_trip and (ts - self.last_engine >= CUT_AFTER_S or ts < self.last_ts - BACKWARDS_S):
            ended = self.stop()
            assert ended is not None
            cuts.append(ended)
        self.last_ts = ts
        if can_id == RPM_CAN_ID and len(data) >= 2 and int.from_bytes(data[:2], "big") / 8 >= RPM_RUNNING:
            if not self.in_trip:
                self.in_trip = True
                cuts.append(Cut(True, ts))
            self.last_engine = ts
        return cuts
