// Recording board details (board.js): one section per group of facts, in the server's order, run in Node over base.js
// with a minimal DOM.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

class Node {
  constructor(tag) { Object.assign(this, { tag, className: "", textContent: "", attributes: {}, children: [] }); }
  setAttribute(key, value) { this.attributes[key] = value; }
  addEventListener() {}
  append(...nodes) { this.children.push(...nodes); }
  prepend(...nodes) { this.children.unshift(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  cloneNode() { return new Node(this.tag); }
  get content() { return { firstChild: new Node("svg") }; }
  set innerHTML(_) {}
  all(tag) {
    return this.children.flatMap((child) => (child instanceof Node ? [...(child.tag === tag ? [child] : []), ...child.all(tag)] : []));
  }
}
const web = new URL("../../src/dcipher/web/dashboard/static/", import.meta.url);
const nodes = new Map();
const byId = (id) => nodes.get(id) || nodes.set(id, new Node("div")).get(id);
const document = { addEventListener() {}, getElementById: byId, createElement: (tag) => new Node(tag) };
const context = vm.createContext({
  document, addEventListener() {}, Intl, Date, setInterval: () => 0, clearInterval() {},
  fetch: () => Promise.reject(new Error("offline")),
});
for (const name of ["base.js", "board.js"]) vm.runInContext(readFileSync(new URL(name, web), "utf8"), context, { filename: name });
const run = (expression) => vm.runInContext(expression, context);

test("renderBoardDialog: the main facts first, then a titled section per group, tip as text, alert marked", () => {
  run("boardSummary = " + JSON.stringify({
    state: "ok", label: "Board: all sent", age: "1 h ago",
    facts: [
      { group: "Link", label: "Last contact", value: "1 h ago" },
      { group: "Link", label: "Next wake-up", value: "{at} (in 6 h 00 min)", times: { at: 0 }, tip: "battery guard" },
      { group: "Link", label: "Signal", value: "-60 dBm", tip: "at the last contact" },
      { group: "Archive", label: "Write errors", value: "2", alert: true },
    ],
  }));
  run("renderBoardDialog()");
  const body = byId("boardbody");
  const boxes = body.children[1].children;
  assert.deepEqual(boxes.map((box) => box.children[0].textContent), ["Last contact", "Next wake-up"]);
  assert.match(boxes[1].children[1].textContent, /^\d{2}:\d{2}$/);
  assert.equal(boxes[1].children[2].textContent, "in 6 h 00 min");
  const sections = body.all("section");
  assert.deepEqual(sections.map((s) => s.all("h3")[0].textContent), ["Link", "Archive"]);
  const [link, archive] = sections.map((s) => s.all("dl")[0]);
  assert.deepEqual(link.all("dt").map((n) => n.textContent), ["Signal"]);
  assert.deepEqual(link.all("dd").map((n) => n.textContent), ["-60 dBm", "at the last contact"]);
  assert.equal(archive.all("dd")[0].className, "alert");
});

test("renderBoardDialog: without facts, a sentence instead of the sections", () => {
  run("boardSummary = { state: 'never', label: 'Board: no contact yet', age: '', facts: [] }");
  run("renderBoardDialog()");
  const body = byId("boardbody");
  assert.equal(body.all("section").length, 0);
  assert.equal(body.all("p")[0].textContent, "The board has not sent anything yet");
});
