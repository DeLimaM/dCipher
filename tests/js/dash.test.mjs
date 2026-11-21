// The dashboard's trip computer and telltales (dash.js), run in Node over base.js, as the browser loads them.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const web = new URL("../../src/dcipher/viewer/web/", import.meta.url);
const listeners = { addEventListener() {} };
const context = vm.createContext({ document: { ...listeners, getElementById: () => null }, ...listeners, Intl, Date });
for (const name of ["base.js", "dash.js", "cluster.js"]) vm.runInContext(readFileSync(new URL(name, web), "utf8"), context, { filename: name });
const run = (expression) => vm.runInContext(expression, context);
const S = run("S");
run("var clamp = (v, a, b) => (v < a ? a : v > b ? b : v);"); // from plot.js

function trip(series, measures) {
  S.data = Object.fromEntries(Object.entries(series).map(([name, v]) => [name, { t: [0], v: [v] }]));
  S.measures = measures;
  S.catalog = {};
}
const measure = (s, digits = 1, extra = {}) => ({ sources: [{ s }], digits, ...extra });

test("fuel blocks: ten for the 50 L tank, none without a level", () => {
  const fuelBlocks = run("fuelBlocks");
  assert.equal(fuelBlocks(50), 10);
  assert.equal(fuelBlocks(24), 5);
  assert.equal(fuelBlocks(2), 0);
  assert.equal(fuelBlocks(70), 10);
  assert.equal(fuelBlocks(null), 0);
});

test("range: fuel in the tank over the trip average", () => {
  const range = run("range");
  assert.equal(range(10, 5), 200);
  assert.equal(range(null, 5), null);
  assert.equal(range(10, 0), null);
  assert.equal(range(10, null), null);
});

test("trip computer: instant consumption only above 30 km/h, pages in a loop", () => {
  const pages = run("LCD_PAGES");
  trip({ spd: 20, l100: 6.4, tank: 12, avg: 6 }, {
    speed: measure("spd", 0), fuel_l100: measure("l100"), fuel_tank: measure("tank", 0), trip_l100: measure("avg"),
  });
  assert.equal(pages[0].val(0), "--.-");
  S.data.spd.v = [50];
  assert.equal(pages[0].val(0), "6.4");
  assert.equal(pages[2].tag, "RANGE");
  assert.equal(pages[2].val(0), "200");
  assert.equal(pages[3].val(0), "–"); // no trip distance in this trip
  S.lcdPage = pages.length - 1;
  run("nextLcdPage()");
  assert.equal(S.lcdPage, 0);
});

test("telltales: lit from the bus, all of them during the lamp check, dim without a signal", () => {
  const lamps = run("LAMPS");
  const node = () => {
    const classes = new Set();
    return {
      classList: { contains: (c) => classes.has(c), toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)) },
      dataset: {}, style: { value: "", getPropertyValue() { return this.value; }, setProperty(_, v) { this.value = v; } }, classes,
    };
  };
  const state = (s, on, valid) => ({ sources: [{ s, valid }], on, state: true });
  trip({ hb: 2, vw: 1, chk: 0 }, {
    handbrake: state("hb", [2], [1, 2]), vehicle_warning: state("vw", [1, 2, 3], [0, 1, 2, 3]), lamp_check: state("chk", [1], [0, 1]),
  });
  const at = (k) => lamps.findIndex((lamp) => lamp.k === k);
  const nodes = ["park", "multi", "airbag"].map((k) => [node(), at(k)]);
  run("paintLamps")(nodes, 0);
  const [park, multi, airbag] = nodes.map(([n]) => n);
  assert.ok(park.classes.has("on"));
  assert.ok(multi.classes.has("on") && !multi.classes.has("red") && multi.style.value === "var(--tt-amber)"); // SERVICE
  assert.ok(!airbag.classes.has("on") && airbag.classes.has("nodata"));
  assert.match(airbag.dataset.tip, /no signal/);
  S.data.vw.v = [2]; // STOP
  run("paintLamps")(nodes, 0);
  assert.ok(multi.classes.has("red") && multi.style.value === "var(--tt-red)");
  S.data.hb.v = [1];
  S.data.chk.v = [1]; // lamp check: everything lit, even without a signal
  run("paintLamps")(nodes, 0);
  assert.ok(park.classes.has("on") && airbag.classes.has("on"));
});

test("gauge note: beside the figure when it fits, under it otherwise", () => {
  const fitsBeside = run("fitsBeside");
  assert.equal(fitsBeside(60, 100, 200, 13), true);
  assert.equal(fitsBeside(60, 128, 200, 13), false);
  assert.equal(fitsBeside(60, 127, 200, 13), true);
});
