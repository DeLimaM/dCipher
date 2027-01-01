// The values of the open trip (values.js).
import assert from "node:assert/strict";
import { test } from "node:test";
import { load, S } from "./page.mjs";

const {
  indexAt, isLit, measureAt, measureStatus, nameOf, rangeStats, runsWhere, scaledOf, segmentsOf, smoothAt, titleOf, unionRuns,
  unitOf, valueAt,
} = await load("values");

test("indexAt: last sample at or before t", () => {
  assert.equal(indexAt([0, 1, 2, 3], 2.5), 2);
  assert.equal(indexAt([0, 1, 2, 3], 3), 3);
  assert.equal(indexAt([0, 1, 2, 3], -1), -1);
  assert.equal(indexAt([], 1), -1);
});

test("valueAt: a value is held 30 s at most, without limit for frames seen on change", () => {
  S.data = { rpm: { t: [0, 10, 100], v: [800, 900, 1000] } };
  S.catalog = {};
  assert.equal(valueAt("rpm", 20), 900);
  assert.equal(valueAt("rpm", 50), null);
  assert.equal(valueAt("rpm", -1), null);
  assert.equal(valueAt("absent", 5), null);
  S.catalog = { rpm: { source: "can:186" } };
  assert.equal(valueAt("rpm", 50), 900);
});

test("valueAt, smoothAt: the first value covers the start of the trip, unless the signal comes late", () => {
  S.data = { rpm: { t: [0.4, 0.5], v: [800, 900] }, fuel: { t: [3], v: [20] } };
  S.catalog = {};
  for (const at of [valueAt, smoothAt]) {
    assert.equal(at("rpm", 0), 800);
    assert.equal(at("rpm", -1), null);
    assert.equal(at("fuel", 0), null);
  }
});

test("smoothAt: linear between close samples, held across a gap, after the last sample and before the first", () => {
  S.data = { rpm: { t: [0, 0.05, 0.1, 5], v: [800, 900, 1000, 2000] } };
  S.catalog = { rpm: { source: "can:186" } };
  assert.equal(smoothAt("rpm", 0.025), 850);
  assert.equal(smoothAt("rpm", 0.05), 900);
  assert.equal(smoothAt("rpm", 2), 1000); // 4.9 s to the next sample: the value held, no ramp
  assert.equal(smoothAt("rpm", 6), 2000); // after the last sample: held
  assert.equal(smoothAt("rpm", -1), null);
  assert.equal(smoothAt("absent", 1), null);
});

test("measureAt: interpolated for a smooth measure only, never across filtered raw values", () => {
  S.data = { spd: { t: [0, 0.04], v: [50, 51] }, sw: { t: [0, 0.04], v: [1, 2] } };
  S.catalog = { spd: { source: "can:354" }, sw: { source: "can:55D" } };
  S.measures = {
    speed: { smooth: true, sources: [{ s: "spd" }] },
    held: { sources: [{ s: "spd" }] },
    state: { smooth: true, sources: [{ s: "sw", valid: [1, 2] }] },
    skipped: { smooth: true, sources: [{ s: "sw", skip: [255] }] },
  };
  assert.equal(measureAt("speed", 0.02), 50.5);
  assert.equal(measureAt("held", 0.02), 50);
  assert.equal(measureAt("state", 0.02), 1);
  assert.equal(measureAt("skipped", 0.02), 1);
});

test("scaledOf: factor, offset, cap and valid states", () => {
  const line = { measure: { cap: 100 }, k: 2, b: 1, valid: null };
  assert.equal(scaledOf(line, 30), 61);
  assert.equal(scaledOf(line, 60), 100);
  assert.equal(scaledOf(line, null), null);
  assert.equal(scaledOf({ ...line, valid: [0, 1] }, 2), null);
});

test("rest: raw values up to it read as 0, on the gauge as in the extremes", () => {
  S.measures = { brake: { sources: [{ s: "press", k: 0.5, rest: 1 }] } };
  S.data = { press: { t: [0, 1, 2, 3], v: [0, 1, 2, 1] } };
  S.catalog = { press: { source: "can:352" } };
  S.version += 1;
  assert.deepEqual([0.5, 1.5, 2.5, 3.5].map((t) => measureAt("brake", t)), [0, 0, 1, 0]);
  const stats = rangeStats("brake", 0, 1.9);
  assert.deepEqual([stats.min, stats.max, stats.mean], [0, 0, 0]);
});

test("titleOf and measureStatus: not seen yet is left to Diagnostics, the other statuses stay", () => {
  S.measures = {
    door: { title: "Passenger door", unit: "", sources: [{ s: "passenger_door" }] },
    soot: { title: "DPF soot mass", unit: "g", sources: [{ s: "soot_g" }] },
  };
  S.data = { passenger_door: { t: [0], v: [1] }, soot_g: { t: [0], v: [3] } };
  S.catalog = { passenger_door: { status: "unseen" }, soot_g: { status: "unverified" } };
  S.version += 1;
  assert.equal(measureStatus("passenger_door"), "");
  assert.equal(measureStatus("soot_g"), "unverified");
  assert.equal(titleOf("door"), "Passenger door");
  assert.equal(titleOf("soot"), "DPF soot mass (g) · unverified");
});

test("isLit: a state stands out when its value is one of the measure's on values", () => {
  S.measures = { lamp: { sources: [{ s: "mil", valid: [0, 3] }], on: [3] } };
  S.data = { mil: { t: [0, 5, 9], v: [0, 3, 7] } };
  S.catalog = { mil: { source: "can:66A" } };
  assert.equal(isLit("lamp", 1), false);
  assert.equal(isLit("lamp", 6), true);
  assert.equal(isLit("lamp", 9), false); // 7: not a valid value
  assert.equal(isLit("unknown", 6), false);
});

test("runsWhere: spans where a test holds, held until the next frame or HOLD_CAP", () => {
  const on = (value) => value === 1;
  S.measures = { brake: { sources: [{ s: "sw" }] } };
  S.data = { sw: { t: [0, 2, 4, 6, 8], v: [0, 1, 1, 0, 1] } };
  S.catalog = { sw: { source: "can:242" } };
  S.duration = 10;
  assert.deepEqual(runsWhere("brake", 0, 10, on), [[2, 6], [8, 10]]);
  assert.deepEqual(runsWhere("brake", 3, 7, on), [[3, 6]]); // clipped to the window
  // Polled: a gap longer than HOLD_CAP ends the span.
  S.catalog = {};
  S.data = { sw: { t: [0, 1, 100], v: [1, 1, 0] } };
  S.duration = 100;
  assert.deepEqual(runsWhere("brake", 0, 100, on), [[0, 31]]);
  S.data = { sw: { t: [0, 1], v: [1, 1] } };
  assert.deepEqual(runsWhere("brake", 0, 100, on), [[0, 31]]);
  assert.deepEqual(runsWhere("unknown", 0, 100, on), []);
});

test("unionRuns: sorted and merged", () => {
  assert.deepEqual(unionRuns([[[5, 8], [0, 1]], [[7, 9]], []]), [[0, 1], [5, 9]]);
  assert.deepEqual(unionRuns([]), []);
});

test("runsWhere: spans where a test on the value holds", () => {
  S.measures = { clutch: { sources: [{ s: "sw" }] } };
  S.data = { sw: { t: [0, 2, 4, 6], v: [0, 100, 100, 0] } };
  S.catalog = { sw: { source: "can:3F7" } };
  S.duration = 10;
  assert.deepEqual(runsWhere("clutch", 0, 10, (v) => v > 50), [[2, 6]]);
  assert.deepEqual(runsWhere("clutch", 0, 10, (v) => v < 50), [[0, 2], [6, 10]]);
});

test("segmentsOf: spans of constant value, an invalid value ends the span", () => {
  S.measures = { fan: { sources: [{ s: "fan", valid: [0, 1, 2, 3] }] } };
  S.data = { fan: { t: [0, 2, 3, 5, 6], v: [0, 2, 2, 7, 1] } };
  S.catalog = { fan: { source: "can:5DA" } };
  S.duration = 8;
  assert.deepEqual(segmentsOf("fan", 0, 8), [[0, 2, 0], [2, 5, 2], [6, 8, 1]]);
  assert.deepEqual(segmentsOf("fan", 1, 4), [[1, 2, 0], [2, 4, 2]]);
  assert.deepEqual(segmentsOf("unknown", 0, 8), []);
});

test("rangeStats: each value weighted by the time it held, first source present", () => {
  S.measures = { speed: { sources: [{ s: "absent" }, { s: "spd" }] } };
  S.data = { spd: { t: [0, 1, 2, 6], v: [10, 30, 20, 40] } };
  S.catalog = {};
  S.version += 1;
  assert.deepEqual(rangeStats("speed", 0, 8), { min: 10, max: 40, mean: 25, med: 20, minT: 0, maxT: 6 });
  assert.deepEqual(rangeStats("speed", 1.5, 3), { min: 20, max: 30, mean: 70 / 3, med: 20, minT: 2, maxT: 1.5 });
  assert.equal(rangeStats("speed", 6, 100).mean, 40); // a polled value holds HOLD_CAP, then nothing is known
  assert.equal(rangeStats("speed", 3, 3), null);
  assert.equal(rangeStats("unknown", 0, 3), null);
});

test("skip: raw values out of the physical range are left aside, as if not received", () => {
  S.measures = { coolant: { sources: [{ s: "pid" }, { s: "can", skip: [215] }] } };
  S.data = { can: { t: [0, 1, 2], v: [215, 50, 215] } };
  S.catalog = { can: { source: "can:5DA" } };
  S.version += 1;
  assert.equal(measureAt("coolant", 1.5), 50);
  assert.equal(measureAt("coolant", 2.5), null);
  assert.deepEqual(rangeStats("coolant", 0, 5), { min: 50, max: 50, mean: 50, med: 50, minT: 1, maxT: 1 });
});

test("measureAt: no instant consumption with the car almost stopped, whatever the last one", () => {
  S.measures = { speed: { sources: [{ s: "spd" }] }, fuel_l100: { sources: [{ s: "l100" }] } };
  S.data = { spd: { t: [0, 10], v: [50, 3] }, l100: { t: [0], v: [6] } };
  S.catalog = {};
  assert.equal(measureAt("fuel_l100", 5), 6);
  assert.equal(measureAt("fuel_l100", 12), null);
  S.data.spd = { t: [], v: [] }; // speed unknown: the value stays
  assert.equal(measureAt("fuel_l100", 12), 6);
});

test("nameOf, unitOf: the everyday name, the unit as the eye reads it", () => {
  S.measures = { fuel: { title: "Instant consumption", short: "Consumption", unit: "L/100 km" }, speed: { title: "Speed", unit: "km/h" } };
  assert.deepEqual([nameOf("fuel"), nameOf("speed"), unitOf("fuel"), unitOf("speed")], ["Consumption", "Speed", "L/100", "km/h"]);
});
