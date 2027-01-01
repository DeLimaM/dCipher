/* Numbers, scales, durations and dates as the page writes them, and how it names a trip. */

import { S } from "./state.js";

/* ---------- formats ---------- */
const numberFormats = new Map();
export function num(value, digits = 1) {
  if (value === null || value === undefined || Number.isNaN(value)) return "–";
  if (!numberFormats.has(digits)) numberFormats.set(digits, new Intl.NumberFormat("en-GB", { maximumFractionDigits: digits, minimumFractionDigits: digits }));
  const text = numberFormats.get(digits).format(value);
  return /^-0(\.0+)?$/.test(text) ? text.slice(1) : text.replace("-", "−");
}
export function elapsed(seconds) {
  const total = Math.max(0, Math.floor(seconds));
  const h = Math.floor(total / 3600), m = Math.floor((total % 3600) / 60), s = total % 60;
  const pad = (n) => String(n).padStart(2, "0");
  return h ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`;
}
export function duration(seconds) {
  if (seconds === null || seconds === undefined) return "–";
  const rounded = Math.round(seconds);
  if (rounded < 60) return `${rounded} s`;
  if (rounded < 600) return `${Math.floor(rounded / 60)} min ${String(rounded % 60).padStart(2, "0")}`;
  const m = Math.round(seconds / 60);
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, "0")}`;
}
export const percent = (share) => `${(100 * share).toFixed(2)}%`;
export const clamp = (v, a, b) => (v < a ? a : v > b ? b : v);
function niceStep(span, count) {
  const raw = span / Math.max(count, 1);
  const power = 10 ** Math.floor(Math.log10(raw));
  const f = raw / power;
  return (f < 1.5 ? 1 : f < 2.25 ? 2 : f < 3.5 ? 2.5 : f < 7.5 ? 5 : 10) * power;
}
export function niceTicks(low, high, count = 3) {
  const step = niceStep(high - low, count);
  const ticks = [];
  for (let v = Math.ceil(low / step - 1e-9) * step; v <= high + step * 1e-6; v += step) ticks.push(Math.abs(v) < step * 1e-9 ? 0 : +v.toPrecision(12));
  return ticks;
}
/* Decimals needed to write these ticks. */
export function tickDigits(ticks) {
  const step = ticks.length > 1 ? ticks[1] - ticks[0] : 1;
  return [0, 1, 2].find((digits) => Math.abs(step * 10 ** digits - Math.round(step * 10 ** digits)) < 1e-6) ?? 3;
}
export function wall(t) { return new Date((S.t0 + t) * 1000).toLocaleTimeString("en-GB"); }
export function startOf(info) { return info.t0 ? new Date(info.t0 * 1000) : new Date(info.started); }
const HOUR_FORMAT = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit" });
export const LONG_DAY_FORMAT = new Intl.DateTimeFormat("en-GB", { weekday: "long", day: "numeric", month: "long" });
const DAY_FORMAT = new Intl.DateTimeFormat("en-GB", { weekday: "long", day: "numeric", month: "long", year: "numeric" });
const SHORT_DAY_FORMAT = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short" });
/* A board fact's text: each {key} of its value replaced by the local hour of times[key] (Unix seconds),
   {key:day} by its day and hour. */
export function factText(fact) {
  const times = fact.times || {};
  return fact.value.replace(/\{(\w+)(:day)?\}/g, (match, key, day) => {
    if (!(key in times)) return match;
    const date = new Date(times[key] * 1000);
    return day ? `${SHORT_DAY_FORMAT.format(date)} ${HOUR_FORMAT.format(date)}` : HOUR_FORMAT.format(date);
  });
}

/* ------------ trips ---------- */
export function isTrip(info) { return info.kind === "trip"; }
export function tripHour(info) { return HOUR_FORMAT.format(startOf(info)); }
export function tripDay(info) { return DAY_FORMAT.format(startOf(info)); }
export function tripName(info) { return `${SHORT_DAY_FORMAT.format(startOf(info))}, ${tripHour(info)}`; }
/* The polling that went silent in this trip (info.silenced, one entry per episode), in one sentence; "" if none. */
export function silencedText(info) {
  const lost = (info && info.silenced) || [];
  if (!lost.length) return "";
  const from = Math.min(...lost.map((s) => s.from));
  const until = lost.some((s) => s.to === null) ? "the end of the trip" : elapsed(Math.max(...lost.map((s) => s.to)));
  const names = [...new Set(lost.filter((s) => s.kind !== "unsent").map((s) => s.signal || s.request))];
  const parts = [];
  if (names.length) parts.push(`${names.length} polled signal${names.length > 1 ? "s" : ""} went silent (${names.join(", ")})`);
  if (lost.some((s) => s.kind === "unsent")) parts.push("the board could not send its requests");
  return `${parts.join("; ")}, from ${elapsed(from)} to ${until}`;
}
