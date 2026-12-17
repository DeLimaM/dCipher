"""Recorder attached to the bus: every frame received by python-can goes to `FrameRecorder`."""

from __future__ import annotations

import can

from ..domain.signals.event import Event
from ..infrastructure.sessions.frame_recorder import FrameRecorder
from ..infrastructure.sessions.raw_frame import RawFrame


class Recorder(FrameRecorder, can.Listener):
    """FrameRecorder fed by python-can."""

    def on_message_received(self, msg: can.Message) -> None:
        """Records one frame received by python-can; an error frame becomes an event."""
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
