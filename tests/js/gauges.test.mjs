// The bars and the ball of the dashboard (gauges.js), and the telltales (lamps.js), run in Node over base.js.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const web = new URL("../../src/dcipher/web/dashboard/static/", import.meta.url);
const listeners = { addEventListener() {} };
const context = vm.createContext({ document: { ...listeners, getElementById: () => null }, ...listeners, Intl, Date });
const load = (name) => vm.runInContext(readFileSync(new URL(name, web), "utf8"), context, { filename: name });
load("base.js");
const run = (expression) => vm.runInContext(expression, context);
run("var clamp = (v, a, b) => (v < a ? a : v > b ? b : v);"); // from plot.js
for (const name of ["gauges.js", "lamps.js", "dash.js"]) load(name);
const S = run("S");

function trip(series, measures) {
  S.data = Object.fromEntries(Object.entries(series).map(([name, v]) => [name, { t: [0], v: [v] }]));
  S.measures = measures;
  S.catalog = {};
}

test("bar: from zero to the value, held at the ends, paler below zero", () => {
  const classes = new Set();
  const fill = { style: {}, classList: { toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)) } };
  const paint = (id, v) => { trip({ s: v }, { [id]: { sources: [{ s: "s" }] } }); run("paintBar")({ firstElementChild: fill }, id, 0); return [fill.style.left, fill.style.width, classes.has("neg")]; };
  assert.deepEqual(paint("rpm", 2500), ["0.00%", "50.00%", false]);
  assert.deepEqual(paint("rpm", 9000), ["0.00%", "100.00%", false]);
  assert.deepEqual(paint("torque", 240), ["20.00%", "80.00%", false]);
  assert.deepEqual(paint("torque", -60), ["0.00%", "20.00%", true]);
  assert.deepEqual(paint("rpm", null), ["0.00%", "0.00%", false]); // nothing known: an empty bar
});

test("ball: braking down, a left turn to the left, kept inside the disc, moving between two samples", () => {
  const ballAt = run("ballAt");
  const at = (lat, long) => {
    trip({ lat, long }, { lat_g: { sources: [{ s: "lat" }] }, long_g: { sources: [{ s: "long" }] } });
    return Array.from(ballAt(0), (v) => Math.round(v * 10) / 10 + 0);
  };
  assert.deepEqual(at(0.3, 0), [-25, 0]);
  assert.deepEqual(at(0, -0.3), [0, 25]);
  assert.deepEqual(at(-3, 0), [43, 0]);
  S.data = { lat: { t: [0, 0.05], v: [0, 0.3] }, long: { t: [0, 0.05], v: [0, 0] } };
  for (const id of ["lat_g", "long_g"]) S.measures[id].smooth = true;
  const xs = [0, 1 / 60, 2 / 60, 0.05].map((t) => ballAt(t)[0]); // one frame of a 60 Hz screen apart
  const steps = xs.slice(1).map((x, i) => x - xs[i]);
  for (const step of steps) assert.ok(Math.abs(step - steps[0]) < 1e-6 && step < 0, `${steps}`);
  S.data = {};
  assert.equal(ballAt(0), null);
});

test("telltales: only the lit ones, STOP or SERVICE by the vehicle warning, one word for the lamp check", () => {
  const litLamps = (t = 0) => Array.from(run("litLamps")(t), ({ level, name }) => `${level} ${name}`);
  const state = (s, on, valid) => ({ sources: [{ s, valid }], on, state: true });
  const measures = {
    handbrake: state("hb", [2], [1, 2]), vehicle_warning: state("vw", [1, 2, 3], [0, 1, 2, 3]), lamp_check: state("chk", [1], [0, 1]),
    shift: state("sh", [1, 2]), indicator_lamps: state("ind", [1, 2, 3]),
  };
  trip({ hb: 1, vw: 0, chk: 0, sh: 0, ind: 0 }, measures);
  assert.deepEqual(litLamps(), []);
  trip({ hb: 2, vw: 1, chk: 0, sh: 2, ind: 3 }, measures);
  assert.deepEqual(litLamps(), ["stop Handbrake", "check Service", "info Left", "info Right", "info Shift down"]);
  S.data.vw.v = [2];
  assert.ok(litLamps().includes("stop Stop"));
  S.data.chk.v = [1];
  assert.deepEqual(litLamps(), ["info Lamp check"]);
});

test("range: fuel in the tank over the trip computer's average", () => {
  const range = run("range");
  assert.equal(range(10, 5), 200);
  for (const [litres, l100] of [[null, 5], [10, 0], [10, null]]) assert.equal(range(litres, l100), null);
  trip({ tank: 12, avg: 6 }, { fuel_tank: { sources: [{ s: "tank" }] }, trip_l100: { sources: [{ s: "avg" }] } });
  assert.equal(run("DERIVED").range(0), "200");
});
