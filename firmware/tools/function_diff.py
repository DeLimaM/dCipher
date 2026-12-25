#!/usr/bin/env python3
"""What differs between two builds of the firmware, function by function, in the project's own code.

Compares the object files of the project's components (each function, its literals, its strings and each variable in a
section of its own: ESP-IDF builds with -ffunction-sections -fdata-sections), so code that only moves in the image does
not count. Code is compared as its sequence of instructions with their relocations, branches inside the function as
instruction numbers: the assembler may pad a branch target or widen an instruction without any operation changing.
Functions in IRAM are named by the function they hold (the assembler numbers .iram1.N sections in file order), and
static variables inside functions without the number GCC appends in file order (`l$1`). Variables without initial
value (.bss, no bytes in the object) are compared by size, other sections by bytes and relocations (type, symbol,
addend). ESP-IDF's own libraries are only rebuilt differently when the configuration changes: sdkconfig.h is compared
too. A component of this repository that COMPONENTS does not list stops the comparison: its code would go unseen.

Prints the sections removed, added and changed, then the configuration lines that differ; exit status 1 if any.
Usage: function_diff.py <build before> <build after> (the idf.sh build directories).
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

COMPONENTS = ("main", "tripcore", "stopstart", "livecore", "buslink", "slcan", "key")
REPOSITORY = Path(__file__).resolve().parents[2]
MEMBER = re.compile(r"^(?P<member>\S+\.obj):\s+file format")
CONTENTS = re.compile(r"^Contents of section (?P<section>\S+):$")
RELOCATIONS = re.compile(r"^RELOCATION RECORDS FOR \[(?P<section>[^\]]+)\]:$")
HEX_LINE = re.compile(r"^ [0-9a-f]+ (?P<words>(?:[0-9a-f]{2,8} ?)+)")
DISASSEMBLY = re.compile(r"^Disassembly of section (?P<section>\S+):$")
INSTRUCTION = re.compile(r"^\s+(?P<offset>[0-9a-f]+):\t(?P<text>.*)$")
RELOCATION = re.compile(r"^\t+(?P<offset>[0-9a-f]+): (?P<type>\S+)\t(?P<target>.*)$")
SELF = re.compile(r"(?P<section>\.text\.[\w.$]+|\.iram1<[^>]+>)\+0x(?P<offset>[0-9a-f]+)")
IRAM = re.compile(r"\.iram1\.(?P<n>\d+)\b")
SYMBOL = re.compile(r"^[0-9a-f]+ <(?P<name>[^>]+)>:$")
LOCAL_STATIC = re.compile(r"(?P<name>\.bss\.\w+|\.data\.\w+|\.rodata\.\w+)\$\d+")
HEADER = re.compile(r"^\s*\d+ (?P<section>\S+)\s+(?P<size>[0-9a-f]+)\s")
OPERAND_ADDRESS = re.compile(r"\b[0-9a-f]+ <[^>]*>")
# The assembler widens a narrow (.n) instruction instead of padding, a mov.n becoming `or a, b, b`: same operation.
NARROW = re.compile(r"^(?P<op>[a-z0-9.]+?)\.n\t")
WIDE_MOVE = re.compile(r"^or\t(?P<to>a\d+), (?P<from>a\d+), (?P=from)$")


def instruction(text: str) -> str:
    """One instruction with its narrow and wide encodings made alike."""
    text = NARROW.sub(r"\g<op>\t", text)
    if m := WIDE_MOVE.match(text):
        return f"mov\t{m['to']}, {m['from']}"
    return text


# Debug information records line numbers and paths: a comment moved changes it, never the code.
SKIPPED = (".debug", ".comment", ".xtensa.info", ".xt.prop", ".xt.lit", ".group", ".note")

Section = tuple[str, str]  # (object file, section)


def tool(name: str) -> str:
    """A cross tool: on PATH after ESP-IDF's export.sh, else under ~/.espressif."""
    found = shutil.which(f"xtensa-esp32s3-elf-{name}") or shutil.which(f"xtensa-esp-elf-{name}")
    if found:
        return found
    tools = sorted((Path.home() / ".espressif" / "tools" / "xtensa-esp-elf").glob(f"*/xtensa-esp-elf/bin/*-{name}"))
    if not tools:
        sys.exit(f"function_diff.py: no xtensa {name} (run ESP-IDF's export.sh)")
    return str(tools[-1])


def parse(contents: str, relocations: str) -> dict[Section, str]:
    """`objdump -s` and `objdump -r` output of an archive: bytes and relocations of each section, by object file."""
    result: dict[Section, list[str]] = {}

    def walk(listing: str, header: re.Pattern[str], kind: str) -> None:
        member = ""
        current: list[str] | None = None
        for line in listing.splitlines():
            if m := MEMBER.match(line):
                member, current = m["member"], None
            elif m := header.match(line):
                section = m["section"]
                current = None if section.startswith(SKIPPED) else result.setdefault((member, section), [])
                if current is not None:
                    current.append(kind)
            elif current is not None and kind == "bytes" and (h := HEX_LINE.match(line)):
                current.append("".join(h["words"].split()))
            elif current is not None and kind == "relocations" and line and not line.startswith("OFFSET"):
                current.append(" ".join(line.split()))

    walk(contents, CONTENTS, "bytes")
    walk(relocations, RELOCATIONS, "relocations")
    return {k: "\n".join(v) for k, v in result.items()}


def iram_names(listing: str) -> dict[tuple[str, str], str]:
    """`objdump -d` output of an archive: the function each .iram1.N section holds, by object file and N."""
    names: dict[tuple[str, str], str] = {}
    member, pending = "", ""
    for line in listing.splitlines():
        if m := MEMBER.match(line):
            member, pending = m["member"], ""
        elif m := DISASSEMBLY.match(line):
            pending = n["n"] if (n := IRAM.fullmatch(m["section"])) else ""
        elif pending and (m := SYMBOL.match(line)):
            names[(member, pending)] = m["name"]
            pending = ""
    return names


def rename(member: str, text: str, names: dict[tuple[str, str], str]) -> str:
    """.iram1.N replaced by .iram1<function> in a section name or a listing line of `member`."""

    def named(m: re.Match[str]) -> str:
        return f".iram1<{names.get((member, m['n']), m['n'])}>"

    return IRAM.sub(named, text)


def sizes(listing: str) -> dict[Section, str]:
    """`objdump -h` output of an archive: the size of each section without bytes in the object (.bss and the like)."""
    result: dict[Section, str] = {}
    member, last = "", None
    for line in listing.splitlines():
        if m := MEMBER.match(line):
            member, last = m["member"], None
        elif m := HEADER.match(line):
            last = (member, m["section"], int(m["size"], 16))
        elif last is not None and line.startswith(" " * 10):
            if "CONTENTS" not in line and not last[1].startswith(SKIPPED):
                result[(last[0], last[1])] = f"size {last[2]}"
            last = None
    return result


def code(listing: str, names: dict[tuple[str, str], str] | None = None) -> dict[Section, str]:
    """`objdump -dr` output of an archive: the instructions of each .text or .iram1 section, normalised."""
    names = names or {}
    raw: dict[Section, list[tuple[int, str]]] = {}
    member, section = "", ""
    current: list[tuple[int, str]] | None = None
    for raw_line in listing.splitlines():
        line = rename(member, raw_line, names) if ".iram1." in raw_line else raw_line
        if m := MEMBER.match(line):
            member, current = m["member"], None
        elif m := DISASSEMBLY.match(line):
            section = m["section"]
            is_code = section.startswith(".text") or (
                section.startswith(".iram1<") and not section.endswith(".literal")
            )
            current = raw.setdefault((member, section), []) if is_code else None
        elif current is None:
            continue
        elif m := RELOCATION.match(line):
            current.append((-1, f"{m['type']} {m['target']}"))
        elif (m := INSTRUCTION.match(line)) and not m["text"].startswith(".byte"):
            current.append((int(m["offset"], 16), instruction(OPERAND_ADDRESS.sub("@", m["text"]))))
    result: dict[Section, str] = {}
    for (member, section), lines in raw.items():
        index = {offset: n for n, (offset, _) in enumerate(x for x in lines if x[0] >= 0)}

        def local(r: re.Match[str], section: str = section, index: dict[int, int] = index) -> str:
            if r["section"] != section:
                return r[0]
            return f"#{index.get(int(r['offset'], 16), 'pad')}"

        result[(member, section)] = "\n".join(SELF.sub(local, text) for _, text in lines)
    return result


def built(build: Path) -> dict[str, dict[str, str]]:
    """The components of a build, by name."""
    info: dict[str, dict[str, str]] = json.loads((build / "project_description.json").read_text())[
        "build_component_info"
    ]
    return info


def unlisted(build: Path, repository: Path = REPOSITORY) -> list[str]:
    """Components of the build whose sources are in this repository and that COMPONENTS does not list."""
    info = built(build)
    return sorted(
        name
        for name, component in info.items()
        if Path(component["dir"]).resolve().is_relative_to(repository) and name not in COMPONENTS
    )


def sections(build: Path) -> dict[Section, str]:
    """Every section of the project's components in one build (none for a component the build does not have)."""
    if missing := unlisted(build):
        sys.exit(f"function_diff.py: {build}: components not compared, add them to COMPONENTS: {', '.join(missing)}")
    result: dict[Section, str] = {}
    present = built(build)
    for component in COMPONENTS:
        if component not in present:
            continue
        archive = build / "esp-idf" / component / f"lib{component}.a"
        if not archive.exists():
            sys.exit(f"function_diff.py: {archive} missing")
        objdump = tool("objdump")

        def run(*options: str, archive: Path = archive, objdump: str = objdump) -> str:
            return subprocess.run([objdump, *options, str(archive)], check=True, capture_output=True, text=True).stdout

        disassembly = run("-dr", "--no-show-raw-insn")
        names = iram_names(disassembly)
        found = parse(run("-s"), run("-r"))
        found.update(sizes(run("-h")))
        found = {(m, rename(m, s, names)): rename(m, v, names) for (m, s), v in found.items()}
        found.update(code(disassembly, names))  # code: instructions rather than bytes
        for (m, s), v in sorted(found.items()):
            key = (f"{component}/{m}", LOCAL_STATIC.sub(r"\g<name>$", s))
            text = LOCAL_STATIC.sub(r"\g<name>$", v)
            result[key] = f"{result[key]}\n{text}" if key in result else text
    return result


def config(build: Path) -> list[str]:
    return (build / "config" / "sdkconfig.h").read_text().splitlines()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    args = parser.parse_args()
    before, after = sections(args.before), sections(args.after)
    removed = sorted(before.keys() - after.keys())
    added = sorted(after.keys() - before.keys())
    changed = sorted(k for k in before.keys() & after.keys() if before[k] != after[k])
    for label, keys in (("removed", removed), ("added", added), ("changed", changed)):
        for member, section in keys:
            print(f"{label} {member} {section}")
    old, new = config(args.before), config(args.after)
    config_diff = [f"- {line}" for line in old if line not in new] + [f"+ {line}" for line in new if line not in old]
    for line in config_diff:
        print(f"sdkconfig.h {line}")
    print(
        f"{len(before)} sections before, {len(after)} after: {len(removed)} removed, {len(added)} added, "
        f"{len(changed)} changed; {len(config_diff)} configuration lines differ"
    )
    return 1 if removed or added or changed or config_diff else 0


if __name__ == "__main__":
    sys.exit(main())
