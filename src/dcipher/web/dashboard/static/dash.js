/* The dashboard: speed and accelerations, gauges, trip computer, chosen tracks. Here, things are only built: values
   are set on each frame by paintFrame (view.js), from the data-* attributes. */

import { S } from "./state.js";
import { $, all, el } from "./dom.js";
import { nameOf, resolve, titleOf, typeOf, unitOf } from "./values.js";
import { ball, bar, BAR_SCALE, figure, gauge, PICK, pickAttrs, statCell, unit, value } from "./gauges.js";
import { render } from "./view.js";
import { setFollow } from "./playback.js";

export const FOLLOWED = [[0, "Whole trip"], [300, "5 min"], [60, "1 min"]]; // s shown by the tracks around the playback
const PICKED_KEY = "dcipher-picked";
const MAX_PICKED = 4;
export function loadPicked() {
  try {
    const saved = JSON.parse(localStorage.getItem(PICKED_KEY) || "null");
    if (Array.isArray(saved)) {
      const valid = saved.filter((key) => Object.hasOwn(PICK, key)).slice(-MAX_PICKED);
      if (valid.length) S.picked = valid;
    }
  } catch {
    // choice kept for this page only
  }
}
export function togglePick(key) {
  const at = S.picked.indexOf(key);
  if (at >= 0) { if (S.picked.length > 1) S.picked.splice(at, 1); }
  else { S.picked.push(key); if (S.picked.length > MAX_PICKED) S.picked.shift(); }
  try { localStorage.setItem(PICKED_KEY, JSON.stringify(S.picked)); } catch { /* same */ }
  const scrolled = $("view").scrollTop;
  render();
  $("view").scrollTop = scrolled;
  const [again] = all(`[data-pick="${key}"]`, $("view"));
  if (again) again.focus({ preventScroll: true });
}
function row(label, node, unitText, tip) {
  return el("div", { "data-tip": tip }, el("dt", { text: label }), el("dd", {}, node, el("small", { text: unitText })));
}
const measureRow = (label, id, tip) => row(label, value(id), unitOf(id), tip || titleOf(id));
function computerCard() {
  return el("section", { class: "card comp" },
    el("div", { class: "g", "data-c": "fuel", "data-tip": `${titleOf("fuel_tank")}, ${BAR_SCALE.fuel_tank[1]} L tank` },
      el("span", { class: "t" }, el("span", { class: "n", text: "Fuel left" }), el("span", {}, el("b", {}, value("fuel_tank")), unit("fuel_tank"))), bar("fuel_tank")),
    el("dl", { class: "rows" },
      row("Range", el("span", { "data-derived": "range", text: "–" }), "km", "Fuel in the tank over the trip computer's average"),
      measureRow("Next oil change", "oil_drain")),
    el("hr"),
    el("dl", { class: "rows" },
      measureRow("Since reset", "trip_km", "Distance since the car's trip computer was reset"),
      measureRow("Average", "trip_l100"), measureRow("Fuel used", "trip_fuel"), measureRow("Average speed", "trip_avg_speed")),
    el("hr"),
    el("dl", { class: "rows" }, measureRow("Odometer", "odometer"), measureRow("Outside", "ambient")));
}

/* ---------------- tracks ---------- */
const LANE_STATS = [["min", "Lowest"], ["med", "Median"], ["mean", "Average"], ["max", "Highest"]];
function lane(key, first) {
  const [a, b] = PICK[key];
  const second = b && resolve(b) ? b : null;
  const name = second
    ? [el("span", { class: "key", text: nameOf(a) }), el("small", { class: "key thin", text: (S.measures[a] || {}).ref === b ? "Target" : nameOf(b) })]
    : [el("span", { text: nameOf(a) }), el("small", { text: unitOf(a) })];
  return el("div", { class: "tr lane", "data-c": typeOf(a) },
    el("div", { class: "nm", "data-tip": titleOf(a) }, ...name),
    el("canvas", { class: "plot", "data-k": "lane", "data-m": second ? `${a},${b}` : a, "data-first": first ? "1" : null }),
    el("span", { class: "st" }, ...LANE_STATS.map(([kind]) => statCell(kind, a))));
}
function followButtons() {
  return el("span", { class: "seg", role: "group", "aria-label": "Time shown" }, ...FOLLOWED.map(([seconds, label]) =>
    el("button", { type: "button", "data-follow": seconds, "aria-pressed": "false", text: label, onclick: () => setFollow(seconds) })));
}
function tracksCard() {
  return el("section", { class: "card tracks" },
    el("div", { class: "tr hd" }, el("span"), followButtons(), el("span", { class: "st" }, ...LANE_STATS.map(([, label]) => el("span", { text: label })))),
    el("div", { class: "lanes" }, ...S.picked.map((key, i) => lane(key, !i))),
    el("div", { class: "tr" }, el("span"), el("canvas", { class: "axis", "data-k": "axis", "aria-hidden": "true" }), el("span", { class: "st" })));
}
export function renderDash(view) {
  const speed = el("button", pickAttrs("speed", "g speed"),
    el("span", { class: "n", text: nameOf("speed") }), el("span", {}, el("b", { class: "big" }, value("speed")), unit("speed")));
  view.append(el("div", { class: "dash" },
    el("section", { class: "card hero" },
      el("div", { class: "top" }, speed, ball()),
      el("div", { class: "bars" }, gauge("rpm"), gauge("power"), gauge("torque"), gauge("boost"))),
    el("section", { class: "card col" }, gauge("pedal"), gauge("load"), gauge("brake"), gauge("clutch")),
    el("section", { class: "card col" }, figure("coolant"), figure("battery", "battery_soc"), figure("fuel_l100", "fuel_lh")),
    computerCard(),
    tracksCard()));
}
