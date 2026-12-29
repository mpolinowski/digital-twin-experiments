// The lane mailbox (O6) — one writer, many readers, no invalid state.
// The mailbox is module state, so these tests own their listeners and
// reset it between cases (the same discipline as roles.test.ts).

import { test, beforeEach } from "node:test";
import assert from "node:assert/strict";

import {
  getLane,
  getScenario,
  isSim,
  setLane,
  selectScenario,
  clearScenario,
  onLaneChange,
  resetLane,
} from "../src/lane.ts";

beforeEach(() => {
  resetLane();
});

test("the default lane is physical with no scenario (fail-closed)", () => {
  assert.equal(getLane(), "physical");
  assert.equal(getScenario(), null);
  assert.equal(isSim(), false);
});

test("setLane flips the lane and notifies once", () => {
  let n = 0;
  const unsub = onLaneChange(() => n++);
  setLane("sim");
  assert.equal(isSim(), true);
  assert.equal(n, 1);
  unsub();
});

test("setLane to the lane already on is silent (no notify storm)", () => {
  let n = 0;
  const unsub = onLaneChange(() => n++);
  setLane("physical"); // already physical, no scenario stray
  assert.equal(n, 0);
  unsub();
});

test("leaving the sim lane clears the scenario — the invariant holds", () => {
  // lane=physical ∧ scenario≠null is the exact invalid state the edge
  // refuses; setLane("physical") must make it unreachable.
  selectScenario("can-jam");
  assert.equal(getLane(), "sim");
  assert.equal(getScenario(), "can-jam");
  setLane("physical");
  assert.equal(getLane(), "physical");
  assert.equal(getScenario(), null);
});

test("selectScenario switches to the sim lane in one gesture", () => {
  let n = 0;
  const unsub = onLaneChange(() => n++);
  selectScenario("can-jam");
  assert.equal(getLane(), "sim");
  assert.equal(getScenario(), "can-jam");
  assert.equal(n, 1); // one gesture, one notification
  unsub();
});

test("selectScenario of the active scenario is a no-op", () => {
  selectScenario("can-jam");
  let n = 0;
  const unsub = onLaneChange(() => n++);
  selectScenario("can-jam");
  assert.equal(n, 0);
  assert.equal(getScenario(), "can-jam");
  unsub();
});

test("selectScenario of another scenario switches — one at a time", () => {
  selectScenario("can-jam");
  selectScenario("cut-jam");
  assert.equal(getScenario(), "cut-jam");
  assert.equal(getLane(), "sim");
});

test("clearScenario drops to the baseline run, staying on the sim lane", () => {
  // The baseline IS a sim lane — just not a scenario one.
  selectScenario("can-jam");
  clearScenario();
  assert.equal(getLane(), "sim");
  assert.equal(getScenario(), null);
});

test("clearScenario with no scenario is a no-op", () => {
  let n = 0;
  const unsub = onLaneChange(() => n++);
  clearScenario();
  assert.equal(n, 0);
  unsub();
});

test("the scenario survives a lane flip away and back only via re-select", () => {
  // physical clears the scenario; coming back to sim does NOT resurrect
  // it — the baseline run is the sim lane's default state.
  selectScenario("can-jam");
  setLane("physical");
  setLane("sim");
  assert.equal(getScenario(), null);
});

test("a listener may unsubscribe while being notified (snapshot iteration)", () => {
  const calls: string[] = [];
  const unsubA = onLaneChange(() => {
    calls.push("a");
    unsubA(); // removes itself mid-notification
  });
  onLaneChange(() => calls.push("b"));
  setLane("sim");
  // Both ran in this notification (the snapshot held both)…
  assert.deepEqual(calls, ["a", "b"]);
  setLane("physical");
  // …"b" runs again (it is still subscribed), but "a" never does: the
  // mid-notification unsubscribe took, and held.
  assert.deepEqual(calls, ["a", "b", "b"]);
});

test("resetLane restores the default without notifying", () => {
  selectScenario("can-jam");
  let n = 0;
  const unsub = onLaneChange(() => n++);
  resetLane(); // test-only: no notification — tests own their listeners
  assert.equal(getLane(), "physical");
  assert.equal(getScenario(), null);
  assert.equal(n, 0);
  unsub();
});
