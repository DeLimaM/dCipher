"""Dessine un trajet image par image (cairo) et l'encode avec l'iGPU du NAS (ffmpeg, H.264 VAAPI).

Lancé par `videojobs` dans son propre processus : `python -m dcipher.server.videorender '<spécification JSON>'`.
Écrit une ligne « numéro d'image » sur la sortie standard pour la progression, le détail des erreurs sur stderr.
Mise en page en pixels d'une image 1920×1080, multipliés par `u` pour les autres définitions.
"""

from __future__ import annotations

import bisect
import json
import math
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import cairocffi as cairo

from ..core.definitions import load
from ..viewer.analysis import HOLD_CAP_SECONDS
from ..viewer.measures import COCKPIT, MEASURE_BY_ID, PANELS
from ..viewer.sessions import SessionStore
from ..viewer.webserver import STATIC_DIR
from .videojobs import FPS, QUALITIES, VideoOptions, frame_count

FONT = "DejaVu Sans"  # une seule police, sans repli possible avec cairo : celle-ci contient « ⚠ »
BOLD_FROM = 600
TILES = ("speed", "rpm", "pedal", "torque", "power", "boost", "fuel_l100", "coolant")
TILE_PADDING = 16
TILE_VALUE_SIZE = 42
TILE_UNIT_SIZE = 17
TILE_UNIT_GAP = 6
MARGIN = 32
GAP = 14
MAX_PANELS = 4
KEY_EVERY = FPS * 2
PROGRESS_EVERY = 4
STATUS_LABEL = {"unverified": "unverified", "reduced_scale": "reduced scale", "refuted": "refuted"}
LINE_DASH: tuple[tuple[float, ...], ...] = ((), (6, 3), (2, 3), (10, 3, 2, 3))
LINE_LIGHTEN = (0.0, 0.35, 0.55, 0.2)
PALETTE = dict(re.findall(r"--([\w-]+):\s*#([0-9a-fA-F]{6})", (STATIC_DIR / "style.css").read_text(encoding="utf-8")))

Rgb = tuple[float, float, float]


def color(name: str) -> Rgb:
    code = PALETTE[name]
    return (int(code[0:2], 16) / 255, int(code[2:4], 16) / 255, int(code[4:6], 16) / 255)


def line_color(kind: str, index: int) -> Rgb:
    mix = LINE_LIGHTEN[index] if index < len(LINE_LIGHTEN) else 0.0
    r, g, b = color(f"t-{kind}")
    return (r * (1 - mix) + mix, g * (1 - mix) + mix, b * (1 - mix) + mix)


def num(value: float | None, digits: int = 1) -> str:
    return "–" if value is None or math.isnan(value) else f"{value:,.{digits}f}"


def elapsed(seconds: float) -> str:
    total = max(0, math.floor(seconds))
    hours, minutes, rest = total // 3600, total % 3600 // 60, total % 60
    return f"{hours}:{minutes:02d}:{rest:02d}" if hours else f"{minutes}:{rest:02d}"


def format_compact(value: float) -> str:
    if abs(value) >= 10000:
        return f"{round(value / 1000)}k"
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def nice_step(raw: float) -> float:
    power = 10 ** math.floor(math.log10(raw or 1))
    fraction = raw / power
    return (1 if fraction <= 1 else 2 if fraction <= 2 else 5 if fraction <= 5 else 10) * power


@dataclass(frozen=True)
class Line:
    measure: dict[str, Any]
    signal: str
    k: float
    name: str
    index: int


class Scene:
    """Les données d'un trajet, en secondes depuis son début."""

    def __init__(
        self,
        series: dict[str, tuple[list[float], list[float]]],
        catalog: dict[str, dict[str, Any]],
        t0: float,
        duration: float,
    ) -> None:
        self.series = {name: ([t - t0 for t in ts], vs) for name, (ts, vs) in series.items()}
        self.catalog = catalog
        self.t0 = t0
        self.duration = duration

    def is_on_change(self, name: str) -> bool:
        return str(self.catalog.get(name, {}).get("source", "")).startswith("can:")

    def status_of(self, name: str) -> str:
        return self.catalog.get(name, {}).get("status", "")

    def has(self, name: str) -> bool:
        return bool(self.series.get(name, ([], []))[0])

    def value_at(self, name: str, t: float) -> float | None:
        if not self.has(name):
            return None
        ts, vs = self.series[name]
        found = bisect.bisect_right(ts, t) - 1
        if found < 0 or (t - ts[found] > HOLD_CAP_SECONDS and not self.is_on_change(name)):
            return None
        return vs[found]

    def resolve(self, measure_id: str, name: str | None = None, index: int = 0) -> Line | None:
        measure = MEASURE_BY_ID.get(measure_id)
        if measure is None:
            return None
        source = next((src for src in measure["sources"] if self.has(src["s"])), None)
        if source is None:
            return None
        return Line(measure, source["s"], source.get("k", 1.0), name or measure.get("short") or measure["title"], index)

    def panel_lines(self, panel: dict[str, Any]) -> list[Line]:
        lines = (self.resolve(entry["m"], entry.get("n"), i) for i, entry in enumerate(panel["series"]))
        return [line for line in lines if line is not None]

    def injection_state(self, t: float) -> str | None:
        engine = self.resolve("rpm")
        rpm = self.value_at(engine.signal, t) if engine else None
        if rpm is None:
            return None
        if rpm < 300:
            return "engine off"
        if rpm < 900:
            return "active"
        qty, load_pct = self.value_at("fuel_qty_mg", t), self.value_at("load", t)
        cut = qty <= 0 if qty is not None else load_pct is not None and load_pct <= 1
        return "fuel cut" if cut else "active"

    def eco_state(self, t: float) -> str:
        return {1.0: "eco", 2.0: "normal"}.get(self.value_at("eco_mode", t), "unknown")  # type: ignore[arg-type]

    def trip_computer(self, t: float) -> str:
        km = self.value_at("trip_km", t)
        if km is None:
            return "–"
        fuel, average = self.value_at("trip_fuel_l", t), self.value_at("trip_l100", t)
        return f"{num(km, 1)} km · {num(fuel, 1)} L · {num(average, 1)} L/100"


@dataclass(frozen=True)
class PanelPlan:
    panel: dict[str, Any]
    lines: list[Line]
    low: float
    high: float


@dataclass(frozen=True)
class Plan:
    tiles: list[Line]
    tile_sizes: list[float]  # taille du chiffre de chaque tuile
    panels: list[PanelPlan]
    overview: Line | None
    overview_max: float


def make_plan(scene: Scene, options: VideoOptions) -> Plan:
    panels: list[PanelPlan] = []
    for panel in (next((p for p in PANELS if p["id"] == pid), None) for pid in COCKPIT):
        lines = scene.panel_lines(panel) if panel else []
        if not lines or len(panels) == MAX_PANELS:
            continue
        low, high = math.inf, -math.inf
        for line in lines:
            ts, vs = scene.series[line.signal]
            first, last = bisect.bisect_left(ts, options.start - options.window), bisect.bisect_right(ts, options.end)
            for value in vs[first:last]:
                low, high = min(low, value * line.k), max(high, value * line.k)
        if not math.isfinite(low):
            low, high = 0.0, 1.0
        pad = (high - low) * 0.1 or abs(high) * 0.1 or 1.0
        ceiling = min(panel["ymax"], high + pad) if panel.get("ymax") else high + pad
        panels.append(PanelPlan(panel, lines, 0.0 if low >= 0 and low - pad < 0 else low - pad, ceiling))
    overview = scene.resolve("speed") or scene.resolve("rpm")
    top = max(*scene.series[overview.signal][1], 1.0) if overview else 1.0
    tiles = [line for line in map(scene.resolve, TILES) if line]
    return Plan(tiles, tile_value_sizes(scene, tiles, options), panels, overview, top)


def tile_width(count: int, width: float, u: float) -> float:
    columns = max(count, 1)
    return (width - 2 * MARGIN * u - GAP * u * (columns - 1)) / columns


def tile_value_sizes(scene: Scene, tiles: list[Line], options: VideoOptions) -> list[float]:
    """Taille du chiffre de chaque tuile, réduite si la valeur la plus large ne tiendrait pas à côté de l'unité.

    Fixée pour toute la vidéo : recalculée à chaque image, la consommation changerait de taille à chaque passage de
    9,9 à 100 L/100 km, c'est-à-dire sans arrêt au ralenti.
    """
    width, _, _ = QUALITIES[options.quality]
    u = width / 1920
    nominal = TILE_VALUE_SIZE * u
    room = tile_width(len(tiles), width, u) - 2 * TILE_PADDING * u
    ctx = cairo.Context(cairo.ImageSurface(cairo.FORMAT_A8, 1, 1))
    sizes = []
    for line in tiles:
        ts, vs = scene.series[line.signal]
        shown = vs[max(bisect.bisect_right(ts, options.start) - 1, 0) : bisect.bisect_right(ts, options.end)]
        # Les chiffres ont tous la même largeur : la valeur la plus large est forcément l'une des deux extrêmes.
        extremes = (min(shown), max(shown)) if shown else ()
        widest = max(
            (text_width(ctx, num(v * line.k, line.measure["digits"]), nominal, 600) for v in extremes), default=0.0
        )
        available = room - TILE_UNIT_GAP * u - text_width(ctx, line.measure["unit"], TILE_UNIT_SIZE * u)
        sizes.append(nominal * min(1.0, available / widest) if widest else nominal)
    return sizes


# ------------------------------------------------------------------ dessin ----


def text(
    ctx: cairo.Context, value: str, x: float, y: float, size: float, ink: Rgb, weight: int = 400, align: str = "left"
) -> float:
    ctx.select_font_face(
        FONT, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD if weight >= BOLD_FROM else cairo.FONT_WEIGHT_NORMAL
    )
    ctx.set_font_size(size)
    width = ctx.text_extents(value)[4]
    ctx.set_source_rgb(*ink)
    ctx.move_to(x - (width if align == "right" else width / 2 if align == "center" else 0), y)
    ctx.show_text(value)
    return width


def text_width(ctx: cairo.Context, value: str, size: float, weight: int = 400) -> float:
    ctx.select_font_face(
        FONT, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD if weight >= BOLD_FROM else cairo.FONT_WEIGHT_NORMAL
    )
    ctx.set_font_size(size)
    return ctx.text_extents(value)[4]


def rounded_path(ctx: cairo.Context, x: float, y: float, w: float, h: float, r: float) -> None:
    ctx.new_path()
    ctx.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    ctx.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    ctx.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    ctx.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    ctx.close_path()


def rounded(ctx: cairo.Context, x: float, y: float, w: float, h: float, r: float, fill: Rgb) -> None:
    rounded_path(ctx, x, y, w, h, r)
    ctx.set_source_rgb(*fill)
    ctx.fill()


def badge(ctx: cairo.Context, status: str, x: float, y: float, u: float, align: str = "left") -> float:
    label = f"⚠ {STATUS_LABEL.get(status, status)}"
    w, h = text_width(ctx, label, 13 * u) + 12 * u, 20 * u
    left = x - w if align == "right" else x
    rounded_path(ctx, left, y - h + 5 * u, w, h, 4 * u)
    ctx.set_source_rgb(*color("muted"))
    ctx.set_line_width(u)
    ctx.stroke()
    text(ctx, label, left + 6 * u, y, 13 * u, color("ink2"))
    return w


def draw_tile(
    ctx: cairo.Context,
    scene: Scene,
    line: Line,
    t: float,
    box: tuple[float, float, float, float],
    value_size: float,
    u: float,
) -> None:
    x, y, w, h = box
    measure = line.measure
    rounded(ctx, x, y, w, h, 10 * u, color("card"))
    raw = scene.value_at(line.signal, t)
    value = None if raw is None else raw * line.k
    ctx.new_path()
    ctx.arc(x + 21 * u, y + 24 * u, 5 * u, 0, 2 * math.pi)
    ctx.set_source_rgb(*color(f"t-{measure['type']}"))
    ctx.fill()
    text(ctx, measure.get("short") or measure["title"], x + 33 * u, y + 30 * u, 17 * u, color("ink2"))
    left = x + TILE_PADDING * u
    width = text(ctx, num(value, measure["digits"]), left, y + 88 * u, value_size, color("ink"), 600)
    unit_x = left + width + TILE_UNIT_GAP * u
    text(ctx, measure["unit"], unit_x, y + 88 * u, TILE_UNIT_SIZE * u, color("muted"))
    bottom = y + h - 14 * u
    if value is not None and measure.get("crit") and value >= measure["crit"]:
        text(ctx, "Too high", left, bottom, 15 * u, color("crit"), 600)
    elif value is not None and measure.get("warn") and value >= measure["warn"]:
        text(ctx, "⚠ High", left, bottom, 15 * u, color("warn"), 600)
    elif scene.status_of(line.signal):
        badge(ctx, scene.status_of(line.signal), left, bottom, u)


def draw_series(
    ctx: cairo.Context,
    scene: Scene,
    line: Line,
    t: float,
    start: float,
    axes: tuple[Any, Any],
    plan: PanelPlan,
    u: float,
) -> float | None:
    """Trace la courbe jusqu'à `t` et son point courant ; renvoie la hauteur de ce point, s'il existe."""
    x_of, y_of = axes
    ts, vs = scene.series[line.signal]
    ink = line_color(plan.panel["type"], line.index)
    held = scene.is_on_change(line.signal)
    stepped = plan.panel.get("step") or held
    ctx.new_path()
    ctx.set_dash([part * u for part in LINE_DASH[line.index]])
    ctx.set_source_rgb(*ink)
    ctx.set_line_width(2 * u)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    drawing, last, last_t = False, None, None
    for i in range(max(bisect.bisect_right(ts, start) - 1, 0), len(ts)):
        if ts[i] > t:
            break
        x, y = x_of(max(ts[i], start)), y_of(vs[i] * line.k)
        if drawing and not held and ts[i] - last_t > HOLD_CAP_SECONDS:
            drawing = False
        if not drawing:
            ctx.move_to(x, y)
            drawing = True
        else:
            if stepped:
                ctx.line_to(x, last)
            ctx.line_to(x, y)
        last, last_t = y, ts[i]
    if last is not None and (held or t - last_t <= HOLD_CAP_SECONDS):
        ctx.line_to(x_of(t), last)
        ctx.stroke()
        ctx.set_dash([])
        ctx.new_path()
        ctx.arc(x_of(t), last, 5 * u, 0, 2 * math.pi)
        ctx.set_source_rgb(*ink)
        ctx.fill_preserve()
        ctx.set_line_width(2 * u)
        ctx.set_source_rgb(*color("card"))
        ctx.stroke()
        return last
    ctx.stroke()
    ctx.set_dash([])
    return None


def _panel_legend(ctx: cairo.Context, scene: Scene, plan: PanelPlan, x: float, y: float, w: float, u: float) -> None:
    right = x + w - 18 * u
    if len(plan.lines) == 1 and scene.status_of(plan.lines[0].signal):
        badge(ctx, scene.status_of(plan.lines[0].signal), right, y + 31 * u, u, "right")
    if len(plan.lines) == 1:
        return
    for line in reversed(plan.lines):
        if scene.status_of(line.signal):
            right -= badge(ctx, scene.status_of(line.signal), right, y + 31 * u, u, "right") + 6 * u
        width = text_width(ctx, line.name, 15 * u)
        text(ctx, line.name, right - width, y + 31 * u, 15 * u, color("ink2"))
        right -= width + 22 * u
        ctx.set_source_rgb(*line_color(plan.panel["type"], line.index))
        ctx.set_line_width(2 * u)
        ctx.set_dash([part * u for part in LINE_DASH[line.index]])
        ctx.new_path()
        ctx.move_to(right, y + 26 * u)
        ctx.line_to(right + 16 * u, y + 26 * u)
        ctx.stroke()
        ctx.set_dash([])
        right -= 14 * u


def draw_panel(
    ctx: cairo.Context,
    scene: Scene,
    plan: PanelPlan,
    t: float,
    window: int,
    box: tuple[float, float, float, float],
    u: float,
) -> None:
    x, y, w, h = box
    low, high = plan.low, plan.high
    rounded(ctx, x, y, w, h, 12 * u, color("card"))
    title = text(ctx, plan.panel["title"], x + 18 * u, y + 32 * u, 20 * u, color("ink"), 600)
    text(ctx, plan.panel["unit"], x + 28 * u + title, y + 32 * u, 15 * u, color("muted"))
    _panel_legend(ctx, scene, plan, x, y, w, u)
    left, top = x + 76 * u, y + 50 * u
    width, bottom = w - 94 * u - (90 * u if len(plan.lines) > 1 else 0), y + h - 36 * u
    start = max(t - window, 0.0)  # au début, la courbe se remplit depuis la gauche

    def x_of(time_s: float) -> float:
        return left + (time_s - start) / window * width

    def y_of(value: float) -> float:
        return bottom - (min(value, high) - low) / ((high - low) or 1) * (bottom - top)

    step = nice_step((high - low) / 4)
    ctx.set_line_width(u)
    value = math.ceil(low / step) * step
    while value <= high:
        py = round(y_of(value)) + 0.5
        ctx.set_source_rgb(*color("grid"))
        ctx.new_path()
        ctx.move_to(left, py)
        ctx.line_to(left + width, py)
        ctx.stroke()
        text(ctx, format_compact(round(value, 6)), left - 10 * u, py + 5 * u, 14 * u, color("muted"), 400, "right")
        ctx.set_line_width(u)
        value += step
    tick = 10 if window <= 60 else 20 if window <= 120 else 60
    time_s = math.ceil(start / tick) * tick
    while time_s <= start + window:
        px = round(x_of(time_s)) + 0.5
        ctx.set_source_rgb(*color("grid"))
        ctx.set_line_width(u)
        ctx.new_path()
        ctx.move_to(px, top)
        ctx.line_to(px, bottom)
        ctx.stroke()
        text(ctx, elapsed(time_s), px, bottom + 22 * u, 14 * u, color("muted"), 400, "center")
        time_s += tick
    ctx.save()
    ctx.new_path()
    ctx.rectangle(left, top - 6 * u, width + 8 * u, bottom - top + 12 * u)
    ctx.clip()
    ends = [draw_series(ctx, scene, line, t, start, (x_of, y_of), plan, u) for line in plan.lines]
    ctx.restore()
    if len(plan.lines) > 1:
        taken: list[float] = []
        for line, py in zip(plan.lines, ends, strict=True):
            if py is None or any(abs(other - py) < 18 * u for other in taken):
                continue
            taken.append(py)
            text(ctx, line.name, x_of(t) + 12 * u, py + 5 * u, 14 * u, color("ink2"))


def draw_header(ctx: cairo.Context, scene: Scene, t: float, options: VideoOptions, width: float, u: float) -> None:
    margin = 32 * u
    zone = timezone(timedelta(minutes=options.utc_offset_min))
    when = datetime.fromtimestamp(scene.t0 + t, UTC).astimezone(zone)
    name = text(ctx, "dCipher", margin, 52 * u, 30 * u, color("ink"), 700)
    text(ctx, when.strftime("%d/%m/%Y"), margin + name + 16 * u, 52 * u, 22 * u, color("ink2"))
    pace = "real time" if options.speed == 1 else f"×{options.speed} speed"
    clock = f"{when.strftime('%H:%M:%S')} · {elapsed(t)} / {elapsed(scene.duration)} · {pace}"
    text(ctx, clock, width - margin, 52 * u, 22 * u, color("ink"), 600, "right")
    chip_x = margin
    for label, value in (
        ("Injection", scene.injection_state(t) or "unknown"),
        ("Mode", scene.eco_state(t)),
        ("Trip computer", scene.trip_computer(t)),
    ):
        chip = text_width(ctx, f"{label}: {value}", 17 * u, 600) + 28 * u
        rounded(ctx, chip_x, 72 * u, chip, 36 * u, 8 * u, color("card"))
        offset = text(ctx, f"{label}: ", chip_x + 14 * u, 96 * u, 17 * u, color("ink2"))
        text(ctx, value, chip_x + 14 * u + offset, 96 * u, 17 * u, color("ink"), 600)
        chip_x += chip + 10 * u


def draw_overview(
    ctx: cairo.Context, scene: Scene, plan: Plan, t: float, box: tuple[float, float, float, float], u: float
) -> None:
    x, y, w, h = box
    rounded(ctx, x, y, w, h, 6 * u, color("card"))
    total = max(scene.duration, 1.0)
    if plan.overview is not None:
        ts, vs = scene.series[plan.overview.signal]
        ctx.new_path()
        ctx.move_to(x, y + h)
        for i in range(0, len(ts), max(1, int(len(ts) / w))):
            ctx.line_to(x + ts[i] / total * w, y + h - vs[i] / plan.overview_max * h * 0.9)
        ctx.line_to(x + w, y + h)
        ctx.close_path()
        ctx.set_source_rgba(*color(f"t-{plan.overview.measure['type']}"), 0.5)
        ctx.fill()
    ctx.set_source_rgb(*color("ink"))
    ctx.rectangle(x + t / total * w - u, y, 2 * u, h)
    ctx.fill()


def render_frame(ctx: cairo.Context, scene: Scene, plan: Plan, t: float, options: VideoOptions) -> None:
    width, height, _ = QUALITIES[options.quality]
    u = width / 1920
    margin, gap = MARGIN * u, GAP * u
    ctx.set_source_rgb(*color("page"))
    ctx.paint()
    draw_header(ctx, scene, t, options, width, u)
    tile_top, tile_h = 120 * u, 150 * u
    tile_w = tile_width(len(plan.tiles), width, u)
    for i, (line, size) in enumerate(zip(plan.tiles, plan.tile_sizes, strict=True)):
        draw_tile(ctx, scene, line, t, (margin + i * (tile_w + gap), tile_top, tile_w, tile_h), size, u)
    bar_h = 34 * u
    bar_top = height - bar_h - 18 * u
    grid_top = tile_top + tile_h + gap
    rows = max(math.ceil(len(plan.panels) / 2), 1)
    panel_h = (bar_top - grid_top - gap * rows) / rows
    panel_w = (width - 2 * margin - gap) / 2 if len(plan.panels) > 1 else width - 2 * margin
    for i, item in enumerate(plan.panels):
        box = (margin + i % 2 * (panel_w + gap), grid_top + i // 2 * (panel_h + gap), panel_w, panel_h)
        draw_panel(ctx, scene, item, t, options.window, box, u)
    draw_overview(ctx, scene, plan, t, (margin, bar_top, width - 2 * margin, bar_h), u)


# ---------------------------------------------------------------- encodage ----


def ffmpeg_command(options: VideoOptions, device: str, out: Path) -> list[str]:
    width, height, bitrate = QUALITIES[options.quality]
    return [
        "ffmpeg", "-nostdin", "-y", "-loglevel", "error",
        "-vaapi_device", device,
        "-f", "rawvideo", "-pix_fmt", "bgr0", "-video_size", f"{width}x{height}", "-framerate", str(FPS), "-i", "-",
        "-vf", "format=nv12,hwupload",
        "-c:v", "h264_vaapi", "-b:v", str(bitrate), "-g", str(KEY_EVERY),
        "-movflags", "+faststart", "-f", "mp4", str(out),
    ]  # fmt: skip


def render_video(scene: Scene, options: VideoOptions, device: str, out: Path) -> None:
    width, height, _ = QUALITIES[options.quality]
    surface = cairo.ImageSurface(cairo.FORMAT_RGB24, width, height)
    ctx = cairo.Context(surface)
    plan = make_plan(scene, options)
    total = frame_count(options)
    encoder = subprocess.Popen(ffmpeg_command(options, device, out), stdin=subprocess.PIPE)
    assert encoder.stdin is not None
    try:
        for i in range(total):
            render_frame(ctx, scene, plan, min(options.start + i / FPS * options.speed, options.end), options)
            surface.flush()
            encoder.stdin.write(bytes(surface.get_data()))
            if i % PROGRESS_EVERY == 0:
                print(i, flush=True)
        encoder.stdin.close()
    except BrokenPipeError as exc:
        encoder.wait()
        raise RuntimeError(f"ffmpeg stopped early (code {encoder.returncode})") from exc
    if encoder.wait() != 0:
        raise RuntimeError(f"ffmpeg failed (code {encoder.returncode})")


def load_scene(sessions: Path, defs: Path, session: str, file: str) -> Scene:
    store = SessionStore(sessions, load(defs))
    info = next((s for s in store.list_sessions() if s["id"] == session and s["file"] == file), None)
    if info is None:
        raise RuntimeError(f"session {session} not found")
    return Scene(
        store.load_series(info), store.session_data(info, limit=1)["catalog"], info["t0"] or 0.0, info["duration_s"]
    )


def main(argv: list[str]) -> int:
    spec = json.loads(argv[0])
    options = VideoOptions(
        spec["session"], spec["start"], spec["end"], spec["speed"], spec["quality"], spec["window"],
        spec["utc_offset_min"], spec["section"],
    )  # fmt: skip
    try:
        scene = load_scene(Path(spec["sessions"]), Path(spec["defs"]), spec["session"], spec["file"])
        render_video(scene, options, spec["device"], Path(spec["out"]))
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main(sys.argv[1:]))
