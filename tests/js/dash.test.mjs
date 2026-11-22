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

test("trip computer: every value at once, instant consumption only above 30 km/h", () => {
  const rows = run("TRIP_ROWS");
  assert.deepEqual(Array.from(rows, (row) => row.tag), ["INST", "AVG", "RANGE", "TRIP", "FUEL USED", "AVG SPEED", "OIL CHANGE"]);
  trip({ spd: 20, l100: 6.4, tank: 12, avg: 6 }, {
    speed: measure("spd", 0), fuel_l100: measure("l100"), fuel_tank: measure("tank", 0), trip_l100: measure("avg"),
  });
  assert.equal(rows[0].val(0), "--.-");
  S.data.spd.v = [50];
  assert.equal(rows[0].val(0), "6.4");
  assert.equal(rows[2].val(0), "200");
  assert.equal(rows[3].val(0), "–"); // no trip distance in this trip
});

test("trip computer card: values, tank in blocks, the last block hatched", () => {
  const part = (l) => ({ dataset: { l }, textContent: "", className: "" });
  const names = [...run("TRIP_ROWS").map((_, i) => `r${i}`), "odo", "out", "tank", ...Array.from({ length: 10 }, (_, i) => `b${i}`)];
  const parts = names.map(part);
  const node = { querySelectorAll: () => parts };
  const by = (l) => parts.find((p) => p.dataset.l === l);
  trip({ spd: 50, l100: 6.4, tank: 22, avg: 5.5, odo: 122388 }, {
    speed: measure("spd", 0), fuel_l100: measure("l100"), fuel_tank: measure("tank", 0), trip_l100: measure("avg"), odometer: measure("odo", 0),
  });
  run("paintTripComputer")(node, 0);
  assert.equal(by("r0").textContent, "6.4");
  assert.equal(by("r2").textContent, "400");
  assert.equal(by("odo").textContent, "122,388");
  assert.equal(by("out").textContent, "–");
  assert.equal(by("tank").textContent, "22 L");
  assert.deepEqual(names.filter((l) => l.startsWith("b")).map((l) => by(l).className), ["on", "on", "on", "on", "", "", "", "", "", ""]);
  S.data.tank.v = [3];
  run("paintTripComputer")(node, 0);
  assert.equal(by("b0").className, "low");
  assert.equal(by("b1").className, "");
  run("paintTripComputer")(null, 0); // no trip computer on this page
});

test("telltales: lit from the bus, all of them during the lamp check, dim without a signal", () => {
  const lamps = run("LAMPS");
  const node = () => {
    const classes = new Set();
    return {
      classList: { contains: (c) => classes.has(c), toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)) },
      dataset: {}, style: { value: "", getPropertyValue() { return this.value; }, setProperty(_, v) { this.value = v; } }, classes,
      name: { textContent: "" }, querySelector() { return this.name; },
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
  assert.ok(multi.classes.has("on") && !multi.classes.has("red") && multi.style.value === "var(--tt-amber)");
  assert.equal(multi.name.textContent, "SERVICE");
  assert.ok(!airbag.classes.has("on") && airbag.classes.has("nodata"));
  assert.match(airbag.dataset.tip, /no signal/);
  S.data.vw.v = [2]; // STOP
  run("paintLamps")(nodes, 0);
  assert.ok(multi.classes.has("red") && multi.style.value === "var(--tt-red)");
  assert.equal(multi.name.textContent, "STOP");
  S.data.hb.v = [1];
  S.data.chk.v = [1]; // lamp check: everything lit, even without a signal
  run("paintLamps")(nodes, 0);
  assert.ok(park.classes.has("on") && airbag.classes.has("on"));
  S.data.chk.v = [0];
  S.data.vw.v = [0];
  run("paintLamps")(nodes, 0);
  assert.equal(multi.name.textContent, "Warning"); // off: its plain name
});

test("telltales: three groups in the cards, the indicators and shift arrows in the dials' headers", () => {
  const lamps = run("LAMPS");
  const groups = Array.from(run("LAMP_GROUPS"), ([at]) => at);
  assert.deepEqual(groups, ["stop", "check", "lights"]);
  for (const lamp of lamps) assert.ok([...groups, "rpm", "speed"].includes(lamp.at), lamp.k);
  assert.ok(lamps.filter((lamp) => lamp.at === "stop").every((lamp) => lamp.c === "tt-red" && lamp.g === "warn"));
  assert.ok(lamps.filter((lamp) => lamp.at === "lights").every((lamp) => lamp.g === "info"));
  assert.deepEqual(Array.from(lamps.filter((lamp) => lamp.at === "rpm"), (lamp) => lamp.k), ["shiftUp", "shiftDown"]);
  assert.deepEqual(Array.from(lamps.filter((lamp) => lamp.at === "speed"), (lamp) => lamp.k), ["blinkL", "blinkR"]);
  trip({ sh: 2 }, { shift: { sources: [{ s: "sh" }], on: [1, 2], state: true } });
  const at = (k) => lamps.find((lamp) => lamp.k === k);
  assert.equal(at("shiftUp").on(0), false);
  assert.equal(at("shiftDown").on(0), true);
  const lampName = run("lampName");
  assert.equal(lampName(at("multi"), false, "tt-red"), "Warning");
  assert.equal(lampName(at("park"), true, "tt-red"), "Handbrake");
});

test("bar gauges: the bar and its scale at the bottom, the recent curve above them", () => {
  run("REM = 16");
  const geo = run("barGeo")(-20, 90)(200, 180);
  assert.equal(geo.y0, 180 - 1.1 * 16 - 1.45 * 16);
  assert.equal(geo.X(-20), 0.7 * 16);
  assert.equal(geo.X(90), 200 - 0.7 * 16);
  assert.equal(geo.X(500), geo.X(90)); // held at the end of the scale
});

test("recent curve: its label only when the note leaves room for it", () => {
  // plot.js helpers the curve relies on, reduced to what this test looks at
  run("var C = {}; var cursorT = () => 100; var tracePoints = () => []; var strokeSegments = () => {}; var drawZones = () => {}; var font = () => ''; var colorOf = () => '';");
  trip({ v: 14 }, { battery: measure("v") });
  const texts = [];
  const ctx = {
    fillText: (text) => texts.push(text), measureText: (text) => ({ width: text.length * 6 }), fillRect() {}, beginPath() {}, rect() {}, clip() {}, save() {}, restore() {},
  };
  const drawRecent = run("drawRecent");
  drawRecent(ctx, "battery", 200, 150, 50, [11, 15.5], "low 11.8");
  assert.deepEqual(texts, ["low 11.8", "last 60 s"]);
  texts.length = 0;
  drawRecent(ctx, "battery", 200, 150, 50, [11, 15.5], "↑ 152 Nm at 09:34 and more");
  assert.deepEqual(texts, ["↑ 152 Nm at 09:34 and more"]);
  texts.length = 0;
  drawRecent(ctx, "battery", 200, 80, 50, [11, 15.5], "low 11.8"); // too short for a curve: the note only
  assert.deepEqual(texts, ["low 11.8"]);
});

test("gauge note: beside the figure when it fits, under it otherwise", () => {
  const fitsBeside = run("fitsBeside");
  assert.equal(fitsBeside(60, 100, 200, 13), true);
  assert.equal(fitsBeside(60, 128, 200, 13), false);
  assert.equal(fitsBeside(60, 127, 200, 13), true);
});
