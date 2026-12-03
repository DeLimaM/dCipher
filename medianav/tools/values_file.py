"""Values file of the MediaNav dashboard (format in src/values.h): records written in place, for Wine and the VM.

    python3 -I tools/values_file.py write FILE [--seq N] [key=value ...]
    python3 -I tools/values_file.py feed FILE [--rate 10] [--seconds 60] [--offset BYTES]

    python3 -I tools/values_file.py find KEY_IMAGE

`write` writes one record. `feed` rewrites a demo record at the given rate, in place (same bytes, same sectors),
into a plain file or, with --offset, into a disk image at that byte offset: the file's data in the USB key image of
the VM. `find` prints the offset of the record already written in an image.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import time
from pathlib import Path

VALUES_H = Path(__file__).resolve().parents[1] / "src" / "values.h"
STATUSES = {"STATUS_OK": "", "STATUS_UNVERIFIED": "unverified", "STATUS_UNSEEN": "unseen"}
VALUE_CHARS = 11
SIZE = 1024


def value_list(header: Path = VALUES_H) -> list[tuple[str, str, str, str]]:
    """(key, label, unit, status) of each value, in the order of VALUE_LIST; status '' when STATUS_OK."""
    text = header.read_text(encoding="utf-8")
    entries = re.findall(r'X\(\w+, "([a-z0-9_]+)", L"([^"]*)", L"([^"]*)", (STATUS_\w+)\)', text)
    unescape = lambda s: re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m[1], 16)), s)  # noqa: E731
    return [(key, unescape(label), unescape(unit), STATUSES[status]) for key, label, unit, status in entries]


def constants(header: Path = VALUES_H) -> dict[str, int]:
    text = header.read_text(encoding="utf-8")
    return {name: int(value) for name, value in re.findall(r"#define (VALUES_SIZE|VALUE_CHARS) (\d+)", text)}


KEYS = [entry[0] for entry in value_list()]


def encode(seq: int, values: dict[str, str]) -> bytes:
    """One record: header, a line per value in VALUE_LIST order, END line with the sum, padding."""
    if not 1 <= seq <= 0xFFFFFFFF:
        raise ValueError(f"sequence {seq} out of 1..4294967295")
    lines = [f"DCV1 {seq}\n"]
    for key in KEYS:
        if key not in values:
            continue
        value = values[key]
        if not 1 <= len(value) <= VALUE_CHARS or not all("!" <= c <= "~" for c in value):
            raise ValueError(f"{key}: value {value!r} is not 1 to {VALUE_CHARS} printable characters")
        lines.append(f"{key} {value}\n")
    unknown = set(values) - set(KEYS)
    if unknown:
        raise ValueError(f"unknown keys: {sorted(unknown)}")
    body = "".join(lines).encode("ascii")
    record = body + f"END {seq} {sum(body) & 0xFFFF:04x}\n".encode("ascii")
    if len(record) > SIZE:
        raise ValueError(f"record of {len(record)} bytes, more than {SIZE}")
    return record + b"\n" * (SIZE - len(record))


def decode(record: bytes) -> tuple[int, dict[str, str]]:
    """Sequence and values of a record written by encode (strict: raises ValueError otherwise)."""
    text = record[:SIZE].decode("ascii")
    match = re.match(r"DCV1 (\d+)\n((?:\S+ \S+\n)*)END (\d+) ([0-9a-f]{4})\n", text)
    if not match or match[1] != match[3] or int(match[4], 16) != sum(record[: match.start(3) - 4]) & 0xFFFF:
        raise ValueError("not a whole record")
    return int(match[1]), dict(line.split(" ") for line in match[2].splitlines())


def demo(step: int, rate: int) -> dict[str, str]:
    """A drive of 60 s that repeats: speed up to 90 km/h and back; integer arithmetic, values as the car gives."""
    t = step * 1000 // rate  # ms
    phase = t % 60000
    speed = phase * 90 // 20000 if phase < 20000 else 90 if phase < 40000 else (60000 - phase) * 90 // 20000
    boost = speed * 10 // 9 if phase < 20000 else 15  # hundredths of a bar
    fuel = 0 if phase >= 40000 else 95 - speed // 2 if phase < 20000 else 48  # tenths of L/100km
    trip_m = t * 25 // 1000  # about 90 km/h on average
    flow = fuel * speed // 100  # tenths of L/h
    return {
        "fuel_l100": f"{fuel // 10}.{fuel % 10}",
        "boost_rel_bar": f"{boost // 100}.{boost % 100:02d}",
        "boost_sp_rel_bar": f"{(boost + 5) // 100}.{(boost + 5) % 100:02d}",
        "power_kw": str(0 if phase >= 40000 else speed * 2 // 3),
        "torque_can": str(-30 if phase >= 40000 else 60 + speed * 2),
        "fuel_inj_lh": "0.0" if phase >= 40000 else "0.8" if speed == 0 else f"{flow // 10}.{flow % 10}",
        "coolant_can": str(min(40 + t // 2000, 88)),
        "speed_can": str(speed),
        "intake_temp": "24",
        "rail_kpa": str(300 + speed * 8),
        "battery": f"14.{1 + step % 2}",
        "soot_g": "12.4",
        "regen_ok": "57",
        "dpf_warning": "0",
        "trip_km": f"{trip_m // 1000}.{trip_m % 1000 // 100}",
        "trip_l100": "5.6",
        "trip_avg_speed": "54",
        "trip_fuel_l": f"{trip_m * 56 // 1000000}.{trip_m * 56 // 100000 % 10}",
        "fuel_level_l": "31",
        "oil_drain_km": "8350",
        "lat_g": "0.02",
        "long_g": "0.11" if phase < 20000 else "0.00" if phase < 40000 else "-0.11",
        "yaw_rate": "0.4",
        "brake_pressure": "0" if phase < 40000 else "312",
        "steering_angle": "-3",
        "link_fps": str(1480 + step % 7),
        "link_age_ms": str(20 + step % 30),
        "link_drops": "0",
    }


def write_in_place(path: Path, record: bytes, offset: int = 0) -> None:
    """Rewrites the record at that offset with one write, without changing the file's size."""
    with open(path, "r+b" if path.exists() else "w+b") as file:
        file.seek(offset)
        file.write(record)
        file.flush()
        os.fsync(file.fileno())


def find(image: Path) -> int:
    """Byte offset of the first record in a disk image (it starts on a sector)."""
    data = image.read_bytes()
    for offset in range(0, len(data), 512):
        if data[offset : offset + 5] == b"DCV1 ":
            return offset
    raise ValueError(f"no record in {image}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("write")
    one.add_argument("file", type=Path)
    one.add_argument("--seq", type=int, default=1)
    one.add_argument("--offset", type=int, default=0)
    one.add_argument("values", nargs="*", help="key=value; default: the demo's first record")
    feed = commands.add_parser("feed")
    feed.add_argument("file", type=Path)
    feed.add_argument("--rate", type=int, default=10)
    feed.add_argument("--seconds", type=float, default=60)
    feed.add_argument("--offset", type=int, default=0)
    locate = commands.add_parser("find")
    locate.add_argument("image", type=Path)
    args = parser.parse_args(argv)
    if args.command == "find":
        print(find(args.image))
        return 0
    if args.command == "write":
        values = dict(item.split("=", 1) for item in args.values) if args.values else demo(0, 10)
        write_in_place(args.file, encode(args.seq, values), args.offset)
        return 0
    start = time.monotonic()
    step = 0
    while time.monotonic() - start < args.seconds:
        write_in_place(args.file, encode(step + 1, demo(step, args.rate)), args.offset)
        step += 1
        time.sleep(max(0.0, start + step / args.rate - time.monotonic()))
    print(f"{step} records")
    return 0


if __name__ == "__main__":
    sys.exit(main())
