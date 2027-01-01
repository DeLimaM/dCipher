// Cards of Stats (stats.js) and of All trips (alltrips.js).
import assert from "node:assert/strict";
import { test } from "node:test";
import { load, S, serve } from "./page.mjs";

const { distributionCard, drivingCard, mapCard, rangesCard, timelineCard, tripFuelTip } = await load("stats");
const { consumptionCard, habitsCard, injectionNote, recordsCard } = await load("alltrips");
const { definePages } = await load("view");

/* Clicking an instant opens its trip there: the trip and the time that the dashboard is then drawn for. */
let opened;
definePages({ dash: { draw: () => { opened = [S.info.id, S.t]; }, transport: true } });
const trips = ["far", "cold", "long", "eco"];
serve(Object.fromEntries(trips.map((id) => [`/api/session/${id}/data`, {
  session: { id, started: "2026-11-16T08:00:00Z", kind: "trip" }, signals: { rpm: { t: [0, 600_000], p: 0, v: [0, 0] } }, catalog: {}, t0: 0,
}])));
const openedBy = async (click) => {
  opened = null;
  click();
  while (!opened) await new Promise(setImmediate);
  return opened;
};
const tip = (node) => node.attributes["data-tip"];
const style = (node) => node.attributes.style;

test("trip in time: mean speed in columns, stops and injection cuts at their place, a click goes there", async () => {
  Object.assign(S, { info: { id: "trip" }, catalog: {}, duration: 200, measures: { speed: { sources: [{ s: "spd" }] } } });
  S.data = { spd: { t: Array.from({ length: 201 }, (_, i) => i), v: Array.from({ length: 201 }, (_, i) => (i < 40 ? 0 : 50)) } };
  const phases = [[0, 40, "idle"], [40, 100, "moving"], [140, 10, "none"], [150, 20, "cut"], [170, 2, "idle"]];
  const card = timelineCard(phases, 0, 200);
  const columns = card.classed("cols")[0].children;
  assert.equal(style(columns[0]), "height:0.00%");
  assert.equal(style(columns.at(-1)), "height:100.00%");
  const [idle, cut] = card.classed("seq").map((row) => row.children);
  assert.deepEqual(idle.map(style), ["left:0.00%;width:20.00%"]); // the 2 s stop is too short to show
  assert.deepEqual(cut.map(style), ["left:75.00%;width:10.00%"]);
  assert.deepEqual(await openedBy(() => cut[0].listeners.click()), ["trip", 150]);
  assert.match(card.classed("nm").map((n) => n.text()).join(" "), /Moving1:40 Stopped0:42 Fuel cut0:20/);
  // A selection: times and clicks are those of the trip, not of the selection.
  assert.deepEqual(await openedBy(() => timelineCard([[0, 10, "idle"]], 100, 110).classed("seq")[0].children[0].listeners.click()), ["trip", 100]);
});

const line = (id, extra = {}) => ({ id, unit: "km/h", digits: 0, min: 0, max: 100, mean: 40, median: 30, p05: 0, p95: 90, min_t: 5, max_t: 60, shape: [30, 10, 0, 20], ...extra });

test("distribution: a column per slice, the longest named, what is out of the usual range paler", () => {
  S.measures = { speed: { title: "Speed", unit: "km/h", type: "speed" }, fuel_l100: { title: "Consumption", unit: "L/100 km", type: "fuel", clip: true, range: [0, 50] } };
  S.chosen = "speed";
  const card = distributionCard([line("speed", { p05: 26 })], [line("speed", { median: 44 })]);
  const bars = card.classed("hist")[0].children.slice(0, 4);
  assert.deepEqual(bars.map(style), ["height:max(2px, 100.00%)", "height:max(2px, 33.33%)", "height:0", "height:max(2px, 66.67%)"]);
  assert.deepEqual(bars.map((b) => b.className), ["dim", "", "", ""]);
  assert.equal(bars[0].text(), "50 %");
  assert.equal(tip(bars[3]), "75 to 100 km/h: 33 %, 20 s");
  assert.match(card.text(), /90 % of the time26 to 90Median, all trips44/);
  // Beyond the scale of a clipped measure: left out. A measure the trip lacks: the first one it has.
  S.chosen = "torque";
  const clipped = distributionCard([line("fuel_l100")]);
  assert.equal(clipped.classed("hist")[0].children.length, 2 + 1);
  assert.equal(distributionCard([]).classed("empty").length, 1);
});

test("ranges: the usual range and the median on the scale, a row chooses its measure, an extreme opens its instant", async () => {
  S.measures = { speed: { title: "Speed", unit: "km/h", type: "speed", range: [0, 100], sources: [] }, rpm: { title: "Engine speed", unit: "rpm", type: "rpm" } };
  S.sessions = [{ id: "far", started: "2026-11-16T08:00:00Z" }];
  S.chosen = "speed";
  let chosen = 0;
  const card = rangesCard([line("rpm"), line("speed"), line("rail")], { onChoose: () => { chosen += 1; } });
  const rows = card.classed("rg").slice(1);
  assert.deepEqual(rows.map((r) => r.attributes["data-row"]), ["speed", "rpm"]); // our order; rail is not shown
  const [usual, median] = rows[0].classed("bar")[0].children;
  assert.deepEqual([style(usual), style(median)], ["left:0.00%;width:90.00%", "left:30.00%"]);
  rows[1].listeners.click();
  assert.deepEqual([S.chosen, chosen], ["rpm", 1]);
  assert.deepEqual(await openedBy(() => rows[0].classed("x")[1].listeners.click({ stopPropagation() {} })), ["trip", 60]);
  const all = rangesCard([line("speed", { trips: 2, max_trip: "far", min_trip: "gone" })], { overall: true, trips: 3, onChoose() {} }).classed("rg")[1];
  assert.match(tip(all.children[0]), /Recorded in 2 of 3 trips/);
  assert.deepEqual(all.classed("x").map((x) => x.tag), ["span", "button"]); // its trip is no longer there: no link
  assert.deepEqual(await openedBy(() => all.classed("x")[1].listeners.click({ stopPropagation() {} })), ["far", 60]);
});

test("engine map: one cell per time spent, the longest the strongest", () => {
  const card = mapCard({ x_step: 250, y_min: -50, y_step: 50, y_label: "Torque (Nm)", max: 30, cells: [[0, 30, 0], [0, 0, 10], [0, 0, 0]] });
  const cells = card.classed("cells")[0].children;
  assert.deepEqual(cells.map(style), ["grid-area:3/2;opacity:1.00", "grid-area:2/3;opacity:0.73"]);
  assert.equal(tip(cells[0]), "250 to 500 rpm, −50 to 0 Nm: 75 %, 30 s");
  assert.equal(mapCard(null).classed("empty").length, 1);
});

test("driving: a dash without the frame, no distance per stop without a stop", () => {
  const k = { stops: 0, distance_km: 5, longest_idle_s: 0, clutch_presses: null, clutch_s: null, reverse_count: 1, duration_s: 60 };
  assert.deepEqual(drivingCard(k).classed("acts")[0].children.map((n) => n.children[1].text()), ["0", "–km", "–", "–", "–", "1time"]);
});

const trip = (id, iso, km, extra = {}) => ({ id, started: iso, t0: Date.parse(iso) / 1000, distance_km: km, duration_s: 600, l100: 6, coolant_start: 20, ...extra });

test("habits: trips per weekday and per starting hour, from the first hour to the last", () => {
  // Local time: built from local components, so the test holds in any time zone.
  const at = (day, hour) => new Date(2026, 10, 16 + day, hour, 10).toISOString();
  const [days, hours] = habitsCard([trip("a", at(0, 8), 2), trip("b", at(0, 8), 6), trip("c", at(6, 18), 2)]).classed("cols").map((c) => c.children);
  assert.deepEqual(days.map(style).filter((s) => s !== "height:0.00%"), ["height:100.00%", "height:50.00%"]);
  assert.equal(tip(days[0]), "Mon: 2 trips");
  assert.equal(hours.length, 11);
  assert.deepEqual([tip(hours[0]), tip(hours.at(-1))], ["8:00 to 9:00: 2 trips", "18:00 to 19:00: 1 trip"]);
});

test("consumption by distance: one point per trip with a known consumption, blue when cold, held at the edge", async () => {
  const card = consumptionCard([
    trip("cold", "2026-11-16T08:00:00Z", 4, { l100: 5 }),
    trip("warm", "2026-11-16T09:00:00Z", 16, { coolant_start: 80, l100: 30 }),
    trip("unknown", "2026-11-16T10:00:00Z", 1, { coolant_start: null }),
    trip("short", "2026-11-16T11:00:00Z", 0.1),
    trip("nofuel", "2026-11-16T12:00:00Z", 5, { l100: null }),
  ], 6.5);
  const points = card.tagged("button");
  assert.deepEqual(points.map((p) => p.attributes["data-c"]), ["speed", "fuel", "speed"]);
  assert.match(style(points[1]), /top:0\.00%$/); // 30 L/100, above the scale
  assert.match(tip(points[0]), /: 4\.0 km, 5\.0 L\/100, coolant 20 °C at the start$/);
  assert.deepEqual(await openedBy(() => points[0].listeners.click()), ["cold", 0]);
  assert.equal(consumptionCard([], null).classed("empty").length, 1);
});

test("records: longest, top speed at its instant, consumption over 3 km only, coldest start", async () => {
  const card = recordsCard([
    trip("long", "2026-11-16T08:00:00Z", 12, { l100: 7 }),
    trip("short", "2026-11-16T09:00:00Z", 1, { l100: 2, coolant_start: 5 }),
    trip("eco", "2026-11-16T10:00:00Z", 4, { l100: 4.5, duration_s: 900 }),
  ], [{ id: "speed", max: 96, max_trip: "long", max_t: 321 }]);
  const records = card.tagged("button");
  assert.deepEqual(records.map((r) => r.tagged("b")[0].text()), ["12.0 km", "15 min ", "96 km/h", "4.5 L/100", "7.0 L/100", "5 °C"]);
  assert.deepEqual(await openedBy(() => records[2].listeners.click()), ["long", 321]);
  assert.deepEqual(await openedBy(() => records[3].listeners.click()), ["eco", 0]);
});

test("fuel source in the tooltips: the 66A counter first, the injected quantity counted when used", () => {
  assert.equal(tripFuelTip({ fuel_source: "counter", fuel_calc_l: 1.234, trip_fuel_delta: 0.4 }), "Fuel used ÷ distance, from the 66A counter. 1.23 L. Trip computer: 0.4 L");
  assert.equal(tripFuelTip({ fuel_source: "injection", trip_fuel_delta: null }), "Fuel used ÷ distance, from the injected quantity");
  assert.equal(tripFuelTip({ fuel_source: null }), "Fuel used ÷ distance");
  assert.deepEqual([{ counter: 3 }, undefined, { counter: 2, injection: 1 }, { injection: 2 }].map(injectionNote),
    ["", "", ". 1 trip by injected quantity", ". 2 trips by injected quantity"]);
});
