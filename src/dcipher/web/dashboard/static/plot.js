/* Canvas drawing: colours, sizes, and every curve (tracks, cards, last minute, states in time, overview).
   A curve keeps its background in an off-screen canvas, redrawn only when the view moves by a pixel, or the data or
   the size change: on each frame, only the cursor and the selection are redrawn on top. */

import { S } from "./state.js";
import { clamp, elapsed, niceTicks, num, tickDigits } from "./formats.js";
import {
  extentOf, fmt, HOLD_CAP, indexAt, isOnChange, measureAt, resolve, runsWhere, scaledOf, typeOf, unitOf,
  WHILE_MOVING,
} from "./values.js";

const TYPES = ["speed", "rpm", "power", "pedal", "pressure", "fuel", "temperature", "neutral"];
const C = {};
let themeStamp = 0;
export let REM = 16;
/* The colours of the current theme, read through an element: a token holds one colour per theme, only a real property
   gives the one in use. */
export function readColors() {
  const probe = document.body.appendChild(document.createElement("span"));
  for (const name of ["ink", "sub", "card", "track", "line", "well", "main", "on-main", ...TYPES.map((t) => `c-${t}`)]) {
    probe.style.color = `var(--${name})`;
    C[name] = getComputedStyle(probe).color;
  }
  probe.remove();
  REM = parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
  themeStamp += 1;
}
function colorOf(id) { return C[`c-${typeOf(id)}`]; }
const font = (px, weight = 500) => `${weight} ${px}px Figtree, system-ui, sans-serif`;
/* Display size of the canvases, followed by an observer: reading it on each frame would force a layout. */
const sizes = new WeakMap();
const sizeWatch = new ResizeObserver((entries) => {
  for (const entry of entries) {
    const box = entry.contentRect;
    sizes.set(entry.target, { w: box.width, h: box.height });
  }
  S.dirty = true;
});
export function watchSize(canvas) { sizeWatch.observe(canvas); }
function prep(canvas, target = canvas) {
  const size = sizes.get(canvas);
  if (!size || size.w < 2 || size.h < 2) return null;
  const ratio = devicePixelRatio || 1;
  const bw = Math.round(size.w * ratio), bh = Math.round(size.h * ratio);
  if (target.width !== bw || target.height !== bh) { target.width = bw; target.height = bh; }
  const ctx = target.getContext("2d");
  ctx.setTransform(bw / size.w, 0, 0, bh / size.h, 0, 0);
  ctx.clearRect(0, 0, size.w, size.h);
  return { ctx, w: size.w, h: size.h };
}

/* ---------- what is shown ---------- */
/* The whole trip or the zoom; the tracks can also follow the playback, S.follow seconds around it. */
/** @returns {import("./state.js").Span} */
function wholeTrip() { return [0, Math.max(S.duration, 1)]; }
function wholeView() { return S.zoom || wholeTrip(); }
/** @returns {import("./state.js").Span} */
export function trackView() {
  if (!S.follow || S.follow >= S.duration) return wholeView();
  const start = clamp(S.t - S.follow / 2, 0, S.duration - S.follow);
  return [start, start + S.follow];
}
/* The instant whose values are shown: on Measures, the one under the pointer. */
export function cursorT() { return S.hoverT !== null && S.page === "meas" ? S.hoverT : S.t; }
export function statsRange() { return S.sel || wholeView(); }

/* ---------- a curve, slice by slice ---------- */
/* Lowest, highest and mean value of n equal slices of [v0, v1], NaN where nothing is known. Between two samples, a
   frame seen on change holds its value; a polled one goes straight to the next, if it comes within HOLD_CAP. */
export function slicesOf(id, v0, v1, n) {
  const low = new Float64Array(n).fill(NaN), high = new Float64Array(n).fill(NaN), mean = new Float64Array(n).fill(NaN);
  const line = resolve(id);
  if (!line) return { low, high, mean };
  const { t, v } = S.data[line.s];
  const held = isOnChange(line.s), width = (v1 - v0) / n;
  const sliceAt = (x) => Math.floor((x - v0) / width);
  /** @type {any} null while nothing is known */
  let value = null;
  let at = 0, count = 0;
  /* The slices between the last sample and `end`, where the value is `next` (null: held until then). */
  const bridge = (end, next) => {
    const straight = !held && next !== null && end - at <= HOLD_CAP;
    const until = held || straight ? end : Math.min(end, at + HOLD_CAP);
    for (let i = Math.max(sliceAt(at) + 1, 0); i < Math.min(sliceAt(end), n); i++) {
      const x = v0 + (i + 0.5) * width;
      if (x > until) break;
      low[i] = high[i] = mean[i] = straight ? value + ((next - value) * (x - at)) / (end - at) : value;
    }
  };
  for (let i = Math.max(indexAt(t, v0), 0); i < t.length; i++) {
    const next = scaledOf(line, v[i]);
    if (next === null) continue;
    if (value !== null) bridge(t[i], next);
    const slice = sliceAt(t[i]);
    if (slice >= n) { value = null; break; }
    if (slice >= 0) {
      count = Number.isNaN(mean[slice]) ? 1 : count + 1;
      low[slice] = count > 1 ? Math.min(low[slice], next) : next;
      high[slice] = count > 1 ? Math.max(high[slice], next) : next;
      mean[slice] = count > 1 ? mean[slice] + (next - mean[slice]) / count : next;
    }
    value = next;
    at = t[i];
  }
  if (value !== null) bridge(held ? Math.max(S.duration, at) + width : at + HOLD_CAP, null);
  if (id in WHILE_MOVING && resolve("speed")) {
    const speed = slicesOf("speed", v0, v1, n).mean;
    for (let i = 0; i < n; i++) if (speed[i] < WHILE_MOVING[id]) low[i] = high[i] = mean[i] = NaN;
  }
  return { low, high, mean };
}
/* Adds the line of these values to the current path, one per pixel, broken where nothing is known. */
function traceLine(ctx, values, Y) {
  let pen = false;
  values.forEach((value, x) => {
    if (Number.isNaN(value)) { pen = false; return; }
    if (pen) ctx.lineTo(x + 0.5, Y(value));
    else { ctx.moveTo(x + 0.5, Y(value)); ctx.lineTo(x + 1, Y(value)); }
    pen = true;
  });
}
/* Fills between two lines, one run of known values at a time. */
function fillBetween(ctx, tops, bottoms, alpha) {
  ctx.globalAlpha = alpha;
  const n = tops.length;
  for (let from = 0; from < n; from++) {
    if (Number.isNaN(tops[from])) continue;
    let to = from;
    while (to < n && !Number.isNaN(tops[to])) to += 1;
    ctx.beginPath();
    for (let x = from; x < to; x++) ctx.lineTo(x + 0.5, tops[x]);
    for (let x = to - 1; x >= from; x--) ctx.lineTo(x + 0.5, bottoms[x]);
    ctx.fill();
    from = to;
  }
  ctx.globalAlpha = 1;
}
/* Scale of a curve over the whole trip: from 0, unless the values stay far above it. `clip`: the catalogue's top. */
export function curveScale(ids) {
  const extents = ids.map((id) => resolve(id)).filter(Boolean).map(extentOf).filter(Boolean);
  if (!extents.length) return { low: 0, high: 1 };
  let low = Math.min(...extents.map((e) => e[0])), high = Math.max(...extents.map((e) => e[1]));
  const measure = S.measures[ids[0]] || {};
  if (measure.clip && measure.range) high = Math.min(high, measure.range[1]);
  if (low > 0.4 * high) low -= 0.1 * (high - low);
  else low = Math.min(low, 0);
  const least = 10 ** -(measure.digits ?? 1);
  return high - low < least ? { low: low - least, high: high + least } : { low, high };
}
/* What is known of each canvas: its background (`base`, drawn for `key`), the times it shows (`view`), where a value goes
   (`toY`), and the time per cell of acceleration (`forces`). */
const drawn = new WeakMap();
function drawnOn(canvas) {
  if (!drawn.has(canvas)) drawn.set(canvas, {});
  return drawn.get(canvas);
}
export function setForces(canvas, forces) { drawnOn(canvas).forces = forces; }

/* The background of a canvas, drawn by `draw` in a canvas of its own when `key` changes, then copied. */
function drawLayer(canvas, key, draw) {
  const size = sizes.get(canvas);
  if (!size || size.w < 2) return null;
  const full = [size.w, size.h, devicePixelRatio, REM, themeStamp, S.version, S.info && S.info.id, key].join("|");
  const layer = drawnOn(canvas);
  if (layer.key !== full) {
    layer.base ||= document.createElement("canvas");
    const box = prep(canvas, layer.base);
    if (!box) return null;
    draw(box);
    layer.key = full;
  }
  const box = prep(canvas);
  if (box) box.ctx.drawImage(layer.base, 0, 0, box.w, box.h);
  return box;
}
function viewKey(canvas, [v0, v1]) {
  const perSecond = (sizes.get(canvas) || { w: 0 }).w / (v1 - v0);
  return `${Math.round(v0 * perSecond)}|${Math.round(v1 * perSecond)}`;
}
function shade(ctx, a, b, h, alpha) {
  if (b <= a) return;
  ctx.fillStyle = C.ink;
  ctx.globalAlpha = alpha;
  ctx.fillRect(a, 0, b - a, h);
  ctx.globalAlpha = 1;
}
/* What moves over a curve: the selection, then the cursor. */
function drawOver({ ctx, w, h }, [v0, v1], cursorWidth = 2) {
  const X = (t) => ((t - v0) / (v1 - v0)) * w;
  if (S.sel) shade(ctx, clamp(X(S.sel[0]), 0, w), clamp(X(S.sel[1]), 0, w), h, 0.1);
  const t = cursorT();
  if (t < v0 || t > v1) return;
  ctx.fillStyle = C.ink;
  ctx.fillRect(clamp(X(t) - cursorWidth / 2, 0, w - cursorWidth), 0, cursorWidth, h);
}

/* ---------- tracks ---------- */
/* The mean as a line, lowest to highest around it, the second measure dotted. */
function drawLaneBase({ ctx, w, h }, canvas, ids, [v0, v1]) {
  const { low, high } = curveScale(ids);
  const edge = 0.5 * REM; // room for the dot at the lowest and the highest value
  const Y = (value) => edge + (h - 2 * edge) * (1 - (clamp(value, low, high) - low) / (high - low));
  drawnOn(canvas).toY = Y;
  const color = colorOf(ids[0]), n = Math.round(w);
  const ticks = niceTicks(low, high, 2);
  ctx.fillStyle = C.line;
  for (const tick of ticks) ctx.fillRect(0, Math.round(Y(tick)), w, 1);
  if (!resolve(ids[0])) {
    ctx.fillStyle = C.sub;
    ctx.font = font(0.95 * REM);
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText("No signal in this trip", w / 2, h / 2);
    return;
  }
  const curve = slicesOf(ids[0], v0, v1, n);
  const base = Y(clamp(0, low, high)), mean = curve.mean.map(Y);
  ctx.fillStyle = color;
  fillBetween(ctx, mean, new Float64Array(n).fill(base), 0.16);
  fillBetween(ctx, curve.high.map(Y), curve.low.map(Y), 0.3);
  ctx.strokeStyle = color;
  ctx.lineJoin = "round";
  if (ids[1]) {
    ctx.beginPath();
    traceLine(ctx, slicesOf(ids[1], v0, v1, n).mean, Y);
    ctx.lineWidth = 1.8;
    ctx.setLineDash([2, 4]);
    ctx.stroke();
    ctx.setLineDash([]);
  }
  ctx.beginPath();
  traceLine(ctx, curve.mean, Y);
  ctx.lineWidth = 2.2;
  ctx.stroke();
  drawTicks(ctx, ticks, Y);
}
/* The figures of the scale, over the curve on its left and clear of the cursor at the start of the trip, each on a veil of
   the card's colour; none over another. */
function drawTicks(ctx, ticks, Y) {
  const size = 0.82 * REM, left = 0.75 * REM, digits = tickDigits(ticks);
  ctx.font = font(size);
  ctx.textAlign = "left";
  ctx.textBaseline = "alphabetic";
  const taken = [];
  for (const tick of [ticks[0], ...ticks.slice(1).reverse()]) {
    const text = num(tick, digits), y = Y(tick);
    const bottom = y < size + 4 ? y + size + 1 : y - 3;
    if (taken.some((other) => Math.abs(other - bottom) < size + 2)) continue;
    taken.push(bottom);
    ctx.fillStyle = C.card;
    ctx.globalAlpha = 0.8;
    ctx.fillRect(left - 2, bottom - size, ctx.measureText(text).width + 4, size + 2);
    ctx.globalAlpha = 1;
    ctx.fillStyle = C.sub;
    ctx.fillText(text, left, bottom);
  }
}
function drawLane(canvas) {
  const ids = canvas.dataset.m.split(","), view = trackView();
  const box = drawLayer(canvas, viewKey(canvas, view), (base) => drawLaneBase(base, canvas, ids, view));
  if (!box) return;
  drawOver(box, view);
  drawnOn(canvas).view = view;
  const { ctx, w } = box;
  const value = measureAt(ids[0], S.t);
  if (value !== null) {
    const x = ((S.t - view[0]) / (view[1] - view[0])) * w, r = 0.42 * REM, { toY } = drawnOn(canvas);
    ctx.beginPath();
    ctx.arc(x, toY(value), r + 0.1 * REM, 0, 7);
    ctx.fillStyle = C.card;
    ctx.fill();
    ctx.beginPath();
    ctx.arc(x, toY(value), r - 0.05 * REM, 0, 7);
    ctx.fillStyle = colorOf(ids[0]);
    ctx.fill();
  }
  if (S.hoverT !== null) drawReading(box, ids, view, S.hoverT, canvas.dataset.first === "1");
}
/* Under the pointer: the values of every track at that instant, the instant itself on the first one. */
function drawReading({ ctx, w, h }, ids, [v0, v1], t, withTime) {
  const x = ((t - v0) / (v1 - v0)) * w;
  if (x < 0 || x > w) return;
  const values = ids.filter(resolve).map((id) => fmt(id, measureAt(id, t)));
  const text = [values.length ? `${values.join(" / ")} ${unitOf(ids[0])}` : "", withTime ? elapsed(t) : ""].filter(Boolean).join(", ");
  ctx.fillStyle = C.sub;
  ctx.fillRect(x, 0, 1, h);
  if (!text) return;
  ctx.font = font(0.95 * REM, 700);
  const width = ctx.measureText(text).width + REM, height = 1.5 * REM;
  const left = x + width + 6 > w ? x - width - 6 : x + 6;
  ctx.fillStyle = C.main;
  ctx.beginPath();
  ctx.roundRect(left, 0, width, height, 0.5 * REM);
  ctx.fill();
  ctx.fillStyle = C["on-main"];
  ctx.textAlign = "left";
  ctx.textBaseline = "middle";
  ctx.fillText(text, left + REM / 2, height / 2 + 1);
}
/* The time axis under the tracks. */
function timeStep(span, width) {
  const wanted = span / Math.max(width / (5.5 * REM), 1);
  return [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200].find((s) => s >= wanted) || 14400;
}
function drawAxis(canvas) {
  const view = trackView(), [v0, v1] = view;
  drawLayer(canvas, viewKey(canvas, view), ({ ctx, w, h }) => {
    const step = timeStep(v1 - v0, w);
    ctx.fillStyle = C.sub;
    ctx.font = font(0.85 * REM);
    ctx.textBaseline = "alphabetic";
    for (let t = Math.ceil(v0 / step) * step; t <= v1; t += step) {
      const x = ((t - v0) / (v1 - v0)) * w;
      ctx.textAlign = x < 1.5 * REM ? "left" : x > w - 1.5 * REM ? "right" : "center";
      ctx.fillText(elapsed(t), clamp(x, 0, w), h - 0.25 * REM);
    }
  });
}

/* ---------- cards of the Measures page ---------- */
/* One capsule per slice of the trip, from its lowest to its highest value. */
function drawCard(canvas) {
  const id = canvas.dataset.m, view = wholeView();
  const box = drawLayer(canvas, viewKey(canvas, view), ({ ctx, w, h }) => {
    const { low, high } = curveScale([id]);
    const n = Math.max(20, Math.round(w / (0.34 * REM))), pitch = w / n, r = pitch * 0.36;
    const Y = (value) => r + 1 + (h - 2 * r - 2) * (1 - (clamp(value, low, high) - low) / (high - low));
    const curve = slicesOf(id, ...view, n);
    if (low < 0) { ctx.fillStyle = C.track; ctx.fillRect(0, Math.round(Y(0)), w, 1); }
    ctx.fillStyle = colorOf(id);
    ctx.beginPath();
    for (let i = 0; i < n; i++) {
      if (Number.isNaN(curve.mean[i])) continue;
      const top = Y(curve.high[i]);
      ctx.roundRect((i + 0.5) * pitch - r, top - r, 2 * r, Y(curve.low[i]) - top + 2 * r, r);
    }
    ctx.fill();
  });
  if (box) drawOver(box, view);
  drawnOn(canvas).view = view;
}
/* A state in time: filled while it stands out. */
function drawWhen(canvas) {
  const id = canvas.dataset.m, view = wholeView();
  const box = drawLayer(canvas, viewKey(canvas, view), ({ ctx, w, h }) => {
    const X = (t) => ((t - view[0]) / (view[1] - view[0])) * w;
    const on = S.measures[id].on || [];
    ctx.fillStyle = C["c-neutral"];
    for (const [a, b] of runsWhere(id, ...view, (value) => on.includes(value))) ctx.fillRect(X(a), 0, Math.max(X(b) - X(a), 2), h);
  });
  if (box) drawOver(box, view);
  drawnOn(canvas).view = view;
}

/* ---------- the last minute, beside a figure ---------- */
const RECENT_S = 60;
const RECENT_SPAN = { coolant: 6, battery: 1 }; // the least the scale covers: a tremor stays a tremor
function drawRecent(canvas) {
  const id = canvas.dataset.m, t = cursorT(), size = sizes.get(canvas);
  if (!size) return;
  drawLayer(canvas, Math.round((t * size.w) / RECENT_S), ({ ctx, w, h }) => {
    const curve = slicesOf(id, t - RECENT_S, t, Math.round(w)).mean;
    const known = curve.filter((value) => !Number.isNaN(value));
    if (!known.length) return;
    const measure = S.measures[id];
    let low = Math.min(...known), high = Math.max(...known);
    if (measure.clip && measure.range) [low, high] = measure.range;
    const missing = (RECENT_SPAN[id] || 0) - (high - low);
    if (missing > 0) { low -= missing / 2; high += missing / 2; }
    ctx.beginPath();
    traceLine(ctx, curve, (value) => 2 + (h - 4) * (1 - (clamp(value, low, high) - low) / (high - low || 1)));
    ctx.strokeStyle = colorOf(id);
    ctx.lineWidth = 2.4;
    ctx.lineJoin = ctx.lineCap = "round";
    ctx.stroke();
  });
}

/* ---------- trip overview (bottom bar) ---------- */
export function drawOverview(canvas) {
  const view = wholeTrip();
  const id = resolve("speed") ? "speed" : "rpm";
  const box = drawLayer(canvas, id, ({ ctx, w, h }) => {
    const top = Math.max(curveScale([id]).high, 1), n = Math.round(w);
    const heights = slicesOf(id, ...view, n).mean.map((value) => h - (h - 0.5 * REM) * (Math.max(value, 0) / top));
    ctx.fillStyle = C.track;
    fillBetween(ctx, heights, new Float64Array(n).fill(h), 1);
  });
  if (!box) return;
  drawnOn(canvas).view = view;
  const { ctx, w, h } = box;
  const X = (t) => (t / view[1]) * w;
  const shown = S.dragZoom || (S.follow && S.page === "dash" ? trackView() : S.zoom); // while dragging, the upcoming zoom
  if (shown) shade(ctx, X(shown[0]), X(shown[1]), h, 0.14);
  drawOver(box, view, 0.3 * REM);
}

/* ---------- forces: time spent per cell of acceleration, drawn where the weight went, as the ball ---------- */
const FORCES_REACH = 1; // g at the edge of the disc, as the ball
function drawForces(canvas) {
  const { forces } = drawnOn(canvas);
  return drawLayer(canvas, "forces", ({ ctx, w, h }) => {
    const R = Math.min(w, h) / 2 - 2, scale = R / FORCES_REACH, cell = Math.max(forces.step * scale, 1.5);
    const circle = (r) => { ctx.beginPath(); ctx.arc(w / 2, h / 2, r, 0, 2 * Math.PI); };
    circle(R);
    ctx.fillStyle = C.well;
    ctx.fill();
    circle(R / 2);
    ctx.strokeStyle = C.track;
    ctx.stroke();
    const most = Math.max(...forces.cells.map((c) => c[2]));
    ctx.fillStyle = C["c-neutral"];
    for (const [left, forward, seconds] of forces.cells) {
      if (Math.hypot(left, forward) * forces.step > FORCES_REACH) continue;
      ctx.globalAlpha = 0.25 + 0.75 * Math.sqrt(seconds / most);
      ctx.fillRect(w / 2 + left * forces.step * scale - cell / 2, h / 2 + forward * forces.step * scale - cell / 2, cell, cell);
    }
    ctx.globalAlpha = 1;
    circle(Math.min(forces.p95 * scale, R));
    ctx.strokeStyle = C.ink;
    ctx.lineWidth = 1.5;
    ctx.stroke();
  });
}
/* Instant under the pointer, from the view last drawn. */
export function timeAtPointer(canvas, event) {
  const { view } = drawnOn(canvas);
  if (!view) return null;
  const box = canvas.getBoundingClientRect(), [v0, v1] = view;
  return v0 + clamp((event.clientX - box.left) / box.width, 0, 1) * (v1 - v0);
}
export const DRAW = { lane: drawLane, axis: drawAxis, card: drawCard, when: drawWhen, recent: drawRecent, mini: drawOverview, forces: drawForces };
/* What the playback runs over: the selection, the zoom, or the whole trip. */
export function playSpan() { return S.sel || S.zoom || [0, S.duration]; }
