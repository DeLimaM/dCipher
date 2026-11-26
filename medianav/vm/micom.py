"""MICOM link of the MediaNav: frames between MicomManager.exe and the unit's microcontroller (UART1, COM2:).

Frame: 0xAA, (manager << 4) | group, command, payload length, payload, XOR of all the previous bytes. The byte 0xA6
alone acknowledges a command. Groups seen from the head unit's side: 1 command, 5 read (command = length wanted,
payload = 32-bit item number), 6 write (command = length, payload = item number then the bytes). From the MICOM:
2 notification (command 0: boot flags), 0xD read answer.

    python3 -I micom.py decode CAPTURE      frames in a capture of UART1 (the file of -serial file:...)

The responder of the `medianav` machine (micom=on) takes its items from a table given with micom-table:

    # comment
    boot 0004                   boot flags, hex, named as MicomManager.exe prints them: bit 0 factory,
                                bit 2 code, bit 4 power state
    item 1 0x08 01              manager, item number, bytes in hex ("-" for none)
"""

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

SYNC = 0xAA
ACK = 0xA6
GROUP_COMMAND = 1
GROUP_NOTIFY = 2
GROUP_READ = 5
GROUP_WRITE = 6
GROUP_READ_DATA = 0xD


@dataclass(frozen=True)
class Frame:
    """One frame: the payload excludes the header and the XOR."""

    manager: int
    group: int
    command: int
    payload: bytes = b""

    @property
    def item(self):
        """Item number of a read or write, None for other groups."""
        if self.group in (GROUP_READ, GROUP_WRITE) and len(self.payload) >= 4:
            return int.from_bytes(self.payload[:4], "little")
        return None

    def __str__(self):
        text = f"mgr={self.manager} grp={self.group:X} cmd=0x{self.command:02X}"
        if self.item is not None:
            text += f" item=0x{self.item:X}"
            data = self.payload[4:]
        else:
            data = self.payload
        return text + (f" [{data.hex(' ')}]" if data else "")


def xor(data):
    """XOR of all the bytes, the frame's check byte."""
    value = 0
    for byte in data:
        value ^= byte
    return value


def encode(frame):
    """Bytes of a frame, with its check byte."""
    if not (0 <= frame.manager <= 15 and 0 <= frame.group <= 15):
        raise ValueError("manager and group are 4-bit values")
    if len(frame.payload) > 255:
        raise ValueError("payload longer than 255 bytes")
    head = bytes([SYNC, (frame.manager << 4) | frame.group, frame.command, len(frame.payload)]) + frame.payload
    return head + bytes([xor(head)])


def decode(stream):
    """Frames, acknowledgements ("ack") and stray bytes ("junk", bytes) found in a byte stream, in order.

    A frame whose XOR does not match is reported as ("bad", frame); a frame cut by the end is ("cut", bytes)."""
    i, out = 0, []
    while i < len(stream):
        byte = stream[i]
        if byte == ACK:
            out.append(("ack", None))
            i += 1
            continue
        if byte != SYNC:
            start = i
            while i < len(stream) and stream[i] not in (SYNC, ACK):
                i += 1
            out.append(("junk", bytes(stream[start:i])))
            continue
        if i + 4 > len(stream) or i + 5 + stream[i + 3] > len(stream):
            out.append(("cut", bytes(stream[i:])))
            break
        length = stream[i + 3]
        raw = stream[i : i + 5 + length]
        frame = Frame(raw[1] >> 4, raw[1] & 0xF, raw[2], bytes(raw[4 : 4 + length]))
        out.append(("frame" if xor(raw[:-1]) == raw[-1] else "bad", frame))
        i += 5 + length
    return out


def write_table(path, items, boot_flags=0, comments=()):
    """Writes a table for micom-table: items maps (manager, number) to bytes."""
    lines = [f"# {line}" for line in comments]
    lines.append(f"boot {boot_flags:04x}")
    for (manager, number), data in sorted(items.items()):
        lines.append(f"item {manager} 0x{number:02x} {data.hex() or '-'}")
    Path(path).write_text("\n".join(lines) + "\n")


def read_table(path):
    """(items, boot flags) of a table, with the machine's rules; also refuses words after the last field, which the
    machine ignores."""
    items, boot = {}, 0
    for number, line in enumerate(Path(path).read_text().splitlines(), 1):
        words = line.split()
        if not words or words[0].startswith("#"):
            continue
        try:
            if words[0] == "boot" and len(words) == 2:
                boot = int(words[1], 16)
                if boot > 0xFFFF:
                    raise ValueError
            elif words[0] == "item" and len(words) == 4:
                manager, item = int(words[1]), int(words[2], 16)
                data = b"" if words[3] == "-" else bytes.fromhex(words[3])
                if not 0 <= manager <= 15 or len(data) > 255 or (words[3] != "-" and len(words[3]) % 2):
                    raise ValueError
                items[(manager, item)] = data
            else:
                raise ValueError
        except ValueError:
            raise ValueError(f"{path}:{number}: cannot read {line.strip()!r}") from None
    return items, boot


def main(argv=None):
    """Command line; returns the exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="action", required=True)
    dec = sub.add_parser("decode", help="list the frames of a UART capture")
    dec.add_argument("capture", type=Path)
    args = parser.parse_args(argv)
    for kind, value in decode(args.capture.read_bytes()):
        if kind == "frame":
            print(value)
        elif kind == "bad":
            print(f"bad XOR: {value}")
        elif kind == "ack":
            print("ack")
        else:
            print(f"{kind}: {value.hex(' ')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
