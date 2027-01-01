// Diagnostics signals table (diagnostics.js): sort by column, filter by words.
import assert from "node:assert/strict";
import { test } from "node:test";
import { load, S } from "./page.mjs";

const { filterSignals, signalsCard, signalView, sortSignals } = await load("diagnostics");

const SIGNALS = [
  { name: "boost", label: "Boost pressure", unit: "kPa", source: "uds:22", samples: 900, rate: 5, misses: 3 },
  { name: "rpm", label: "Engine speed", unit: "rpm", source: "can:186", samples: 20000, rate: 25, misses: 0 },
  { name: "clutch_touch", label: "Clutch touch", unit: "", source: "can:35D", samples: 40, rate: null, misses: 0 },
  { name: "oil", label: "Oil temperature", unit: "°C", source: "obd:5C", samples: 10, rate: 0.1, misses: 12 },
];
const names = (rows) => rows.map((s) => s.name);
const reset = () => Object.assign(signalView, { query: "", key: "", dir: 1 });
S.catalog = { clutch_touch: { status: "unseen" }, oil: { status: "refuted" } };

test("filter: every word must be found, in the name, label, unit, source or status label", () => {
  assert.deepEqual(names(filterSignals(SIGNALS, "")), names(SIGNALS));
  assert.deepEqual(names(filterSignals(SIGNALS, "  ENGINE ")), ["rpm"]);
  assert.deepEqual(names(filterSignals(SIGNALS, "can:")), ["rpm", "clutch_touch"]);
  assert.deepEqual(names(filterSignals(SIGNALS, "can clutch")), ["clutch_touch"]);
  assert.deepEqual(names(filterSignals(SIGNALS, "not seen")), ["clutch_touch"]); // status label
  assert.deepEqual(names(filterSignals(SIGNALS, "refuted")), ["oil"]);
  assert.deepEqual(names(filterSignals(SIGNALS, "kpa")), ["boost"]);
  assert.deepEqual(names(filterSignals(SIGNALS, "boost rpm")), []);
});

test("sort: text A to Z or back, figures either way, missing values always last, unknown column unchanged", () => {
  assert.deepEqual(names(sortSignals(SIGNALS, "label", 1)), ["boost", "clutch_touch", "rpm", "oil"]);
  assert.deepEqual(names(sortSignals(SIGNALS, "label", -1)), ["oil", "rpm", "clutch_touch", "boost"]);
  assert.deepEqual(names(sortSignals(SIGNALS, "rate", -1)), ["rpm", "boost", "oil", "clutch_touch"]);
  assert.deepEqual(names(sortSignals(SIGNALS, "rate", 1)), ["oil", "boost", "rpm", "clutch_touch"]);
  assert.deepEqual(names(sortSignals(SIGNALS, "unit", 1)), ["oil", "boost", "rpm", "clutch_touch"]);
  assert.deepEqual(names(sortSignals(SIGNALS, "misses", -1)), ["oil", "boost", "rpm", "clutch_touch"]); // ties keep their order
  assert.deepEqual(names(sortSignals(SIGNALS, "nope", 1)), names(SIGNALS));
});

test("card: a header click sorts, a second one reverses, typing filters, Esc clears, the count follows", () => {
  reset();
  const card = signalsCard(SIGNALS);
  const [search] = card.tagged("input");
  const heads = card.tagged("th");
  const body = card.tagged("tbody")[0];
  const count = () => card.tagged("span").find((n) => n.className === "sub").textContent;
  const first = () => body.children.map((row) => row.children[0].text());
  assert.equal(count(), "4");
  assert.ok(heads.every((th) => th.attributes["aria-sort"] === "none"));
  // Samples: largest first, then smallest first.
  heads[3].tagged("button")[0].listeners.click();
  assert.equal(first()[0], "Engine speed");
  assert.equal(heads[3].attributes["aria-sort"], "descending");
  heads[3].tagged("button")[0].listeners.click();
  assert.equal(first()[0], "Oil temperaturerefuted");
  assert.equal(heads[3].attributes["aria-sort"], "ascending");
  // Signal: A to Z on the first click.
  heads[0].tagged("button")[0].listeners.click();
  assert.equal(heads[0].attributes["aria-sort"], "ascending");
  assert.equal(heads[3].attributes["aria-sort"], "none");
  assert.deepEqual(first(), ["Boost pressure", "Clutch touchnot seen yet", "Engine speed", "Oil temperaturerefuted"]);
  search.value = "can";
  search.listeners.input();
  assert.deepEqual(first(), ["Clutch touchnot seen yet", "Engine speed"]);
  assert.equal(count(), "2 of 4");
  search.value = "nothing";
  search.listeners.input();
  assert.equal(first()[0], "No signal matches");
  assert.equal(body.children[0].children[0].attributes.colspan, 6);
  let stopped = false;
  search.listeners.keydown({ key: "Escape", stopPropagation: () => { stopped = true; } });
  assert.ok(stopped);
  assert.equal(search.value, "");
  assert.equal(count(), "4");
  // Esc on an empty field is left to the page (clears the selection).
  stopped = false;
  search.listeners.keydown({ key: "Escape", stopPropagation: () => { stopped = true; } });
  search.listeners.keydown({ key: "a", stopPropagation: () => { stopped = true; } });
  assert.ok(!stopped);
});

test("card: the sort and the query carry over to the next trip's table", () => {
  reset();
  Object.assign(signalView, { query: "clutch", key: "samples", dir: -1 });
  const card = signalsCard(SIGNALS);
  assert.equal(card.tagged("input")[0].value, "clutch");
  assert.equal(card.tagged("th")[3].attributes["aria-sort"], "descending");
  assert.equal(card.tagged("tbody")[0].children.length, 1);
  reset();
});
