"""A message received in part."""

from dataclasses import dataclass, field


@dataclass
class PartialMessage:
    """An ISO-TP message whose last frames have not arrived yet."""

    total: int  # bytes of the whole message
    next_sequence: int  # number expected in the next frame
    content: bytearray = field(default_factory=bytearray)
