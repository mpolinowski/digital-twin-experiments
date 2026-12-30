// The P2 violation window (floor/violations.ts): the pop-up summarizes
// the route's full truth — the cap, the route order, and the honest
// overflow count are the contract. Pinned against the real incident:
// 632 overnight violations rendered as a 632-chip wall in every room.

import { test } from "node:test";
import assert from "node:assert/strict";

import {
  violationWindow,
  P2_VIOLATION_CAP,
} from "../src/packages/floor/violations.ts";

test("a list that fits the cap shows everything and hides nothing", () => {
  const w = violationWindow(["a", "b", "c"]);
  assert.deepEqual(w.shown, ["a", "b", "c"]);
  assert.equal(w.hidden, 0);
});

test("a longer list shows the first cap rows in route order and counts the rest", () => {
  // The incident's actual shape: 632 violations, a 10-chip summary.
  const many = Array.from({ length: 632 }, (_, i) => `v${i}`);
  const w = violationWindow(many);
  assert.equal(w.shown.length, P2_VIOLATION_CAP);
  assert.deepEqual(w.shown, many.slice(0, P2_VIOLATION_CAP)); // route order preserved
  assert.equal(w.hidden, 632 - P2_VIOLATION_CAP);
});

test("an empty route result shows nothing and hides nothing", () => {
  const w = violationWindow([]);
  assert.deepEqual(w.shown, []);
  assert.equal(w.hidden, 0);
});

test("exactly cap rows fit with nothing hidden", () => {
  const exact = Array.from({ length: P2_VIOLATION_CAP }, (_, i) => `v${i}`);
  const w = violationWindow(exact);
  assert.equal(w.shown.length, P2_VIOLATION_CAP);
  assert.equal(w.hidden, 0);
});