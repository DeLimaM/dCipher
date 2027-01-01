// Numbers, durations, scales and sentences (formats.js).
import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./page.mjs";

const { duration, elapsed, factText, niceTicks, num, silencedText, tickDigits } = await load("formats");

test("num: fixed digits, English separators, dash for missing values, minus sign, no negative zero", () => {
  assert.equal(num(1234.567), "1,234.6");
  assert.equal(num(2, 0), "2");
  assert.equal(num(-0.04), "0.0");
  assert.equal(num(-3, 0), "−3");
  for (const missing of [null, undefined, NaN]) assert.equal(num(missing), "–");
});

test("elapsed and duration", () => {
  assert.equal(elapsed(3725), "1:02:05");
  assert.equal(elapsed(65.9), "1:05");
  assert.equal(elapsed(-5), "0:00");
  assert.equal(duration(59.4), "59 s");
  assert.equal(duration(125), "2 min 05");
  assert.equal(duration(1800), "30 min");
  assert.equal(duration(3599), "1 h 00");
  assert.equal(duration(null), "–");
});

test("silencedText: the polling that went silent in a trip, in one sentence", () => {
  assert.equal(silencedText(null), "");
  assert.equal(silencedText({}), "");
  assert.equal(silencedText({ silenced: [] }), "");
  const paused = { kind: "paused", request: "01000b", signal: "map_kpa", from: 40, to: 52.5 };
  assert.equal(silencedText({ silenced: [paused] }), "1 polled signal went silent (map_kpa), from 0:40 to 0:52");
  const dropped = { kind: "dropped", request: "222401", signal: null, from: 35, to: null };
  const again = { ...paused, from: 60, to: 75 }; // the same signal twice: named once
  assert.equal(silencedText({ silenced: [paused, dropped, again] }),
    "2 polled signals went silent (map_kpa, 222401), from 0:35 to the end of the trip");
  const unsent = { kind: "unsent", request: null, signal: null, from: 70, to: 78.5 };
  assert.equal(silencedText({ silenced: [unsent] }), "the board could not send its requests, from 1:10 to 1:18");
  assert.equal(silencedText({ silenced: [paused, unsent] }),
    "1 polled signal went silent (map_kpa); the board could not send its requests, from 0:40 to 1:18");
});

test("niceTicks: round steps covering the range", () => {
  assert.deepEqual(niceTicks(0, 10), [0, 2.5, 5, 7.5, 10]);
  assert.deepEqual(niceTicks(-1, 1), [-1, -0.5, 0, 0.5, 1]);
});

test("factText: each {key} becomes the local hour of times[key], unknown keys stay", () => {
  const hour = (t) => new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit" }).format(new Date(t * 1000));
  const at = 1_790_000_000, until = at + 300;
  assert.equal(factText({ value: "between {at} and {until}, {x}", times: { at, until } }), `between ${hour(at)} and ${hour(until)}, {x}`);
  const day = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short" }).format(new Date(at * 1000));
  assert.equal(factText({ value: "sent {at:day}, {x:day}", times: { at } }), `sent ${day} ${hour(at)}, {x:day}`);
  assert.equal(factText({ value: "plain {at}" }), "plain {at}");
});

test("tickDigits: as many digits as the step needs", () => {
  assert.deepEqual([[0, 500], [0, 0.5], [0, 0.25]].map(tickDigits), [0, 1, 2]);
});
