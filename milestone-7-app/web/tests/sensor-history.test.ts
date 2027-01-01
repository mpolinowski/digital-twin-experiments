// The rail's sensor-tile history buffer — the fold over the readings
// the lane carried while the tile was on screen. Pure: no DOM, no
// clock, no network. The regression it guards (Mike, 2027-01-01): a
// placed sensor's tile must show a series built from ACTUAL arrivals —
// latest-wins by instant, capped, never back-filled.

import { test } from "node:test";
import assert from "node:assert/strict";

import { SensorHistory } from "../src/packages/floor/sensor-history.ts";

test("push accepts an advancing instant and records the point", () => {
  const h = new SensorHistory(10);

  // GIVEN an empty buffer:
  assert.equal(h.length, 0);

  // WHEN a reading lands at a new instant:
  assert.equal(h.push(1000, 1.2), true);
  assert.equal(h.push(2000, 3.4), true);

  // THEN the buffer holds both, oldest first:
  assert.deepEqual(h.snapshot(), [
    { at: 1000, value: 1.2 },
    { at: 2000, value: 3.4 },
  ]);
});

test("push refuses a stamp that does not advance — latest-wins, third copy", () => {
  const h = new SensorHistory(10);
  h.push(2000, 3.4);

  // A duplicate or a late-arriving older reading must NOT rewrite the
  // series (the store, the hub, and the mailbox all enforce this; the
  // buffer is the fourth surface and holds the line):
  assert.equal(h.push(2000, 9.9), false); // same instant
  assert.equal(h.push(1500, 9.9), false); // older
  assert.equal(h.length, 1);
  assert.equal(h.snapshot()[0]!.value, 3.4);
});

test("push refuses non-finite inputs — a missing reading is not a zero", () => {
  const h = new SensorHistory(10);
  assert.equal(h.push(Number.NaN, 1), false);
  assert.equal(h.push(1000, Number.POSITIVE_INFINITY), false);
  assert.equal(h.length, 0);
});

test("the buffer is a ring — the oldest point falls off at capacity", () => {
  const h = new SensorHistory(3);
  h.push(1000, 1);
  h.push(2000, 2);
  h.push(3000, 3);
  assert.equal(h.push(4000, 4), true);

  // Capacity 3: the first point fell off, the rest kept their order.
  assert.deepEqual(h.snapshot(), [
    { at: 2000, value: 2 },
    { at: 3000, value: 3 },
    { at: 4000, value: 4 },
  ]);
});

test("snapshot is a copy — a caller's draw can never mutate the buffer", () => {
  const h = new SensorHistory(10);
  h.push(1000, 1.2);
  const snap = h.snapshot();
  snap.push({ at: 9999, value: 99 });
  assert.equal(h.length, 1);
});

test("clear empties the buffer — a fresh tile appearance starts fresh", () => {
  const h = new SensorHistory(10);
  h.push(1000, 1);
  h.push(2000, 2);
  h.clear();
  assert.equal(h.length, 0);
  assert.deepEqual(h.snapshot(), []);
  // And the next push starts the series over, not from the old window:
  assert.equal(h.push(3000, 3), true);
  assert.deepEqual(h.snapshot(), [{ at: 3000, value: 3 }]);
});