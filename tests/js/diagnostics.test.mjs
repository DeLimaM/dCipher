// Diagnostics signals table (diagnostics.js): sort by column, filter by words, run in Node over base.js with a minimal DOM.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

class Node {
  constructor(tag) { Object.assign(this, { tag, className: "", textContent: "", value: "", attributes: {}, children: [], listeners: {} }); }
  setAttribute(key, value) { this.attributes[key] = value; if (key === "value") this.value = value; }
  getAttribute(key) { return this.attributes[key]; }
  addEventListener(type, fn) { this.listeners[type] = fn; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  cloneNode() { return new Node(this.tag); }
  get content() { return { firstChild: new Node("svg") }; }
  set innerHTML(_) {}
  /* Every descendant with this tag. */
  all(tag) {
    const found = [];
    for (const child of this.children) {
      if (!(child instanceof Node)) continue;
      if (child.tag === tag) found.push(child);
      found.push(...child.all(tag));
    }
    return found;
  }
  text() { return this.textContent + this.children.map((c) => (c instanceof Node ? c.text() : String(c))).join(""); }
}
const web = new URL("../../src/dcipher/web/dashboard/static/", import.meta.url);
const listeners = { addEventListener() {} };
const document = { ...listeners, getElementById: () => null, createElement: (tag) => new Node(tag) };
const context = vm.createContext({ document, ...listeners, Intl, Date });
for (const name of ["base.js", "diagnostics.js"]) vm.runInContext(readFileSync(new URL(name, web), "utf8"), context, { filename: name });
const run = (expression) => vm.runInContext(expression, context);

const SIGNALS = [
  { name: "boost", label: "Boost pressure", unit: "kPa", source: "uds:22", samples: 900, rate: 5, misses: 3 },
  { name: "rpm", label: "Engine speed", unit: "rpm", source: "can:186", samples: 20000, rate: 25, misses: 0 },
  { name: "clutch_touch", label: "Clutch touch", unit: "", source: "can:35D", samples: 40, rate: null, misses: 0 },
  { name: "oil", label: "Oil temperature", unit: "°C", source: "obd:5C", samples: 10, rate: 0.1, misses: 12 },
];
const names = (rows) => Array.from(rows, (s) => s.name); // an array of this realm, not of the vm context
const reset = () => Object.assign(run("signalView"), { query: "", key: "", dir: 1 });
run("S").catalog = { clutch_touch: { status: "unseen" }, oil: { status: "refuted" } };

test("filter: every word must be found, in the name, label, unit, source or status label", () => {
  const filter = run("filterSignals");
  assert.deepEqual(names(filter(SIGNALS, "")), names(SIGNALS));
  assert.deepEqual(names(filter(SIGNALS, "  ENGINE ")), ["rpm"]);
  assert.deepEqual(names(filter(SIGNALS, "can:")), ["rpm", "clutch_touch"]);
  assert.deepEqual(names(filter(SIGNALS, "can clutch")), ["clutch_touch"]);
  assert.deepEqual(names(filter(SIGNALS, "not seen")), ["clutch_touch"]); // status label
  assert.deepEqual(names(filter(SIGNALS, "refuted")), ["oil"]);
  assert.deepEqual(names(filter(SIGNALS, "kpa")), ["boost"]);
  assert.deepEqual(names(filter(SIGNALS, "boost rpm")), []);
});

test("sort: text A to Z or back, figures either way, missing values always last, unknown column unchanged", () => {
  const sort = run("sortSignals");
  assert.deepEqual(names(sort(SIGNALS, "label", 1)), ["boost", "clutch_touch", "rpm", "oil"]);
  assert.deepEqual(names(sort(SIGNALS, "label", -1)), ["oil", "rpm", "clutch_touch", "boost"]);
  assert.deepEqual(names(sort(SIGNALS, "rate", -1)), ["rpm", "boost", "oil", "clutch_touch"]);
  assert.deepEqual(names(sort(SIGNALS, "rate", 1)), ["oil", "boost", "rpm", "clutch_touch"]);
  assert.deepEqual(names(sort(SIGNALS, "unit", 1)), ["oil", "boost", "rpm", "clutch_touch"]);
  assert.deepEqual(names(sort(SIGNALS, "misses", -1)), ["oil", "boost", "rpm", "clutch_touch"]); // ties keep their order
  assert.deepEqual(names(sort(SIGNALS, "nope", 1)), names(SIGNALS));
});

test("card: a header click sorts, a second one reverses, typing filters, Esc clears, the count follows", () => {
  reset();
  const card = run("signalsCard")(SIGNALS);
  const [search] = card.all("input");
  const heads = card.all("th");
  const body = card.all("tbody")[0];
  const count = () => card.all("span").find((n) => n.className === "count num").textContent;
  const first = () => Array.from(body.children, (row) => row.children[0].text());
  assert.equal(count(), "4");
  assert.ok(heads.every((th) => th.attributes["aria-sort"] === "none"));
  // Samples: largest first, then smallest first.
  heads[3].all("button")[0].listeners.click();
  assert.equal(first()[0], "Engine speed");
  assert.equal(heads[3].attributes["aria-sort"], "descending");
  heads[3].all("button")[0].listeners.click();
  assert.equal(first()[0], "Oil temperaturerefuted");
  assert.equal(heads[3].attributes["aria-sort"], "ascending");
  // Signal: A to Z on the first click.
  heads[0].all("button")[0].listeners.click();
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
  Object.assign(run("signalView"), { query: "clutch", key: "samples", dir: -1 });
  const card = run("signalsCard")(SIGNALS);
  assert.equal(card.all("input")[0].value, "clutch");
  assert.equal(card.all("th")[3].attributes["aria-sort"], "descending");
  assert.equal(card.all("tbody")[0].children.length, 1);
  reset();
});
