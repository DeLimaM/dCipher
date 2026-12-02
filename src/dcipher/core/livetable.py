"""The board's live decoding table, drawn from definitions.yaml (format in firmware/components/livecore/livecore.h).

The table lets the board decode the bus for the MediaNav dashboard with the NAS decoder's meaning (`decoder.py`): it
holds the signals needed and their formulas in postfix form, and the values shown with their sources. A source works
as a source of the NAS catalogue (`viewer/measures.py`): factor then offset, `valid` and `skip` raw values, a cap on
the output. `LiveReference` is the same decoding in Python, built on `Decoder`: the C core is tested against it.
"""

from __future__ import annotations

import ast
import hashlib
import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from .decoder import Decoder
from .definitions import RESPONSE_IDS, Broadcast, Definitions, Derived, Signal
from .isotp_passive import PassiveIsoTp

TEXT_FORMAT = "dcipher-decode 1"
# Limits of the board's table (livecore.h): a table it would refuse is never served.
MAX_SIGNALS = 160  # LIVE_MAX_SIGNALS
MAX_TOKENS = 2048  # LIVE_MAX_TOKENS
MAX_CONSTS = 384  # LIVE_MAX_CONSTS
MAX_OUTPUTS = 32  # LIVE_MAX_OUTPUTS
MAX_SOURCES = 4  # LIVE_MAX_SOURCES
MAX_TRIGGERS = 4  # LIVE_MAX_TRIGGERS
MAX_FILTER = 8  # LIVE_MAX_FILTER
MAX_STACK = 16  # LIVE_MAX_STACK
NAME_SIZE = 24  # LIVE_NAME_SIZE, terminating NUL included
KEY_SIZE = 16  # LIVE_KEY_SIZE
VALUE_CHARS = 11  # LIVE_VALUE_CHARS
MAX_DIGITS = 6
MAX_EXACT_INT = 2**53  # integers the board keeps exact in a double

_BINARY = {
    ast.Add: "+",
    ast.Sub: "-",
    ast.Mult: "*",
    ast.Div: "/",
    ast.FloorDiv: "//",
    ast.Mod: "%",
    ast.BitAnd: "&",
    ast.BitOr: "|",
    ast.BitXor: "^",
    ast.LShift: "<<",
    ast.RShift: ">>",
}
_LETTERS = "ABCDEFGH"


class LiveTableError(ValueError):
    """Table the board must not receive."""


@dataclass(frozen=True)
class Source:
    """A signal that gives a shown value: raw value * factor + offset. `valid`: the only raw values kept, all when
    empty; `skip`: raw values dropped. A dropped value counts as not received: the source keeps the previous one."""

    signal: str
    factor: float = 1.0
    offset: float = 0.0
    valid: tuple[float, ...] = ()
    skip: tuple[float, ...] = ()

    def keeps(self, raw: float) -> bool:
        """Whether the source keeps this raw value."""
        return (not self.valid or raw in self.valid) and raw not in self.skip


@dataclass(frozen=True)
class Output:
    """A value shown on the dashboard: its key, decimals, its sources in order, and a ceiling (None: none)."""

    key: str
    digits: int
    sources: tuple[Source, ...]
    cap: float | None = None


def _number(value: object) -> str:
    """A constant as Python wrote it: an int without a dot, a float by its repr (read back exactly by strtod)."""
    if isinstance(value, int) and not isinstance(value, bool):
        if abs(value) >= MAX_EXACT_INT:
            raise LiveTableError(f"constant {value} (not exact in a double)")
        return str(value)
    if not isinstance(value, float) or not math.isfinite(value):
        raise LiveTableError(f"constant {value!r}")
    return repr(value)


def rpn(text: str, index: dict[str, int] | None) -> list[str]:
    """Postfix tokens of a formula. `index`: signal names to table positions (derived signals); None: data bytes."""
    out: list[str] = []

    def walk(node: ast.AST) -> None:
        if isinstance(node, ast.Constant):
            out.append(_number(node.value))
        elif isinstance(node, ast.Name):
            if index is None:
                if node.id not in _LETTERS:
                    raise LiveTableError(f"variable {node.id} in {text!r}")
                out.append(node.id)
            else:
                if node.id not in index:
                    raise LiveTableError(f"signal {node.id} missing from the table, in {text!r}")
                out.append(f"#{index[node.id]}")
        elif isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
            walk(node.left)
            walk(node.right)
            out.append(_BINARY[type(node.op)])
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub | ast.UAdd):
            walk(node.operand)
            if isinstance(node.op, ast.USub):
                out.append("neg")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            for arg in node.args:
                walk(arg)
            name = node.func.id
            if name == "abs" and len(node.args) == 1:
                out.append("abs")
            elif name in ("min", "max") and 2 <= len(node.args) <= 9:
                out.append(f"{name}{len(node.args)}")
            else:
                raise LiveTableError(f"{name}() with {len(node.args)} arguments in {text!r}")
        else:
            raise LiveTableError(f"{type(node).__name__} not handled by the board, in {text!r}")

    walk(ast.parse(text, mode="eval").body)
    _check_stack(out, text)
    return out


def _check_stack(tokens: Sequence[str], text: str) -> None:
    depth = 0
    for tok in tokens:
        if tok in ("neg", "abs"):
            continue
        if tok in _BINARY.values():
            depth -= 1
        elif tok[:3] in ("min", "max"):
            depth -= int(tok[3]) - 1
        else:
            depth += 1
        if depth > MAX_STACK:
            raise LiveTableError(f"more than {MAX_STACK} values on the stack for {text!r}")


def _needed(defs: Definitions, outputs: Sequence[Output]) -> set[str]:
    """Every signal the outputs depend on: their sources, and the inputs and triggers of derived ones."""
    derived = {d.name: d for d in defs.derived}
    known = {s.name for s in defs.all_entries()}
    todo = [src.signal for o in outputs for src in o.sources]
    seen: set[str] = set()
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        if name not in known:
            raise LiveTableError(f"unknown signal {name}")
        seen.add(name)
        if name in derived:
            todo.extend(derived[name].formula.names | derived[name].triggers)
    return seen


def live_table(defs: Definitions, outputs: Sequence[Output]) -> dict[str, Any]:
    """The table, as JSON. `etag`: hash of the rest, so that the board only takes it again when it changes."""
    if not 1 <= len(outputs) <= MAX_OUTPUTS:
        raise LiveTableError(f"{len(outputs)} outputs (1..{MAX_OUTPUTS})")
    needed = _needed(defs, outputs)
    entries: list[Signal | Broadcast | Derived] = [
        *(s for s in defs.signals if s.name in needed),
        *(b for b in defs.broadcast if b.name in needed),
        *(d for d in defs.derived if d.name in needed),
    ]
    if len(entries) > MAX_SIGNALS:
        raise LiveTableError(f"{len(entries)} signals (> {MAX_SIGNALS})")
    index = {e.name: i for i, e in enumerate(entries)}
    signals: list[dict[str, Any]] = []
    for e in entries:
        if len(e.name.encode()) >= NAME_SIZE or not e.name.isidentifier():
            raise LiveTableError(f"signal name {e.name!r}")
        if isinstance(e, Derived):
            triggers = sorted(index[t] for t in e.triggers)
            if len(triggers) > MAX_TRIGGERS:
                raise LiveTableError(f"{e.name}: {len(triggers)} triggers (> {MAX_TRIGGERS})")
            signals.append({"kind": "der", "name": e.name, "triggers": triggers, "rpn": rpn(e.formula.text, index)})
            continue
        tokens = rpn(e.formula.text, None)  # bytes within e.nbytes: checked by definitions.py
        if isinstance(e, Signal):
            polled = {"service": e.service, "ident": e.ident, "bytes": e.nbytes}
            signals.append({"kind": "sig", "name": e.name, **polled, "rpn": tokens})
        else:
            signals.append(
                {
                    "kind": "bc",
                    "name": e.name,
                    "can_id": e.can_id,
                    "bytes": e.nbytes,
                    "min_period": float(e.min_period),
                    "rpn": tokens,
                }
            )
    outs = []
    for o in outputs:
        if len(o.key.encode()) >= KEY_SIZE or not o.key.isidentifier():
            raise LiveTableError(f"key {o.key!r}")
        if not 0 <= o.digits <= MAX_DIGITS or not 1 <= len(o.sources) <= MAX_SOURCES:
            raise LiveTableError(f"{o.key}: {o.digits} digits, {len(o.sources)} sources")
        if any(len(src.valid) > MAX_FILTER or len(src.skip) > MAX_FILTER for src in o.sources):
            raise LiveTableError(f"{o.key}: more than {MAX_FILTER} valid or skipped values")
        sources = [
            {
                "signal": index[src.signal],
                "factor": src.factor,
                "offset": src.offset,
                "valid": list(src.valid),
                "skip": list(src.skip),
            }
            for src in o.sources
        ]
        numbers = [v for src in o.sources for v in (src.factor, src.offset, *src.valid, *src.skip)]
        for value in (*numbers, *([] if o.cap is None else [o.cap])):
            _number(value)  # one the text can carry exactly, or LiveTableError
        outs.append({"key": o.key, "digits": o.digits, "cap": o.cap, "sources": sources})
    ntokens = sum(len(s["rpn"]) for s in signals)
    nconsts = sum(1 for s in signals for tok in s["rpn"] if tok[0].isdigit())
    if ntokens > MAX_TOKENS or nconsts > MAX_CONSTS:
        raise LiveTableError(f"{ntokens} tokens, {nconsts} constants (limits {MAX_TOKENS}, {MAX_CONSTS})")
    table: dict[str, Any] = {"version": defs.version, "signals": signals, "outputs": outs}
    canonical = json.dumps(table, sort_keys=True, separators=(",", ":")).encode()
    table["etag"] = hashlib.sha256(canonical).hexdigest()[:16]
    return table


def live_table_text(table: dict[str, Any]) -> str:
    """The same table in the text format read by the board (`live_table_parse`)."""
    lines = [TEXT_FORMAT, f"etag {table['etag']}", f"version {table['version']}", f"signals {len(table['signals'])}"]
    for s in table["signals"]:
        formula = " ".join(s["rpn"])
        if s["kind"] == "sig":
            width = 4 if s["service"] == 0x22 else 2
            lines.append(f"sig {s['name']} {s['service']:02X} {s['ident']:0{width}X} {s['bytes']} {formula}")
        elif s["kind"] == "bc":
            lines.append(f"bc {s['name']} {s['can_id']:03X} {s['bytes']} {s['min_period']!r} {formula}")
        else:
            trig = " ".join(str(t) for t in s["triggers"])
            lines.append(f"der {s['name']} {len(s['triggers'])} {trig} {formula}")
    for o in table["outputs"]:
        cap = "-" if o["cap"] is None else _number(o["cap"])
        words = [o["key"], str(o["digits"]), cap, str(len(o["sources"]))]
        for src in o["sources"]:
            words += [str(src["signal"]), _number(src["factor"]), _number(src["offset"])]
            words += [str(len(src["valid"])), *map(_number, src["valid"])]
            words += [str(len(src["skip"])), *map(_number, src["skip"])]
        lines.append("out " + " ".join(words))
    lines.append(f"end {len(table['outputs'])}")
    return "\n".join(lines) + "\n"


def format_value(value: float, digits: int) -> str | None:
    """A shown value as the board writes it: `digits` decimals, "-0" written "0", None when it does not fit."""
    text = f"{value:.{digits}f}"
    if text.startswith("-") and set(text[1:]) <= {"0", "."}:
        text = text[1:]
    return text if len(text) <= VALUE_CHARS else None


class LiveReference:
    """The board's decoding done by the NAS's own code: frames as `FrameRecorder.handle` feeds them."""

    def __init__(self, defs: Definitions, outputs: Sequence[Output]) -> None:
        self.decoder = Decoder(defs)
        self.isotp = PassiveIsoTp(RESPONSE_IDS)
        self.outputs = tuple(outputs)
        self.kept: dict[tuple[int, int], float] = {}  # (output, source): last raw value the source kept

    def frame(self, ts: float, can_id: int, data: bytes) -> list[tuple[str, float]]:
        """The samples of one frame, in order."""
        samples = []
        payload = self.isotp.feed(can_id, data)
        if payload is not None:
            samples.extend(self.decoder.decode(ts, payload)[0])
        samples.extend(self.decoder.decode_broadcast(ts, can_id, data)[0])
        for s in samples:
            for i, o in enumerate(self.outputs):
                for j, src in enumerate(o.sources):
                    if src.signal == s.signal and src.keeps(s.value):
                        self.kept[i, j] = s.value
        return [(s.signal, s.value) for s in samples]

    def shown(self) -> list[tuple[str, str]]:
        """The values shown now, in output order, as the board's packet lists them."""
        out = []
        for i, o in enumerate(self.outputs):
            for j, src in enumerate(o.sources):
                value = self.kept.get((i, j), math.nan) * src.factor + src.offset
                if o.cap is not None:
                    value = min(value, o.cap)
                if math.isfinite(value):  # no value yet, or none that can be written: the next source
                    text = format_value(value, o.digits)
                    if text is not None:
                        out.append((o.key, text))
                    break
        return out
