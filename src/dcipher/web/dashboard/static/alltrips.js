/* All trips: the same frame as Stats, with the records, the days and hours of driving, and each trip's consumption. */

import { S } from "./state.js";
import { el } from "./dom.js";
import { clamp, duration, isTrip, LONG_DAY_FORMAT, niceTicks, num, percent, startOf, tripName } from "./formats.js";
import { afterRender } from "./view.js";
import { openMoment } from "./playback.js";
import { distributionCard, emptyCard, kpi, kpiCard, mapCard, overallStats, percentOf, rangesCard } from "./stats.js";

const RECORD_MIN_KM = 3;
const WARM_START_C = 50; // coolant at the start from which the engine is taken as warm
const WEEK_DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
function hoursMinutes(seconds) {
  const s = Math.max(0, Math.round(seconds || 0));
  return `${Math.floor(s / 3600)} h ${String(Math.floor((s % 3600) / 60)).padStart(2, "0")}`;
}
function tripCount(n) { return `${n} trip${n === 1 ? "" : "s"}`; }
const isKnown = (value) => value !== null && value !== undefined;
/* The trips that stand out, one click away. */
export function recordsCard(trips, table) {
  const best = (list, key, sign) => (list.length ? list.reduce((a, b) => (sign * b[key] > sign * a[key] ? b : a)) : null);
  const long = trips.filter((t) => isKnown(t.l100) && t.distance_km >= RECORD_MIN_KM);
  const speed = table.find((r) => r.id === "speed");
  const fastest = speed && trips.find((t) => t.id === speed.max_trip);
  const record = (name, trip, text, unitText, t = 0) => (trip
    ? el("button", { type: "button", onclick: () => openMoment(trip.id, t) },
      el("span", {}, name, el("small", { text: LONG_DAY_FORMAT.format(startOf(trip)) })), el("b", {}, text(trip), " ", el("small", { text: unitText })))
    : null);
  return el("section", { class: "card" }, el("h2", { text: "Records" }), el("div", { class: "recs" },
    record("Longest trip", best(trips, "distance_km", 1), (t) => num(t.distance_km, 1), "km"),
    record("Longest drive", best(trips, "duration_s", 1), (t) => duration(t.duration_s), ""),
    record("Top speed", fastest, () => num(speed.max, 0), "km/h", speed && speed.max_t),
    record("Lowest consumption", best(long, "l100", -1), (t) => num(t.l100, 1), "L/100"),
    record("Highest consumption", best(long, "l100", 1), (t) => num(t.l100, 1), "L/100"),
    record("Coldest start", best(trips.filter((t) => isKnown(t.coolant_start)), "coolant_start", -1), (t) => num(t.coolant_start, 0), "°C")));
}
/* Trips per weekday, then per starting hour, in the browser's time zone. */
export function habitsCard(trips) {
  const days = Array(7).fill(0), hours = Array(24).fill(0);
  for (const trip of trips) {
    const start = startOf(trip);
    days[(start.getDay() + 6) % 7] += 1;
    hours[start.getHours()] += 1;
  }
  const first = hours.findIndex(Boolean), last = hours.findLastIndex(Boolean);
  const chart = (counts, cls, label, tip) => {
    const top = Math.max(...counts, 1);
    return el("div", {}, el("div", { class: `cols ${cls}`, "data-c": "neutral" }, ...counts.map((n, i) => el("i", { style: `height:${percent(n / top)}`, "data-tip": `${tip(i)}: ${tripCount(n)}` }))),
      el("div", { class: `lab ${cls}` }, ...counts.map((_, i) => el("span", { text: label(i) }))));
  };
  return el("section", { class: "card" }, el("h2", { text: "When you drive, trips" }), el("div", { class: "freq" },
    chart(days, "", (i) => WEEK_DAYS[i], (i) => WEEK_DAYS[i]),
    chart(hours.slice(first, last + 1), "h", (i) => ((first + i) % 4 ? "" : `${first + i}h`), (i) => `${first + i}:00 to ${first + i + 1}:00`)));
}
/* Each trip: distance across (each decade as wide as the next, short trips spread out), consumption up; blue for a
   cold start, orange for a warm one. Beyond the scale: held at its edge. */
export function consumptionCard(trips, average) {
  const points = trips.filter((t) => isKnown(t.l100) && t.distance_km >= 0.3);
  if (!points.length) return emptyCard("L/100 by distance");
  const all = points.map((t) => t.l100);
  const low = 2 * Math.floor(Math.min(...all) / 2), high = 2 * Math.ceil(Math.min(Math.max(...all), 2.2 * average) / 2);
  const farthest = Math.max(...points.map((t) => t.distance_km), 10);
  const X = (km) => Math.log(km / 0.3) / Math.log((1.3 * farthest) / 0.3), Y = (l) => 1 - (clamp(l, low, high) - low) / (high - low);
  const plot = el("div", { class: "scatter" },
    ...niceTicks(low, high, 5).map((v) => el("i", { class: "gy", style: `top:${percent(Y(v))}` }, el("span", { text: num(v, 0) }))),
    ...[1, 3, 10, 30, 100, 300, 1000].filter((km) => X(km) < 0.97).map((km) => el("span", { class: "gx", style: `left:${percent(X(km))}`, text: `${km} km` })),
    el("i", { class: "av", style: `top:${percent(Y(average))}` }),
    ...points.map((trip) => {
      const start = isKnown(trip.coolant_start) ? `, coolant ${num(trip.coolant_start, 0)} °C at the start` : "";
      return el("button", { type: "button", "data-c": isKnown(trip.coolant_start) && trip.coolant_start >= WARM_START_C ? "fuel" : "speed", style: `left:${percent(X(trip.distance_km))};top:${percent(Y(trip.l100))}`,
        "aria-label": tripName(trip), "data-tip": `${tripName(trip)}: ${num(trip.distance_km, 1)} km, ${num(trip.l100, 1)} L/100${start}`, onclick: () => openMoment(trip.id, 0) });
    }));
  return el("section", { class: "card" }, el("div", { class: "head" }, el("h2", { text: "L/100 by distance" }),
    el("div", { class: "leg", "data-tip": `Cold: coolant under ${WARM_START_C} °C at the start` }, el("span", { "data-c": "speed", text: "Cold start" }), el("span", { "data-c": "fuel", text: "Warm start" }), el("span", { class: "mean", text: `Average ${num(average, 1)}` }))), plot);
}
/* What the total leaves aside, for the tooltip of the number of trips. */
function leftOut() {
  const stationary = S.sessions.filter((s) => !isTrip(s)).length;
  return stationary ? `Finished trips. Not counted: ${stationary} stationary or empty` : "Finished trips";
}
/* How many trips fell back on the injected quantity, nothing shown when all come from the counter. */
export function injectionNote(sources) {
  const n = (sources || {}).injection || 0;
  return n ? `. ${tripCount(n)} by injected quantity` : "";
}
export async function renderAll(view) {
  const data = await overallStats();
  if (S.scope !== "all") return;
  const k = data.totals;
  if (!k.trips) { view.replaceChildren(el("div", { class: "empty big", text: "No finished trips yet" })); return; }
  let detail = distributionCard(data.table);
  const showDetail = () => { const next = distributionCard(data.table); detail.replaceWith(next); detail = next; };
  view.replaceChildren(el("div", { class: "stats all" },
    kpiCard(
      kpi("Trips", String(k.trips), "", { tip: leftOut() }),
      kpi("Distance", num(k.distance_km, 0), "km", { tip: "From the speed" }),
      kpi("Driving", hoursMinutes(k.moving_s), "", { tip: `Engine running ${hoursMinutes(k.running_s)}` }),
      kpi("Consumption", num(k.l100, 1), "L/100", { tip: `${num(k.fuel_l, 1)} L over ${num(k.fuel_km, 0)} km${injectionNote(k.fuel_sources)}` }),
      kpi("Speed, moving", num(k.avg_speed_moving, 0), "km/h", { tip: "Average speed while moving" }),
      kpi("Time stopped", percentOf(k.idle_s, k.duration_s), "%", { tip: `Engine running, ${hoursMinutes(k.idle_s)}` }),
      kpi("Fuel cut", percentOf(k.cut_s, k.duration_s), "%", { tip: `Engine braking, nothing injected, ${hoursMinutes(k.cut_s)}` }),
      kpi("Eco mode", k.eco_share === null ? "–" : num(100 * k.eco_share, 0), "%", { tip: "Share of the time" })),
    el("div", { class: "duo left" }, detail, recordsCard(data.trips, data.table)),
    el("div", { class: "trio left" }, mapCard(data.heatmap), habitsCard(data.trips), consumptionCard(data.trips, k.l100)),
    rangesCard(data.table, { overall: true, trips: k.trips, onChoose: showDetail })));
  afterRender();
}
