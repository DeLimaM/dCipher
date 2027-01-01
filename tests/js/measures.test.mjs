// The values of the measures (values.js) on the examples that the server is held to as well
// (tests/domain/test_shared_measures.py): a figure of a track is that of the Stats page.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { load, S } from "./page.mjs";

const { measureAt, rangeStats } = await load("values");
const EXAMPLES = JSON.parse(readFileSync(new URL("../shared/measures.json", import.meta.url), "utf8"));

for (const { title, measure, signals, on_change, at, over } of EXAMPLES) {
  test(title, () => {
    S.measures = { shown: measure };
    S.data = signals;
    S.catalog = Object.fromEntries(on_change.map((name) => [name, { source: "can:354" }]));
    S.version += 1;
    for (const [t, value] of at) assert.equal(measureAt("shown", t), value, `at ${t} s`);
    for (const { from, to, ...expected } of over) {
      const found = rangeStats("shown", from, to);
      if (expected.min === null) { assert.equal(found, null, `${from} to ${to} s`); continue; }
      const { min, med: median, mean, max, minT: min_t, maxT: max_t } = found;
      const named = { min, median, mean, max, min_t, max_t };
      for (const [figure, value] of Object.entries(expected)) assert.equal(named[figure], value, `${figure}, ${from} to ${to} s`);
    }
  });
}
