// Recording board details (board.js): one section per group of facts, in the server's order.
import assert from "node:assert/strict";
import { test } from "node:test";
import { byId, load } from "./page.mjs";

const { renderBoardDialog } = await load("board");

test("renderBoardDialog: the main facts first, then a titled section per group, tip as text, alert marked", () => {
  renderBoardDialog({
    state: "ok", label: "Board: all sent", age: "1 h ago",
    facts: [
      { group: "Link", label: "Last contact", value: "1 h ago" },
      { group: "Link", label: "Next wake-up", value: "{at} (in 6 h 00 min)", times: { at: 0 }, tip: "battery guard" },
      { group: "Link", label: "Signal", value: "-60 dBm", tip: "at the last contact" },
      { group: "Archive", label: "Write errors", value: "2", alert: true },
    ],
  });
  const body = byId("boardbody");
  const boxes = body.children[1].children;
  assert.deepEqual(boxes.map((box) => box.children[0].textContent), ["Last contact", "Next wake-up"]);
  assert.match(boxes[1].children[1].textContent, /^\d{2}:\d{2}$/);
  assert.equal(boxes[1].children[2].textContent, "in 6 h 00 min");
  const sections = body.tagged("section");
  assert.deepEqual(sections.map((s) => s.tagged("h3")[0].textContent), ["Link", "Archive"]);
  const [link, archive] = sections.map((s) => s.tagged("dl")[0]);
  assert.deepEqual(link.tagged("dt").map((n) => n.textContent), ["Signal"]);
  assert.deepEqual(link.tagged("dd").map((n) => n.textContent), ["-60 dBm", "at the last contact"]);
  assert.equal(archive.tagged("dd")[0].className, "alert");
});

test("renderBoardDialog: without facts, a sentence instead of the sections", () => {
  renderBoardDialog({ state: "never", label: "Board: no contact yet", age: "", facts: [] });
  const body = byId("boardbody");
  assert.equal(body.tagged("section").length, 0);
  assert.equal(body.tagged("p")[0].textContent, "The board has not sent anything yet");
});
