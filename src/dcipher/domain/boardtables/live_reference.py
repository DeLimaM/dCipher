"""The board's decoding, in Python: the C core is tested against it."""

import math
from collections.abc import Sequence

from ..signals.decoder import Decoder
from ..signals.definitions import RESPONSE_IDS, Definitions
from ..signals.passive_iso_tp import PassiveIsoTp
from .flow import Flow
from .live_flow import LiveFlow
from .output import Output


class LiveReference:
    """The board's decoding done by the NAS's own code: frames as `FrameRecorder.handle` feeds them."""

    def __init__(self, defs: Definitions, outputs: Sequence[Output], flow: Flow | None = None) -> None:
        self.decoder = Decoder(defs)
        self.isotp = PassiveIsoTp(RESPONSE_IDS)
        self.outputs = tuple(outputs)
        self.flow = None if flow is None else LiveFlow(flow)
        self.kept: dict[tuple[int, int], float] = {}  # (output, source): last raw value the source kept

    def frame(self, ts: float, can_id: int, data: bytes) -> list[tuple[str, float]]:
        """The samples of one frame, in order."""
        found = []
        payload = self.isotp.feed(can_id, data)
        if payload is not None:
            found.extend(self.decoder.decode(ts, payload)[0])
        found.extend(self.decoder.decode_broadcast(ts, can_id, data)[0])
        samples = [(sample.signal, sample.value) for sample in found]
        if self.flow is not None:
            samples += self.flow.feed(ts, samples)
        for name, value in samples:
            for i, output in enumerate(self.outputs):
                for j, source in enumerate(output.sources):
                    if source.signal == name and source.keeps(value):
                        self.kept[i, j] = value
        return samples

    def shown(self) -> list[tuple[str, str]]:
        """The values shown now, in output order, as the board's packet lists them."""
        shown = []
        for i, output in enumerate(self.outputs):
            for j, source in enumerate(output.sources):
                value = self.kept.get((i, j), math.nan) * source.factor + source.offset
                if output.cap is not None:
                    value = min(value, output.cap)
                if math.isfinite(value):  # no value yet, or none that can be written: the next source
                    text = output.written(value)
                    if text is not None:
                        shown.append((output.key, text))
                    break
        return shown
