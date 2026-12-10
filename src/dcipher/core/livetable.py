"""The board's live decoding table, drawn from definitions.yaml (format in firmware/components/livecore/livecore.h).

The table lets the board decode the bus for the MediaNav dashboard with the NAS decoder's meaning (`decoder.py`): it
holds the signals needed and their formulas in postfix form, and the values shown with their sources. A source works
as a source of the NAS catalogue (`viewer/measures.py`): factor then offset, `valid` and `skip` raw values, a cap on
the output. A counter flow (`Flow`) turns a counter into a rate and the rate into a quantity per distance, as the NAS
dashboard does (`viewer/timeseries.py`) but live: from what has been received so far. `LiveReference` is the same
decoding in Python, built on `Decoder`: the C core is tested against it.
"""

from __future__ import annotations

import ast
import hashlib
import json
import math
from collections import deque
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
MAX_OUTPUTS = 28  # LIVE_MAX_OUTPUTS
MAX_SOURCES = 4  # LIVE_MAX_SOURCES
MAX_TRIGGERS = 4  # LIVE_MAX_TRIGGERS
MAX_FILTER = 8  # LIVE_MAX_FILTER
MAX_STACK = 16  # LIVE_MAX_STACK
NAME_SIZE = 24  # LIVE_NAME_SIZE, terminating NUL included
KEY_SIZE = 20  # LIVE_KEY_SIZE
VALUE_CHARS = 11  # LIVE_VALUE_CHARS
MAX_DIGITS = 6
MAX_EXACT_INT = 2**53  # integers the board keeps exact in a double
FLOW_RING = 64  # LIVE_FLOW_RING: counter steps and speed samples a flow keeps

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


@dataclass(frozen=True)
class Flow:
    """A counter made into a rate, and the rate into a quantity per distance, from what was received so far.

    `rate`: the counter's steps (modulo `modulo`, a step above `max_step` is a reset, left out) over the last `window`
    seconds, divided by the span covered (`window`, shorter after a start or a pause), given once the span reaches
    `min_span` and at most every `emit_every` seconds. No change for more than `gap` seconds: the rate is 0 at once,
    and the next change starts a new span, as if `restart` seconds old. `per`: rate * factor * scale over the mean of
    the speed samples of the same span, no value (NaN) below `min_speed`."""

    rate: str
    per: str
    counter: str
    speed: str
    modulo: int
    max_step: int
    window: float
    min_span: float
    emit_every: float
    gap: float
    restart: float
    factor: float
    scale: float
    min_speed: float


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


def _inputs(defs: Definitions, flow: Flow | None) -> dict[str, frozenset[str]]:
    """The signals each computed one reads: derived signals, and the flow's rate and quantity."""
    inputs = {d.name: d.formula.names | d.triggers for d in defs.derived}
    if flow is not None:
        inputs[flow.rate] = frozenset({flow.counter})
        inputs[flow.per] = frozenset({flow.rate, flow.speed})
    return inputs


def needed(defs: Definitions, signals: Sequence[str], flow: Flow | None = None) -> set[str]:
    """Every signal these depend on: themselves, and the inputs of the computed ones, recursively."""
    inputs = _inputs(defs, flow)
    known = {s.name for s in defs.all_entries()} | set(inputs)
    todo = list(signals)
    seen: set[str] = set()
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        if name not in known:
            raise LiveTableError(f"unknown signal {name}")
        seen.add(name)
        todo.extend(inputs.get(name, ()))
    return seen


def _flow_entries(flow: Flow, defs: Definitions, index: dict[str, int]) -> list[dict[str, Any]]:
    """The flow's two table entries, once its inputs have their places."""
    speed = next((b for b in defs.broadcast if b.name == flow.speed), None)
    if speed is None or flow.counter not in {b.name for b in defs.broadcast}:
        raise LiveTableError(f"flow {flow.rate}: counter and speed must be broadcast signals")
    if speed.min_period <= 0 or flow.window / speed.min_period + 1 > FLOW_RING:
        raise LiveTableError(f"flow {flow.per}: {flow.speed} can give more than {FLOW_RING} samples per window")
    rate = {
        "kind": "rate",
        "name": flow.rate,
        "counter": index[flow.counter],
        **{k: getattr(flow, k) for k in ("modulo", "max_step")},
        **{k: float(getattr(flow, k)) for k in ("window", "min_span", "emit_every", "gap", "restart")},
    }
    per = {
        "kind": "per",
        "name": flow.per,
        "rate": index[flow.rate],
        "speed": index[flow.speed],
        **{k: float(getattr(flow, k)) for k in ("factor", "scale", "min_speed")},
    }
    for value in (*(rate[k] for k in ("modulo", "max_step", "window")), *(per[k] for k in ("factor", "scale"))):
        _number(value)
    if not (flow.modulo > 0 and 0 <= flow.max_step < flow.modulo and flow.window > 0 and flow.gap > 0):
        raise LiveTableError(f"flow {flow.rate}: modulo, max_step, window or gap out of range")
    return [rate, per]


def live_table(defs: Definitions, outputs: Sequence[Output], flow: Flow | None = None) -> dict[str, Any]:
    """The table, as JSON. `etag`: hash of the rest, so that the board only takes it again when it changes. The flow's
    entries come last, and only when some output reads them."""
    if not 1 <= len(outputs) <= MAX_OUTPUTS:
        raise LiveTableError(f"{len(outputs)} outputs (1..{MAX_OUTPUTS})")
    used = needed(defs, [src.signal for o in outputs for src in o.sources], flow)
    entries: list[Signal | Broadcast | Derived] = [
        *(s for s in defs.signals if s.name in used),
        *(b for b in defs.broadcast if b.name in used),
        *(d for d in defs.derived if d.name in used),
    ]
    with_flow = flow is not None and bool({flow.rate, flow.per} & used)
    if len(entries) + 2 * with_flow > MAX_SIGNALS:
        raise LiveTableError(f"{len(entries) + 2 * with_flow} signals (> {MAX_SIGNALS})")
    names = [e.name for e in entries] + ([flow.rate, flow.per] if flow is not None and with_flow else [])
    index = {name: i for i, name in enumerate(names)}
    signals: list[dict[str, Any]] = []
    for name in names[len(entries) :]:
        if len(name.encode()) >= NAME_SIZE or not name.isidentifier():
            raise LiveTableError(f"signal name {name!r}")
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
    if flow is not None and with_flow:
        signals.extend(_flow_entries(flow, defs, index))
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
    ntokens = sum(len(s.get("rpn", ())) for s in signals)
    nconsts = sum(1 for s in signals for tok in s.get("rpn", ()) if tok[0].isdigit())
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
        formula = " ".join(s.get("rpn", ()))
        if s["kind"] == "rate":
            numbers = (s[k] for k in ("window", "min_span", "emit_every", "gap", "restart"))
            words = [str(s["counter"]), str(s["modulo"]), str(s["max_step"]), *map(_number, numbers)]
            lines.append(f"rate {s['name']} " + " ".join(words))
        elif s["kind"] == "per":
            numbers = (s[k] for k in ("factor", "scale", "min_speed"))
            lines.append(f"per {s['name']} {s['rate']} {s['speed']} " + " ".join(map(_number, numbers)))
        elif s["kind"] == "sig":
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


class LiveFlow:
    """A `Flow` fed with samples in time order: what the board computes (livecore.c)."""

    def __init__(self, flow: Flow) -> None:
        self.flow = flow
        self._previous: tuple[float, float] | None = None
        self._since = 0.0
        self._last_emit: float | None = None
        self._in_gap = False
        self._steps: deque[tuple[float, float]] = deque(maxlen=FLOW_RING)
        self._speeds: deque[tuple[float, float]] = deque(maxlen=FLOW_RING)

    def feed(self, ts: float, samples: Sequence[tuple[str, float]]) -> list[tuple[str, float]]:
        """The flow's samples after those of one frame at `ts`; NaN: the quantity per distance has no value."""
        out: list[tuple[str, float]] = []
        f = self.flow
        for name, value in samples:
            if name == f.speed:
                self._speeds.append((ts, value))
                while ts - self._speeds[0][0] > f.window:
                    self._speeds.popleft()
            elif name == f.counter:
                out += self._count(ts, value)
        if self._previous is not None and not self._in_gap and ts - self._previous[0] > f.gap:
            self._in_gap = True
            out += [(f.rate, 0.0), (f.per, self._per(0.0, ts, f.window))]
        return out

    def _count(self, ts: float, value: float) -> list[tuple[str, float]]:
        f = self.flow
        if self._previous is None:
            self._previous = (ts, value)
            self._since = ts
            return []
        last_ts, last_value = self._previous
        self._previous = (ts, value)
        self._in_gap = False
        if ts - last_ts > f.gap:
            self._steps.clear()
            self._since = ts - f.restart
        step = (value - last_value) % f.modulo
        if step <= f.max_step:
            self._steps.append((ts, step))
        while self._steps and ts - self._steps[0][0] >= f.window:
            self._steps.popleft()
        span = min(f.window, ts - self._since)
        if span < f.min_span or (self._last_emit is not None and ts - self._last_emit < f.emit_every):
            return []
        self._last_emit = ts
        rate = sum(s for _, s in self._steps) / span
        return [(f.rate, rate), (f.per, self._per(rate, ts, span))]

    def _per(self, rate: float, ts: float, span: float) -> float:
        speeds = [v for t, v in self._speeds if t >= ts - span]
        mean = sum(speeds) / len(speeds) if speeds else math.nan
        return rate * self.flow.factor * self.flow.scale / mean if mean >= self.flow.min_speed else math.nan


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
        samples = [(s.signal, s.value) for s in found]
        if self.flow is not None:
            samples += self.flow.feed(ts, samples)
        for name, value in samples:
            for i, o in enumerate(self.outputs):
                for j, src in enumerate(o.sources):
                    if src.signal == name and src.keeps(value):
                        self.kept[i, j] = value
        return samples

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
