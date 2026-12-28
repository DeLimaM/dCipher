// The curves cut into slices and their scale (plot.js), run in Node over base.js.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const web = new URL("../../src/dcipher/web/dashboard/static/", import.meta.url);
const listeners = { addEventListener() {} };
const context = vm.createContext({ document: { ...listeners, getElementById: () => null }, ...listeners, Intl, Date, ResizeObserver: class { observe() {} } });
for (const name of ["base.js", "plot.js"]) vm.runInContext(readFileSync(new URL(name, web), "utf8"), context, { filename: name });
const run = (expression) => vm.runInContext(expression, context);
const S = run("S"), slicesOf = run("slicesOf");
const list = (values) => Array.from(values, (v) => (Number.isNaN(v) ? null : +v.toFixed(3)));

function trip(series, sources = {}, measures = {}) {
  S.data = series;
  S.catalog = sources;
  S.measures = Object.fromEntries(Object.keys(series).map((s) => [s, { sources: [{ s }], digits: 0, ...measures[s] }]));
  S.duration = 100;
  S.version += 1;
}

test("slices: lowest, highest and mean of the samples of each one", () => {
  trip({ rpm: { t: [0, 0.2, 0.4, 1.5, 2.5], v: [10, 30, 20, 40, 50] } });
  const { low, high, mean } = slicesOf("rpm", 0, 3, 3);
  assert.deepEqual([low, high, mean].map(list), [[10, 40, 50], [30, 40, 50], [20, 40, 50]]);
});

test("slices between two samples: a frame seen on change holds, a polled value goes straight to the next", () => {
  const rpm = { t: [0, 4], v: [0, 80] };
  trip({ rpm }, { rpm: { source: "can:186" } });
  assert.deepEqual(list(slicesOf("rpm", 0, 5, 5).mean), [0, 0, 0, 0, 80]);
  trip({ rpm });
  assert.deepEqual(list(slicesOf("rpm", 0, 5, 5).mean), [0, 30, 50, 70, 80]);
});

test("slices: nothing is known beyond HOLD_CAP after a polled value, nor before the first one", () => {
  trip({ rpm: { t: [10, 90], v: [5, 7] } });
  assert.deepEqual(list(slicesOf("rpm", 0, 100, 10).mean), [null, 5, 5, 5, null, null, null, null, null, 7]);
  assert.deepEqual(list(slicesOf("rpm", 20, 30, 2).mean), [5, 5]); // the value held at the start of the window
  assert.deepEqual(list(slicesOf("absent", 0, 10, 2).mean), [null, null]);
});

test("slices: no instant consumption while the car is almost stopped", () => {
  trip({ speed: { t: [0, 1, 2, 3], v: [50, 50, 2, 50] }, fuel_l100: { t: [0, 3], v: [6, 6] } });
  assert.deepEqual(list(slicesOf("fuel_l100", 0, 4, 4).mean), [6, 6, null, 6]);
});

test("scale of a curve: from zero, unless the values stay far above it; cut at the top of a clipped measure", () => {
  const curveScale = run("curveScale");
  trip({ a: { t: [0, 1], v: [3, 100] }, b: { t: [0, 1], v: [80, 90] }, c: { t: [0, 1], v: [-20, 90] }, d: { t: [0, 1], v: [0, 60] }, e: { t: [0], v: [0] } },
    {}, { d: { clip: true, range: [0, 20] } });
  assert.deepEqual({ ...curveScale(["a"]) }, { low: 0, high: 100 });
  assert.deepEqual({ ...curveScale(["b"]) }, { low: 79, high: 90 });
  assert.deepEqual({ ...curveScale(["c"]) }, { low: -20, high: 90 });
  assert.deepEqual({ ...curveScale(["a", "c"]) }, { low: -20, high: 100 }); // two measures on one track
  assert.deepEqual({ ...curveScale(["d"]) }, { low: 0, high: 20 });
  assert.deepEqual({ ...curveScale(["e"]) }, { low: -1, high: 1 });
});

test("tracks follow the playback inside the trip, the figures cover the zoom or the selection", () => {
  trip({ rpm: { t: [0, 100], v: [0, 1] } });
  const trackView = run("trackView"), statsRange = run("statsRange");
  Object.assign(S, { t: 50, follow: 0, zoom: null, sel: null });
  assert.deepEqual([...trackView()], [0, 100]);
  S.follow = 60;
  assert.deepEqual([...trackView()], [20, 80]);
  S.t = 95;
  assert.deepEqual([...trackView()], [40, 100]);
  assert.deepEqual([...statsRange()], [0, 100]);
  Object.assign(S, { follow: 0, zoom: [10, 30] });
  assert.deepEqual([...trackView()], [10, 30]);
  assert.deepEqual([...statsRange()], [10, 30]);
  S.sel = [12, 14];
  assert.deepEqual([...statsRange()], [12, 14]);
});

test("forces: drawn where the weight went, braking at the top and left turns on the right, up to 1 g", () => {
  const cells = [], none = () => {};
  const ctx = { beginPath: none, arc: none, fill: none, stroke: none, fillRect: (x, y, w, h) => cells.push([x + w / 2, y + h / 2].map(Math.round)) };
  context.drawLayer = (canvas, key, draw) => draw({ ctx, w: 204, h: 204 });
  run("drawForces")({ _gg: { step: 0.02, p95: 0.3, cells: [[25, 0, 9], [0, -25, 4], [0, 60, 1]] } }); // left, forward, seconds
  assert.deepEqual(cells, [[152, 102], [102, 52]]);
});
