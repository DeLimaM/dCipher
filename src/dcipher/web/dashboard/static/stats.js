/* Statistics of the open trip, or of its selection; the cards shared with All trips (alltrips.js): key figures,
   distribution of the chosen measure, range of each measure, engine map. */

import { S } from "./state.js";
import { api, el, setPressed } from "./dom.js";
import { icon } from "./icons.js";
import { clamp, duration, elapsed, niceTicks, num, percent, tickDigits, tripName } from "./formats.js";
import { nameOf, typeOf, unitOf } from "./values.js";
import { setForces, slicesOf } from "./plot.js";
import { afterRender } from "./view.js";
import { clearSelection, openMoment } from "./playback.js";

const RANGE_ROWS = ["speed", "rpm", "power", "torque", "pedal", "load", "brake", "boost", "fuel_lh", "fuel_l100", "coolant", "battery", "lat_g", "long_g"];
const STOP_SHOWN_S = 3; // shorter ones: a mark too thin to see or to click
const SPEED_COLUMNS = 78;
/* A key figure: its name, its value, and under it how it compares. */
export function kpi(name, text, unitText = "", { tip = "", against = "" } = {}) {
  return el("div", { "data-tip": tip || null }, el("span", { class: "n", text: name }),
    el("b", {}, text, unitText ? el("small", { text: unitText }) : null), against ? el("span", { class: "vs", text: against }) : null);
}
export function kpiCard(...figures) { return el("section", { class: "card kpis" }, ...figures); }
export function percentOf(part, total) { return total && part !== null && part !== undefined ? num((100 * part) / total, 0) : "–"; }
/* A share under 1 % is shown as such, not rounded to 0. */
function shareText(part, total) { return part / total < 0.01 ? "less than 1 %" : `${percentOf(part, total)} %`; }
export function emptyCard(title, cls = "") { return el("section", { class: `card ${cls}` }, el("h2", { text: title }), el("div", { class: "empty", text: "No data" })); }
/* Ticks along an axis; the first and the last stay inside. */
function axisOf(ticks, place, text) {
  return el("div", { class: "ax" }, ...ticks.map((tick) => {
    const at = place(tick);
    return el("span", { class: at < 0.02 ? "first" : at > 0.98 ? "last" : "", style: `left:${percent(at)}`, text: text(tick) });
  }));
}

/* ---------- the trip in time ---------- */
/* Mean speed in columns, then the stops and the injection cuts. A click goes to that moment on the Dashboard. */
export function timelineCard(phases, from, to) {
  const span = Math.max(to - from, 1), { id } = /** @type {import("./state.js").Trip} */ (S.info);
  const total = (kind) => phases.reduce((sum, [, length, phase]) => sum + (phase === kind ? length : 0), 0);
  const speeds = slicesOf("speed", from, to, SPEED_COLUMNS).mean, top = Math.max(...speeds.filter((v) => !Number.isNaN(v)), 1);
  const columns = [...speeds].map((speed, i) => {
    const t = from + (span * i) / SPEED_COLUMNS;
    return el("i", { style: `height:${percent(Number.isNaN(speed) ? 0 : speed / top)}`, "data-tip": `${num(speed, 0)} km/h on average, from ${elapsed(t)}`, onclick: () => openMoment(id, t) });
  });
  const marks = (kind, least) => phases.filter(([, length, phase]) => phase === kind && length >= least).map(([at, length]) =>
    el("i", { style: `left:${percent(at / span)};width:${percent(length / span)}`, "data-tip": `${duration(length)}, at ${elapsed(from + at)}`, onclick: () => openMoment(id, from + at) }));
  const label = (name, kind) => el("span", { class: "nm" }, name, el("small", { text: elapsed(total(kind)) }));
  const step = niceTimeStep(span);
  const ticks = [];
  for (let t = Math.ceil(from / step) * step; t < from + span * 0.97; t += step) ticks.push(t);
  return el("section", { class: "card left" }, el("div", { class: "tl" },
    label("Moving", "moving"), el("div", { class: "cols", "data-c": "speed" }, ...columns),
    label("Stopped", "idle"), el("div", { class: "seq", "data-c": "neutral" }, ...marks("idle", STOP_SHOWN_S)),
    label("Fuel cut", "cut"), el("div", { class: "seq", "data-c": "fuel" }, ...marks("cut", 1)),
    el("span"), axisOf(ticks, (t) => (t - from) / span, elapsed)));
}
function niceTimeStep(span) { return [10, 30, 60, 120, 300, 600, 900, 1800, 3600].find((step) => span / step <= 9) || 7200; }

/* ---------- distribution of the chosen measure ---------- */
/* The server's slices, cut at the top of the scale for a measure whose peaks mean nothing (`clip`). */
function slicesShown(row) {
  const measure = S.measures[row.id], count = row.shape.length, width = (row.max - row.min) / count;
  const kept = measure.clip && measure.range && width > 0 ? clamp(Math.ceil((measure.range[1] - row.min) / width), 1, count) : count;
  return { slices: row.shape.slice(0, kept), low: row.min, width, high: row.min + kept * width };
}
export function distributionCard(table, others) {
  const row = table.find((r) => r.id === S.chosen) || table.find((r) => RANGE_ROWS.includes(r.id));
  if (!row) return emptyCard("Distribution", "det left");
  const { slices, low, width, high } = slicesShown(row);
  const place = (v) => clamp((v - low) / (high - low || 1), 0, 1);
  const top = Math.max(...slices, 1e-9), total = row.shape.reduce((a, b) => a + b, 0) || 1, digits = row.digits;
  const other = others && others.find((r) => r.id === row.id);
  const bars = slices.map((seconds, i) => {
    const from = low + i * width, outside = from + width < row.p05 || from > row.p95;
    return el("i", { class: outside ? "dim" : "", style: `height:${seconds ? `max(2px, ${percent(seconds / top)})` : 0}`,
      "data-tip": `${num(from, digits)} to ${num(from + width, digits)} ${row.unit}: ${shareText(seconds, total)}, ${duration(seconds)}` },
    seconds === top ? el("span", { text: `${percentOf(seconds, total)} %` }) : null);
  });
  const fact = (name, text) => el("div", {}, el("small", { text: name }), el("b", { text }));
  const ticks = high > low ? niceTicks(low, high, 7).filter((v) => place(v) < 0.975) : [low];
  return el("section", { class: "card det left", "data-c": typeOf(row.id) },
    el("div", { class: "head" }, el("div", {}, el("h2", { text: nameOf(row.id) }), el("span", { class: "sub", text: `Share of the time, ${unitOf(row.id)}` })),
      el("div", { class: "facts" }, fact("90 % of the time", `${num(row.p05, digits)} to ${num(row.p95, digits)}`), other ? fact("Median, all trips", num(other.median, digits)) : null)),
    el("div", { class: "hist" }, ...bars,
      el("span", { class: `mark${place(row.median) > 0.8 ? " end" : ""}`, style: `left:${percent(place(row.median))}` }, el("span", { text: `Median ${num(row.median, digits)}` }))),
    axisOf(ticks, place, (v) => num(v, tickDigits(ticks))));
}

/* ---------- range of each measure ---------- */
/* A click on a lowest or a highest value: that instant, in the trip where it happened. */
function extremeButton(row, kind, overall) {
  const text = num(row[kind], row.digits), t = row[`${kind}_t`];
  const trip = overall ? S.sessions.find((s) => s.id === row[`${kind}_trip`]) : S.info;
  if (!trip || t === undefined || t === null) return el("span", { class: "x", text });
  return el("button", { class: "x jump", type: "button", text, "data-tip": overall ? `${tripName(trip)}, at ${elapsed(t)}` : `Go to ${elapsed(t)}`,
    onclick: (event) => { event.stopPropagation(); openMoment(trip.id, t); } });
}
function rangeRow(row, overall, trips, choose) {
  const measure = S.measures[row.id], [from, to] = measure.range || [row.min, row.max];
  const low = Math.min(from, row.min), high = measure.clip ? to : Math.max(to, row.max);
  const place = (v) => clamp((v - low) / (high - low || 1), 0, 1);
  const start = place(row.p05), width = Math.max(place(row.p95) - start, 0.012);
  const partial = overall && row.trips < trips ? `. Recorded in ${row.trips} of ${trips} trips` : "";
  return el("div", { class: "rg", "data-row": row.id, "data-c": typeOf(row.id), onclick: () => choose(row.id) },
    el("button", { type: "button", class: "n", "aria-pressed": "false", "data-tip": `${measure.title}: show its distribution${partial}` }, nameOf(row.id), " ", el("small", { text: unitOf(row.id) })),
    el("span", { class: "bar", "data-tip": `90 % of the time between ${num(row.p05, row.digits)} and ${num(row.p95, row.digits)}, median ${num(row.median, row.digits)}` },
      el("i", { style: `left:${percent(Math.min(start, 1 - width))};width:${percent(width)}` }), el("i", { class: "mid", style: `left:${percent(place(row.median))}` })),
    extremeButton(row, "min", overall), el("span", { class: "m", text: num(row.mean, row.digits) }), extremeButton(row, "max", overall));
}
/* The rows choose the measure of the distribution card, kept from one page to the other. */
export function rangesCard(table, { overall = false, trips = 1, onChoose }) {
  const rows = new Map(table.map((r) => [r.id, r]));
  const choose = (id) => { S.chosen = id; mark(); onChoose(); };
  const lines = RANGE_ROWS.filter((id) => rows.has(id)).map((id) => rangeRow(rows.get(id), overall, trips, choose));
  const mark = () => lines.forEach((line) => {
    line.classList.toggle("on", line.dataset.row === S.chosen);
    setPressed(line.firstChild, line.dataset.row === S.chosen);
  });
  mark();
  return el("section", { class: "card rangec" },
    el("div", { class: "rg hd" }, el("span"), el("span", { text: "Usual range and median" }), el("span", { text: "Lowest" }), el("span", { text: "Average" }), el("span", { text: "Highest" })),
    ...lines);
}

/* ---------- engine map ---------- */
export function mapCard(heat) {
  if (!heat) return emptyCard("Engine map");
  const [, quantity, unitText] = /^(.*) \((.*)\)$/.exec(heat.y_label) || [null, heat.y_label, ""];
  const rows = heat.cells.length, used = heat.cells.flatMap((line) => line.map((seconds, x) => (seconds ? x + 1 : 0)));
  const columns = Math.max(...used, 1), total = heat.cells.flat().reduce((a, b) => a + b, 0);
  const right = columns * heat.x_step, high = heat.y_min + rows * heat.y_step, digits = heat.y_step < 0.5 ? 2 : 0;
  const cells = heat.cells.flatMap((line, y) => line.map((seconds, x) => (seconds
    ? el("i", { style: `grid-area:${rows - y}/${x + 1};opacity:${(0.16 + 0.84 * (seconds / heat.max) ** 0.35).toFixed(2)}`,
      "data-tip": `${num(x * heat.x_step, 0)} to ${num((x + 1) * heat.x_step, 0)} rpm, ${num(heat.y_min + y * heat.y_step, digits)} to ${num(heat.y_min + (y + 1) * heat.y_step, digits)} ${unitText}: ${shareText(seconds, total)}, ${duration(seconds)}` })
    : null)));
  const yTicks = niceTicks(heat.y_min, high, 4);
  return el("section", { class: "card", "data-c": "rpm" }, el("h2", { text: `${quantity} by engine speed`, "data-tip": `Time spent, ${unitText} by rpm: the stronger, the longer` }),
    el("div", { class: "map" },
      el("div", { class: "ya" }, ...yTicks.map((v) => el("span", { style: `bottom:${percent((v - heat.y_min) / (high - heat.y_min))}`, text: num(v, tickDigits(yTicks)) }))),
      el("div", { class: "cells", style: `grid-template-columns:repeat(${columns},1fr);grid-template-rows:repeat(${rows},1fr)` }, ...cells),
      axisOf(niceTicks(0, right, 4), (v) => v / right, (v) => num(v, 0))));
}

/* ---------- forces and driving ---------- */
function forcesCard(gg, table) {
  const side = table.find((r) => r.id === "lat_g"), ahead = table.find((r) => r.id === "long_g");
  if (!gg || !side || !ahead) return emptyCard("Forces");
  const canvas = el("canvas", { "data-k": "forces", role: "img", "aria-label": "Forces on the car",
    "data-tip": `Time spent, by where the weight went: braking at the top, left turns on the right. 95 % of it inside ${num(gg.p95, 2)} g, the dark circle` });
  setForces(canvas, gg);
  const most = (name, g) => el("div", {}, el("span", { text: name }), el("b", { text: `${num(Math.max(g, 0), 2)} g` }));
  return el("section", { class: "card" }, el("h2", { text: "Forces" }), canvas,
    el("div", { class: "four" }, most("Forward", ahead.max), most("Left", side.max), most("Braking", -ahead.min), most("Right", -side.min)));
}
/* What the driver did: stops, clutch presses on the floor switch, reverse gear. */
export function drivingCard(k) {
  const known = (count) => (count === null || count === undefined ? "–" : String(count));
  const km = k.distance_km >= 1 ? k.distance_km : null;
  const perKm = (count) => (!count || !km ? "" : `. ${num(count / km, 1)} per km`);
  const line = (name, text, unitText, tip) => el("div", { "data-tip": tip }, el("span", { text: name }), el("b", {}, text, unitText ? el("small", { text: unitText }) : null));
  return el("section", { class: "card" }, el("h2", { text: "Driving" }), el("div", { class: "acts" },
    line("Stops", String(k.stops), "", `Stopped 5 s or more after moving${perKm(k.stops)}`),
    line("Distance between stops", k.stops && km ? num(km / k.stops, 1) : "–", "km", "Distance ÷ number of stops"),
    line("Longest stop", k.longest_idle_s ? duration(k.longest_idle_s) : "–", "", "Stopped with the engine running"),
    line("Clutch presses", known(k.clutch_presses), "", `Pressed to the floor${perKm(k.clutch_presses)}`),
    line("Clutch held down", k.clutch_s === null ? "–" : elapsed(k.clutch_s), "", `${percentOf(k.clutch_s, k.duration_s)} % of the time`),
    line("Reverse", known(k.reverse_count), k.reverse_count === 1 ? "time" : "times", "Times reverse gear was engaged")));
}

/* ---------- the open trip ---------- */
/* Where a trip's fuel comes from: the 66A counter, or the injected quantity for trips without it. */
export function tripFuelTip(k) {
  const via = { counter: ", from the 66A counter", injection: ", from the injected quantity" }[k.fuel_source] || "";
  const litres = k.fuel_calc_l !== null && k.fuel_calc_l !== undefined ? `. ${num(k.fuel_calc_l, 2)} L` : "";
  const computer = k.trip_fuel_delta !== null && k.trip_fuel_delta !== undefined ? `. Trip computer: ${num(k.trip_fuel_delta, 1)} L` : "";
  return `Fuel used ÷ distance${via}${litres}${computer}`;
}
/* The totals of all trips, to compare with: asked once per list of trips. */
export async function overallStats() {
  const key = S.sessionsKey;
  if (!S.overall || S.overall.key !== key) S.overall = { key, data: await api("/api/overall") };
  return S.overall.data;
}
function tripKpis(k, all) {
  const on = (text) => (all && all.trips ? `${text} on all trips` : all ? "" : "\u00a0"); // the line is there before its text
  const computer = k.trip_km_delta !== null && k.trip_km_delta !== undefined ? `. Trip computer: ${num(k.trip_km_delta, 1)} km` : "";
  const eco = (share) => (share === null || share === undefined ? "–" : num(100 * share, 0));
  const a = all || {};
  return [
    kpi("Distance", num(k.distance_km, 1), "km", { tip: `From the speed${computer}` }),
    kpi("Duration", duration(k.duration_s), "", { tip: `Engine running ${duration(k.running_s)}` }),
    kpi("Consumption", num(k.l100_calc, 1), "L/100", { tip: tripFuelTip(k), against: on(num(a.l100, 1)) }),
    kpi("Speed, moving", num(k.avg_speed_moving, 0), "km/h", { tip: "Average speed while moving", against: on(num(a.avg_speed_moving, 0)) }),
    kpi("Time stopped", percentOf(k.idle_s, k.duration_s), "%", { tip: `Engine running, ${duration(k.idle_s)}`, against: on(percentOf(a.idle_s, a.duration_s)) }),
    kpi("Fuel cut", percentOf(k.cut_s, k.duration_s), "%", { tip: `Engine braking, nothing injected, ${duration(k.cut_s)}`, against: on(percentOf(a.cut_s, a.duration_s)) }),
    kpi("Eco mode", eco(k.eco_share), "%", { tip: "Share of the time", against: on(eco(a.eco_share)) }),
  ];
}
/** @param {import("./state.js").Span} selection */
function selectionKpi([from, to]) {
  return el("button", { type: "button", class: "selected", "data-tip": "These figures cover the selection only. Click to clear it", onclick: clearSelection },
    el("span", { class: "n", text: "Selection" }), el("b", {}, `${elapsed(from)} to ${elapsed(to)}`, icon("x")));
}
export async function renderTripStats(view) {
  const { id } = /** @type {import("./state.js").Trip} */ (S.info), { sel } = S;
  const scope = sel ? `?from=${sel[0]}&to=${sel[1]}` : "";
  const data = await api(`/api/session/${encodeURIComponent(id)}/stats${scope}`);
  const stale = () => S.page !== "stats" || S.scope === "all" || !S.info || S.info.id !== id || S.sel !== sel;
  if (stale()) return;
  const k = data.kpis;
  let all = S.overall && S.overall.key === S.sessionsKey ? S.overall.data : null;
  const kpis = () => kpiCard(sel ? selectionKpi(sel) : null, ...tripKpis(k, all && all.totals));
  const distribution = () => distributionCard(data.table, all && all.table);
  const figures = kpis();
  let detail = distribution();
  const showDetail = () => { const next = distribution(); detail.replaceWith(next); detail = next; };
  view.replaceChildren(el("div", { class: "stats" }, figures, timelineCard(data.phases || [], data.from, data.to), detail,
    el("div", { class: "trio left" }, mapCard(data.heatmap), forcesCard(data.gg, data.table), drivingCard(k)),
    rangesCard(data.table, { onChoose: showDetail })));
  afterRender();
  if (all) return;
  all = await overallStats().catch(() => ({ totals: {}, table: [] })); // the page stands without the comparison
  if (stale()) return;
  figures.replaceWith(kpis());
  showDetail();
}
