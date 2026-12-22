// The g circle of the dashboard (gauges.js), run in Node over base.js with the drawing helpers of plot.js reduced.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const web = new URL("../../src/dcipher/web/dashboard/static/", import.meta.url);
const listeners = { addEventListener() {} };
const context = vm.createContext({ document: { ...listeners, getElementById: () => null }, ...listeners, Intl, Date });
vm.runInContext(readFileSync(new URL("base.js", web), "utf8"), context, { filename: "base.js" });
const run = (expression) => vm.runInContext(expression, context);
run(`var C = {}, sizes = new Map(), themeStamp = 0, boxes = 0, dots = [];
  var clamp = (v, a, b) => (v < a ? a : v > b ? b : v), cursorT = () => S.t, font = () => "", colorOf = () => "";
  var drawStrip, drawDial, drawBoost, drawCoolant, drawBattery, drawFuel, drawBipolar;
  var ctx = { beginPath() {}, moveTo() {}, lineTo() {}, stroke() {}, fill() {}, fillText() {}, arc: (x, y) => dots.push([x, y]) };
  var prep = () => { boxes += 1; dots = []; return { ctx, w: 200, h: 200 }; };`);
vm.runInContext(readFileSync(new URL("gauges.js", web), "utf8"), context, { filename: "gauges.js" });
const S = run("S");

test("g circle: drawn again at every frame of the playback, the point between two samples", () => {
  S.data = { lat: { t: [0, 0.05], v: [0, 0.3] }, long: { t: [0, 0.05], v: [0, 0] } };
  S.catalog = {};
  S.measures = { lat_g: { smooth: true, sources: [{ s: "lat" }] }, long_g: { smooth: true, sources: [{ s: "long" }] } };
  const canvas = {};
  run("sizes").set(canvas, { w: 200, h: 200 });
  const drawG = run("drawG");
  const pointAt = (t) => { S.t = t; drawG(canvas); return run("dots").at(-1)[0]; };
  const xs = [0, 1 / 60, 2 / 60, 0.05].map(pointAt); // one frame of a 60 Hz screen apart
  assert.equal(run("boxes"), 4);
  const steps = xs.slice(1).map((x, i) => x - xs[i]);
  for (const step of steps) assert.ok(Math.abs(step - steps[0]) < 1e-6 && step > 0, `${steps}`);
  pointAt(0.05); // paused: nothing moved, nothing drawn
  assert.equal(run("boxes"), 4);
});
