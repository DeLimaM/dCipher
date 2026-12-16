// Reading a trip's curves (trips.js), run in Node over base.js.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const web = new URL("../../src/dcipher/web/dashboard/static/", import.meta.url);
const answer = { signals: { rpm: { t: [0, 1001, 999], p: 2, v: [80025, -25, 1] }, gear: { t: [], p: 0, v: [] } } };
const listeners = { addEventListener() {} };
const context = vm.createContext({
  document: { ...listeners, getElementById: () => null }, ...listeners, Intl, Date,
  fetch: async () => ({ ok: true, json: async () => structuredClone(answer) }),
});
for (const name of ["base.js", "trips.js"]) vm.runInContext(readFileSync(new URL(name, web), "utf8"), context, { filename: name });

test("curves: steps added up, in seconds and in the signal's unit", async () => {
  const { signals } = await vm.runInContext('fetchTrip("a")', context);
  assert.deepEqual([...signals.rpm.t], [0, 1.001, 2]);
  assert.deepEqual([...signals.rpm.v], [800.25, 800, 800.01]);
  assert.deepEqual([...signals.gear.t], []);
});
