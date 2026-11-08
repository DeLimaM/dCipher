"""Enregistreur : chaque trame du bus → couche brute, réponses → couche décodée."""

from __future__ import annotations

from collections.abc import Iterable

import can

from .decoder import Decoder, Event
from .definitions import RESPONSE_IDS, Definitions
from .isotp_passive import PassiveIsoTp
from .storage import RawFrame, RawLog, SessionDb


class Recorder(can.Listener):
    def __init__(self, defs: Definitions, raw: RawLog | None, db: SessionDb, iface: str) -> None:
        self.raw = raw
        self.db = db
        self.iface = iface
        self.decoder = Decoder(defs)
        self.isotp = PassiveIsoTp(RESPONSE_IDS)
        self.frames = 0
        self.error_frames = 0

    def handle(self, frame: RawFrame) -> None:
        self.frames += 1
        if self.raw is not None:
            self.raw.write(frame)
        if frame.ext or frame.rtr:
            return
        payload = self.isotp.feed(frame.can_id, frame.data)
        if payload is not None:
            self.db.add(*self.decoder.decode(frame.ts, payload))
        self.db.add(*self.decoder.decode_broadcast(frame.ts, frame.can_id, frame.data))

    def on_message_received(self, msg: can.Message) -> None:
        if msg.is_error_frame:
            self.error_frames += 1
            self.db.add((), [Event(msg.timestamp, "error_frame", f"{msg.arbitration_id:08X}")])
            return
        self.handle(
            RawFrame(
                ts=msg.timestamp,
                iface=self.iface,
                can_id=msg.arbitration_id,
                ext=msg.is_extended_id,
                rtr=msg.is_remote_frame,
                data=bytes(msg.data),
            )
        )

    def add_events(self, events: Iterable[Event]) -> None:
        self.db.add((), events)
