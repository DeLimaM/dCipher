/* The signals of the open trip, and the measures that they give. */

import { S } from "./state.js";
import { num } from "./formats.js";

export const HOLD_CAP = 30; // s: a value is not extended beyond this, except for on-change frames (can:)
const FIRST_WAIT = 1; // s: a signal first received within this delay counts from the start of the trip
const SMOOTH_GAP = 1; // s: two samples further apart are not interpolated, the first one is held
export const STATUS_LABEL = {
  unseen: "not seen yet", unverified: "unverified", reduced_scale: "reduced scale", refuted: "refuted",
};
export const WHILE_MOVING = { fuel_l100: 5 }; // km/h under which a measure means nothing, whatever its last value

/* ---------- data ---------- */
export function indexAt(xs, t) {
  let low = 0, high = xs.length - 1, found = -1;
  while (low <= high) {
    const mid = (low + high) >> 1;
    if (xs[mid] <= t) { found = mid; low = mid + 1; } else high = mid - 1;
  }
  return found;
}
function hasSignal(name) { return !!(S.data[name] && S.data[name].t.length); }
export function isOnChange(name) { return String((S.catalog[name] || {}).source || "").startsWith("can:"); }
/* A signal stays `unseen` until a trip shows it taking two values. */
export function statusOf(name) {
  const status = (S.catalog[name] || {}).status || "";
  return status === "unseen" && S.sessions.some((trip) => trip.seen.includes(name)) ? "" : status;
}
/* The status a measure shows outside Diagnostics: `unseen` shows on Diagnostics only. */
export function measureStatus(name) {
  const status = statusOf(name);
  return status === "unseen" ? "" : status;
}
/* The last value received at t. A trip starts before its first frames: the first value of a signal covers that wait. */
export function valueAt(name, t) {
  const series = S.data[name];
  if (!series || !series.t.length) return null;
  const found = indexAt(series.t, t);
  if (found < 0) return t >= 0 && series.t[0] <= FIRST_WAIT ? series.v[0] : null;
  if (t - series.t[found] > HOLD_CAP && !isOnChange(name)) return null;
  return series.v[found];
}
/* Like valueAt, but linear between the sample before t and the next one when they are at most SMOOTH_GAP apart: a
   gauge then moves at the display rate instead of jumping at the sample rate. Held before the first and after the last. */
export function smoothAt(name, t) {
  const held = valueAt(name, t);
  if (held === null) return null;
  const series = S.data[name], found = indexAt(series.t, t), t0 = series.t[found], t1 = series.t[found + 1];
  if (found < 0 || t1 === undefined || t1 - t0 > SMOOTH_GAP || t1 <= t0) return held;
  return held + ((series.v[found + 1] - held) * (t - t0)) / (t1 - t0);
}
/** The source of this measure in the open session: the first one present.
 * @returns {any} null without one */
export function resolve(id) {
  const measure = S.measures[id];
  if (!measure) return null;
  const source = measure.sources.find((x) => hasSignal(x.s));
  if (!source) return null;
  return { measure, s: source.s, k: source.k ?? 1, b: source.b || 0, valid: source.valid || null, skip: source.skip || [], rest: source.rest };
}
/* Raw value in the measure's unit; null outside `valid` (switch unavailable or invalid) or in `skip`; up to `rest`, the
   sensor is at rest and reads 0. */
export function scaledOf(line, raw) {
  if (raw === null || raw === undefined || (line.valid && !line.valid.includes(raw)) || (line.skip || []).includes(raw)) return null;
  const value = (raw <= line.rest ? 0 : raw) * line.k + line.b;
  return line.measure.cap !== undefined && value > line.measure.cap ? line.measure.cap : value;
}
/* Value of a measure at t; interpolated for a `smooth` measure, unless its source filters raw values (`valid`, `skip`):
   a value between two raw states means nothing. */
export function measureAt(id, t) {
  const line = resolve(id);
  if (!line || isStopped(id, t)) return null;
  const smooth = line.measure.smooth && !line.valid && !line.skip.length;
  return scaledOf(line, (smooth ? smoothAt : valueAt)(line.s, t));
}
/* A measure of WHILE_MOVING, with the car too slow for it. */
function isStopped(id, t) {
  if (!(id in WHILE_MOVING)) return false;
  const speed = measureAt("speed", t);
  return speed !== null && speed < WHILE_MOVING[id];
}
/* A state stands out (pressed, open, lamp on) when its value is one of the measure's `on` values. */
export function isLit(id, t) {
  const value = measureAt(id, t);
  return value !== null && ((S.measures[id] || {}).on || []).includes(value);
}
/* Spans [start, end, value] of constant value within [v0, v1]. A frame seen on change holds until the next one; a
   polled value holds HOLD_CAP seconds at most; a value outside `valid` or in `skip` ends the span. */
export function segmentsOf(id, v0, v1) {
  const line = resolve(id);
  if (!line) return [];
  const { t, v } = S.data[line.s];
  const step = isOnChange(line.s);
  const out = [];
  /** @type {any} the span under way, [start, value] */
  let cur = null;
  let last = 0;
  const close = (end) => { if (end > cur[0]) out.push([cur[0], end, cur[1]]); cur = null; };
  for (let i = Math.max(indexAt(t, v0), 0); i < t.length && t[i] <= v1; i++) {
    const value = scaledOf(line, v[i]);
    if (cur && !step && t[i] - last > HOLD_CAP) close(last + HOLD_CAP);
    if (cur && value !== cur[1]) close(t[i]);
    if (value !== null) { if (!cur) cur = [Math.max(t[i], v0), value]; last = t[i]; }
  }
  if (cur) close(Math.min(v1, step ? Math.max(S.duration, last) : last + HOLD_CAP));
  return out;
}
/* Spans [start, end] within [v0, v1] where `test(value)` holds. */
export function runsWhere(id, v0, v1, test) {
  return unionRuns([segmentsOf(id, v0, v1).filter((seg) => test(seg[2])).map(([a, b]) => [a, b])]);
}
/* Union of several lists of spans, sorted and merged. */
export function unionRuns(lists) {
  const all = lists.flat().sort((a, b) => a[0] - b[0]);
  const out = [];
  for (const [a, b] of all) {
    const last = out[out.length - 1];
    if (last && a <= last[1]) last[1] = Math.max(last[1], b);
    else out.push([a, b]);
  }
  return out;
}
export function typeOf(id) { return (S.measures[id] || {}).type || "neutral"; }
export function titleOf(id) {
  const m = S.measures[id];
  if (!m) return id;
  const line = resolve(id);
  const status = line && measureStatus(line.s);
  return `${m.title}${m.unit ? ` (${m.unit})` : ""}${status ? ` · ${STATUS_LABEL[status] || status}` : ""}${line ? "" : " · no signal"}`;
}
/* Its everyday name, and its unit as the eye reads it. */
export function nameOf(id) { const m = S.measures[id]; return m ? m.short || m.title : id; }
export function unitOf(id) { return ((S.measures[id] || {}).unit || "").replace("L/100 km", "L/100"); }
export function fmt(id, value) { return num(value, (S.measures[id] || {}).digits ?? 1); }
export function stateText(id, value) {
  if (value === null) return "–";
  const labels = (S.measures[id] || {}).labels || {};
  return labels[value] ?? String(value);
}
/* Extremes of a signal over the whole session, in the measure's unit: widens the curve scale. */
export function extentOf(line) {
  const key = `${line.s}|${line.k}|${line.b}|${S.version}`;
  let found = S.extents.get(key);
  if (!found) {
    let low = Infinity, high = -Infinity;
    for (const raw of S.data[line.s].v) {
      const v = scaledOf(line, raw);
      if (v === null) continue;
      if (v < low) low = v;
      if (v > high) high = v;
    }
    found = low <= high ? [low, high] : null;
    if (S.extents.size > 200) S.extents.clear();
    S.extents.set(key, found);
  }
  return found;
}
/* Lowest, median, mean and highest value of a measure over [a, b], each value weighted by the time it held, as the
   server does for Stats; kept as long as nothing changes. */
/** @type {Map<string, ReturnType<typeof rangeStats>>} */
const statsCache = new Map();
/** @returns {{ min: number, max: number, mean: number, med: number | null, minT: number, maxT: number } | null} */
export function rangeStats(id, a, b) {
  const line = resolve(id);
  if (!line || !(b > a)) return null;
  const key = `${id}|${a}|${b}|${S.version}|${S.info && S.info.id}`;
  const known = statsCache.get(key);
  if (known !== undefined) return known;
  const { t, v } = S.data[line.s];
  const cap = isOnChange(line.s) ? Infinity : HOLD_CAP;
  const held = new Map(); // equal values grouped: a signal takes far fewer values than it has samples
  let low = Infinity, high = -Infinity, lowT = 0, highT = 0, total = 0;
  /** @type {number | null} the last known value */
  let value = null;
  let at = 0; // its instant
  const holdUntil = (end) => {
    if (value === null) return;
    const time = Math.max(Math.min(end, at + cap) - Math.max(at, a), 0);
    held.set(value, (held.get(value) || 0) + time);
    total += time;
  };
  let first = Math.max(indexAt(t, a), 0);
  while (first > 0 && scaledOf(line, v[first]) === null) first -= 1; // the value in force at the start of the span
  for (let i = first; i < t.length && t[i] <= b; i++) {
    const next = scaledOf(line, v[i]);
    if (next === null) continue; // as if not received
    holdUntil(t[i]);
    value = next;
    at = t[i];
    if (next < low) { low = next; lowT = Math.max(at, a); }
    if (next > high) { high = next; highT = Math.max(at, a); }
  }
  holdUntil(b);
  /** @type {ReturnType<typeof rangeStats>} */
  let found = null;
  if (total > 0) {
    let sum = 0, passed = 0, med = null;
    for (const [value, time] of [...held].sort((x, y) => x[0] - y[0])) {
      sum += value * time;
      passed += time;
      if (med === null && passed >= total / 2) med = value;
    }
    found = { min: low, max: high, mean: sum / total, med, minT: lowT, maxT: highT };
  }
  if (statsCache.size > 400) statsCache.clear();
  statsCache.set(key, found);
  return found;
}
