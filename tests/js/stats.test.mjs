// Stats page cards (stats.js), run in Node over base.js with a minimal DOM: enough to build and read elements.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

class Node {
  constructor(tag) { Object.assign(this, { tag, className: "", textContent: "", attributes: {}, children: [], listeners: {} }); }
  setAttribute(key, value) { this.attributes[key] = value; }
  getAttribute(key) { return this.attributes[key]; }
  addEventListener(type, fn) { this.listeners[type] = fn; }
  append(...nodes) { this.children.push(...nodes); }
  cloneNode() { return new Node(this.tag); }
  get content() { return { firstChild: new Node("svg") }; }
  set innerHTML(_) {}
  /* Every descendant whose class list holds `name`. */
  all(name) {
    const found = [];
    for (const child of this.children) {
      if (!(child instanceof Node)) continue;
      if (child.className.split(" ").includes(name)) found.push(child);
      found.push(...child.all(name));
    }
    return found;
  }
  text() { return this.textContent + this.children.map((c) => (c instanceof Node ? c.text() : String(c))).join(""); }
}
const web = new URL("../../src/dcipher/viewer/web/", import.meta.url);
const listeners = { addEventListener() {} };
const document = { ...listeners, getElementById: () => null, createElement: (tag) => new Node(tag) };
const context = vm.createContext({ document, ...listeners, Intl, Date });
for (const name of ["base.js", "stats.js"]) vm.runInContext(readFileSync(new URL(name, web), "utf8"), context, { filename: name });
const run = (expression) => vm.runInContext(expression, context);

test("trip in time: one bar per run, gaps left empty, stops of 30 s and more named, totals in the header", () => {
  const opened = [];
  run("S").info = { id: "trip" };
  context.openMoment = (id, t) => opened.push([id, t]);
  const card = run("barcodeCard")([[0, 40, "idle"], [40, 100, "moving"], [140, 10, "none"], [150, 20, "cut"], [170, 30, "off"]], 0, 200);
  assert.equal(card.all("bc")[0].children.length, 4);
  const idle = card.all("bc")[0].all("idle")[0];
  assert.equal(idle.attributes.style, "left:0.000%;width:20.000%");
  idle.listeners.click();
  assert.deepEqual(opened, [["trip", 0]]);
  assert.deepEqual(card.all("bcs")[0].children.map((n) => n.textContent), ["40 s"]);
  assert.match(card.all("bck").map((n) => n.text()).join(" | "), /moving 01:40 \| idle 00:40 \| fuel cut 00:20/);
  // A selection: times and clicks are those of the trip, not of the selection.
  const part = run("barcodeCard")([[0, 10, "moving"]], 300, 310);
  part.all("bc")[0].all("moving")[0].listeners.click();
  assert.deepEqual(opened[1], ["trip", 300]);
});

test("speed: one column per 5 km/h, the first in grey, the mean when moving dashed", () => {
  const card = run("speedCard")([30, 10, 0, 20], 12);
  const columns = card.all("c");
  assert.equal(columns.length, 4);
  assert.equal(columns[0].className, "c stop");
  assert.equal(columns[0].children[0].attributes.style, "height:100.0%");
  assert.equal(card.all("avg")[0].attributes.style, "left:60.00%");
  assert.match(columns[3].attributes["data-tip"], /^15–20 km\/h · 20 s · 33%$/);
  assert.equal(run("speedCard")([], null).all("empty").length, 1);
});
