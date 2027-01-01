/* Gauges of the dashboard: one form for all of them, a figure and its bar, plus the ball of the accelerations and the
   figures with their last minute. Here, things are built, then painted on each frame (paintBar, paintBall). */

import { S } from "./state.js";
import { el, setHidden, setStyle } from "./dom.js";
import { drawing, icon } from "./icons.js";
import { clamp, num, percent } from "./formats.js";
import { measureAt, nameOf, resolve, titleOf, typeOf, unitOf } from "./values.js";

// What a click on a gauge puts on the tracks: one measure, or two of the same unit (solid line, then dots).
export const PICK = {
  speed: ["speed"], rpm: ["rpm"], power: ["power"], torque: ["torque", "requested_torque"], boost: ["boost", "boost_sp"], coolant: ["coolant"],
  g: ["lat_g", "long_g"], clutch: ["clutch"], brake: ["brake"], pedal: ["pedal", "load"], load: ["load"], fuel_l100: ["fuel_l100"], battery: ["battery"],
};
/* Ends of the bars: fixed, so that a bar means the same thing from one trip to the next. */
export const BAR_SCALE = {
  rpm: [0, 5000], power: [-20, 90], torque: [-60, 240], boost: [0, 1.6], fuel_tank: [0, 50],
  pedal: [0, 100], load: [0, 100], brake: [0, 100], clutch: [0, 100],
};
export const value = (id) => el("span", { "data-val": id, text: "–" });
export const unit = (id) => el("small", { text: unitOf(id) });
/* A gauge is a button: it adds its track, or removes it. */
export function pickAttrs(key, cls) {
  const on = S.picked.includes(key);
  return { type: "button", class: `${cls}${on ? " on" : ""}`, "data-pick": key, "data-c": typeOf(PICK[key][0]), "aria-pressed": on ? "true" : "false", "data-tip": `${titleOf(PICK[key][0])}. Click: ${on ? "remove" : "add"} its track` };
}
/* Beyond a threshold of the catalogue, a sign beside the name. */
function alertMark(id) {
  const m = S.measures[id] || {};
  if (m.warn === undefined && m.crit === undefined && m.low === undefined) return null;
  return el("span", { class: "alertmark", "data-alert": id, hidden: true }, icon("warn"));
}
/* The bar starts at zero; a mark shows zero when it is not at the left end, another one the setpoint. */
export function bar(id, target) {
  const [low, high] = BAR_SCALE[id];
  return el("span", { class: "bar", "data-bar": id }, el("i"),
    low < 0 ? el("i", { class: "zero", style: `left:${percent(-low / (high - low))}` }) : null,
    target ? el("i", { class: "goal", "data-goal": target, "data-of": id }) : null);
}
export function gauge(key) {
  const target = (S.measures[key] || {}).ref;
  return el("button", pickAttrs(key, "g"),
    el("span", { class: "t" }, el("span", { class: "n", text: nameOf(key) }), el("span", {}, el("b", {}, value(key)), unit(key))),
    bar(key, target && resolve(target) ? target : null));
}
export function paintBar(node, id, t) {
  const [low, high] = BAR_SCALE[id], share = (v) => clamp((v - low) / (high - low), 0, 1);
  const zero = share(0), reached = measureAt(id, t), end = reached === null ? zero : share(reached);
  const fill = node.firstElementChild;
  setStyle(fill, "left", percent(Math.min(zero, end)));
  setStyle(fill, "width", percent(Math.abs(end - zero)));
  fill.classList.toggle("neg", reached !== null && reached < 0);
}
export function paintGoal(node, id, t) {
  const [low, high] = BAR_SCALE[node.dataset.of], target = measureAt(id, t);
  setHidden(node, target === null);
  if (target !== null) setStyle(node, "left", percent(clamp((target - low) / (high - low), 0, 1)));
}
/* A figure and its last minute; `more`: a second measure, small, beside the name. */
export function figure(key, more) {
  return el("button", pickAttrs(key, "fig"),
    el("span", { class: "n" }, el("span", {}, nameOf(key), alertMark(key)), more ? el("span", {}, value(more), ` ${unitOf(more)}`) : null),
    el("b", {}, value(key), unit(key)),
    el("canvas", { "data-k": "recent", "data-m": key, "aria-hidden": "true" }));
}
/* Where the weight goes, against the acceleration: braking throws the ball up, forwards, a left turn to the right. The
   last three seconds trail behind; it stays inside the disc beyond BALL_G. */
const BALL_G = 1, BALL_REACH = 43, TRAIL_S = 3;
export function ball() {
  const node = el("button", { ...pickAttrs("g", "ball"), "data-ball": "1", "aria-label": "Accelerations",
    "data-tip": `Where the weight goes, last ${TRAIL_S} seconds: up when braking, right in a left turn. Inner ring: ${BALL_G / 2} g, edge: ${BALL_G} g. Click: add or remove their track` });
  node.append(drawing('<svg viewBox="-50 -50 100 100" aria-hidden="true"><circle class="disc" r="50"/><circle class="ring" r="25"/><path class="trail"/><circle class="me" r="7"/></svg>'));
  return node;
}
/* A measure around t, without what shakes the car: the road and the wheels move the sensor as much as gentle driving
   does. The mean of BALL_STEADY seconds on both sides, less and less of those further away: no delay, as the trip is
   already recorded. The statistics count the same (`TripSeries.counted`). */
const BALL_STEADY = 0.5, BALL_STEP = 0.05;
function steadyAt(id, t) {
  if (measureAt(id, t) === null) return null;
  const reach = Math.round(BALL_STEADY / BALL_STEP);
  let sum = 0, total = 0;
  for (let i = 1 - reach; i < reach; i++) {
    const value = measureAt(id, Math.max(0, t + i * BALL_STEP)), weight = reach - Math.abs(i);
    if (value === null) continue;
    sum += weight * value;
    total += weight;
  }
  return sum / total;
}
export function ballAt(t) {
  const lat = steadyAt("lat_g", t), long = steadyAt("long_g", t);
  if (lat === null || long === null) return null;
  const x = (lat / BALL_G) * 50, y = (long / BALL_G) * 50, far = Math.hypot(x, y);
  const k = far > BALL_REACH ? BALL_REACH / far : 1;
  return [x * k, y * k];
}
export function paintBall(node, t) {
  const now = ballAt(t), point = node.querySelector(".me");
  point.setAttribute("visibility", now ? "visible" : "hidden");
  let trail = "";
  if (now) {
    point.setAttribute("cx", now[0].toFixed(2));
    point.setAttribute("cy", now[1].toFixed(2));
    for (let back = TRAIL_S; back >= 0; back -= 0.25) {
      const at = ballAt(t - back);
      if (at) trail += `${trail ? "L" : "M"}${at[0].toFixed(1)} ${at[1].toFixed(1)}`;
    }
  }
  node.querySelector(".trail").setAttribute("d", trail);
}
/* The car's own trip computer since its last reset; the range is computed, the car keeps its own to itself. */
export function range(litres, l100) { return litres === null || !l100 ? null : (litres / l100) * 100; }
export const DERIVED = { range: (t) => num(range(measureAt("fuel_tank", t), measureAt("trip_l100", t)), 0) };
export function statCell(kind, id) {
  const spec = `${kind}:${id}`;
  if (kind === "med" || kind === "mean") return el("span", { class: kind, "data-st": spec, text: "–" });
  return el("button", { type: "button", class: "jump", "data-st": spec, "data-tip": "Go to that moment", text: "–" });
}
