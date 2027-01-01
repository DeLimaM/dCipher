// The painting of each frame (view.js).
import assert from "node:assert/strict";
import { test } from "node:test";
import { byId, load, S } from "./page.mjs";

const { tick } = await load("view");
const { seek } = await load("playback");

test("clock: right after each move while paused, however close they are", () => {
  globalThis.requestAnimationFrame = () => 0;
  Object.assign(S, { info: { id: "trip" }, duration: 100, playing: false });
  for (const [t, shown] of [[5, "0:05"], [10, "0:10"], [15, "0:15"]]) {
    seek(t);
    tick(performance.now());
    assert.equal(byId("clock").textContent, shown);
  }
});
