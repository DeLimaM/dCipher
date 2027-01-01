// Reading a trip's curves (trips.js).
import assert from "node:assert/strict";
import { test } from "node:test";
import { load, serve } from "./page.mjs";

const { fetchTrip } = await load("trips");

test("curves: steps added up, in seconds and in the signal's unit", async () => {
  serve({ "/api/session/a/data": { signals: { rpm: { t: [0, 1001, 999], p: 2, v: [80025, -25, 1] }, gear: { t: [], p: 0, v: [] } } } });
  const { signals } = await fetchTrip("a");
  assert.deepEqual(signals.rpm.t, [0, 1.001, 2]);
  assert.deepEqual(signals.rpm.v, [800.25, 800, 800.01]);
  assert.deepEqual(signals.gear.t, []);
});
