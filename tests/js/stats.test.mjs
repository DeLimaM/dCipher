// Stats page cards (stats.js), run in Node over base.js with a minimal DOM: enough to build and read elements.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

class Node {
  constructor(tag) { Object.assign(this, { tag, className: "", textContent: "", attributes: {}, children: [], listeners: {} }); }
  setAttribute(key, value) { this.attributes[key] = value; }
  getAttribute(key) { return this.attributes[key]; }
  addEventListener(type, fn) { this.listeners[type] = fn; }
  append(...nodes) { this.children.push(...nodes); }
  cloneNode() { return new Node(this.tag); }
  get content() { return { firstChild: new Node("svg") }; }
  set innerHTML(_) {}
  /* Every descendant whose class list holds `name`. */
  all(name) {
    const found = [];
    for (const child of this.children) {
      if (!(child instanceof Node)) continue;
      if (child.className.split(" ").includes(name)) found.push(child);
      found.push(...child.all(name));
    }
    return found;
  }
  text() { return this.textContent + this.children.map((c) => (c instanceof Node ? c.text() : String(c))).join(""); }
}
const web = new URL("../../src/dcipher/web/dashboard/static/", import.meta.url);
const listeners = { addEventListener() {} };
const document = { ...listeners, getElementById: () => null, createElement: (tag) => new Node(tag) };
const context = vm.createContext({ document, ...listeners, Intl, Date });
for (const name of ["base.js", "stats.js"]) vm.runInContext(readFileSync(new URL(name, web), "utf8"), context, { filename: name });
const run = (expression) => vm.runInContext(expression, context);
run("var clamp = (v, a, b) => (v < a ? a : v > b ? b : v);"); // from plot.js

test("trip in time: one bar per run, gaps left empty, stops of 30 s and more named, totals in the header", () => {
  const opened = [];
  run("S").info = { id: "trip" };
  context.openMoment = (id, t) => opened.push([id, t]);
  const card = run("barcodeCard")([[0, 40, "idle"], [40, 100, "moving"], [140, 10, "none"], [150, 20, "cut"], [170, 30, "off"]], 0, 200);
  assert.equal(card.all("bc")[0].children.length, 4);
  const idle = card.all("bc")[0].all("idle")[0];
  assert.equal(idle.attributes.style, "left:0.000%;width:20.000%");
  idle.listeners.click();
  assert.deepEqual(opened, [["trip", 0]]);
  assert.deepEqual(card.all("bcs")[0].children.map((n) => n.textContent), ["40 s"]);
  assert.match(card.all("bck").map((n) => n.text()).join(" | "), /moving 01:40 \| idle 00:40 \| fuel cut 00:20/);
  // A selection: times and clicks are those of the trip, not of the selection.
  const part = run("barcodeCard")([[0, 10, "moving"]], 300, 310);
  part.all("bc")[0].all("moving")[0].listeners.click();
  assert.deepEqual(opened[1], ["trip", 300]);
});

test("speed: one column per 5 km/h, the first in grey, the mean when moving dashed", () => {
  const card = run("speedCard")([30, 10, 0, 20], 12);
  const columns = card.all("c");
  assert.equal(columns.length, 4);
  assert.equal(columns[0].className, "c stop");
  assert.equal(columns[0].children[0].attributes.style, "height:100.0%");
  assert.equal(card.all("avg")[0].attributes.style, "left:60.00%");
  assert.match(columns[3].attributes["data-tip"], /^15–20 km\/h · 20 s · 33%$/);
  assert.equal(run("speedCard")([], null).all("empty").length, 1);
});

const trip = (id, iso, km, extra = {}) => ({ id, started: iso, t0: Date.parse(iso) / 1000, distance_km: km, duration_s: 600, l100: 6, coolant_start: 20, ...extra });

test("week: trips of the same weekday and hour share a disc, the click opens the longest", () => {
  const opened = [];
  context.openMoment = (id, t) => opened.push([id, t]);
  // Local time: built from local components, so the test holds in any time zone.
  const at = (day, hour) => new Date(2026, 10, 16 + day, hour, 10).toISOString();
  const card = run("weekCard")([trip("a", at(0, 8), 2), trip("b", at(0, 8), 6), trip("c", at(6, 18), 2)]);
  const discs = card.all("on");
  assert.equal(discs.length, 2);
  assert.match(discs[0].attributes["data-tip"], /^Mon 8h · 2 trips · 8\.0 km · click: open the longest$/);
  assert.equal(discs[0].children[0].attributes.style, "--d:1.00");
  assert.equal(discs[1].children[0].attributes.style, "--d:0.50");
  discs[0].listeners.click();
  assert.deepEqual(opened, [["b", 0]]);
  // Hours 8 to 18 shown: 11 columns per day, at least WEEK_HOURS_MIN.
  assert.equal(card.all("wc").length, 7 * 11);
  assert.equal(run("weekCard")([]).all("empty").length, 1);
});

test("trips cloud: one disc per trip with a known consumption, colder darker, the mean dashed", () => {
  const card = run("tripsCard")([
    trip("cold", "2026-11-16T08:00:00Z", 4, { coolant_start: 10 }),
    trip("warm", "2026-11-16T09:00:00Z", 16, { coolant_start: 80, l100: 30 }),
    trip("unknown", "2026-11-16T10:00:00Z", 1, { coolant_start: null }),
    trip("short", "2026-11-16T11:00:00Z", 0.1),
    trip("nofuel", "2026-11-16T12:00:00Z", 5, { l100: null }),
  ], 6.5);
  const points = card.all("pt");
  assert.equal(points.length, 3);
  const style = (id) => points.find((p) => p.attributes["data-tip"].includes(id === "warm" ? "16.0 km" : id === "cold" ? "4.0 km" : "1.0 km")).attributes.style;
  assert.match(style("cold"), /left:50\.00%;bottom:33\.33%;.*--a:0\.95/);
  assert.match(style("warm"), /left:100\.00%;bottom:100\.00%;.*--a:0\.35/);
  assert.equal(card.all("unknown").length, 1);
  assert.match(points.find((p) => p.attributes.style.includes("left:100")).attributes["data-tip"], /above the scale/);
  assert.equal(card.all("avgl")[0].attributes.style, "bottom:36.11%");
});

test("records: longest, top speed at its instant, consumption over 3 km only, coldest start", () => {
  const opened = [];
  context.openMoment = (id, t) => opened.push([id, t]);
  run("S").sessions = [];
  const row = run("recordsRow")([
    trip("long", "2026-11-16T08:00:00Z", 12, { l100: 7 }),
    trip("short", "2026-11-16T09:00:00Z", 1, { l100: 2, coolant_start: 5 }),
    trip("eco", "2026-11-16T10:00:00Z", 4, { l100: 4.5, duration_s: 900 }),
  ], [{ id: "speed", max: 96, max_trip: "long", max_t: 321 }]);
  assert.deepEqual(row.children.map((r) => r.all("big")[0].textContent), ["12.0", "15 min", "96", "4.5", "7.0", "5"]);
  // The comma after the weekday depends on the ICU version of Node.
  const day = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short" }).format(new Date("2026-11-16T08:00:00Z"));
  const tip = row.children[2].attributes["data-tip"].replace(/\d\d:00/, "HH:00");
  assert.equal(tip, `Top speed · ${day} · HH:00 · click: open it`);
  row.children[2].listeners.click();
  row.children[3].listeners.click();
  assert.deepEqual(opened, [["long", 321], ["eco", 0]]);
});

test("fuel source in the tooltips: the 66A counter first, the injected quantity counted when used", () => {
  assert.equal(run("tripFuelTip")({ fuel_source: "counter", trip_fuel_delta: 0.4 }), "Fuel used ÷ distance · 66A counter · trip computer 0.4 L");
  assert.equal(run("tripFuelTip")({ fuel_source: "injection", trip_fuel_delta: null }), "Fuel used ÷ distance · injected quantity");
  assert.equal(run("tripFuelTip")({ fuel_source: null }), "Fuel used ÷ distance");
  assert.equal(run("injectionNote")({ counter: 3 }), "");
  assert.equal(run("injectionNote")(undefined), "");
  assert.equal(run("injectionNote")({ counter: 2, injection: 1 }), " · 1 trip by injected quantity");
  assert.equal(run("injectionNote")({ injection: 2 }), " · 2 trips by injected quantity");
});
