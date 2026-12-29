// The P1 plan curve's pure brain (O6) — deviation-report facts in, chart
// data out. No DOM, no fetching, no locale: if this file passes, the
// curve's arithmetic is honest; the opener only draws what comes back.
//
// The served folds' real shape (verified against the gateway's /v1/sim):
// eight boundaries, plan minutes cumulative from BASE_TIME, both folds
// clean (findings [], deltas {}). The fixtures here lean on that shape
// and then BREAK it on purpose — the named-gap paths are the point.

import { test } from "node:test";
import assert from "node:assert/strict";

import type { DeviationReport } from "../src/api/sim.ts";
import type { EventRecord } from "../src/packages/floor/log.ts";
import {
  deviationCurve,
  isCleanReport,
  unitDotPoints,
  foldEpochMs,
} from "../src/packages/floor/curve.ts";

// The served plan's own boundaries, in flow order (plan minutes).
const PLAN: Record<string, number> = {
  receiving: 125,
  quality: 130,
  cut: 136,
  canning: 142,
  packing: 160,
  loading: 166,
  shipped: 245,
  cycle_closed: 246,
};

function report(over: Partial<DeviationReport> = {}): DeviationReport {
  return {
    lane: "simulation",
    plan: { ...PLAN },
    actuals_min: { ...PLAN },
    deltas_min: {},
    findings: [],
    ...over,
  };
}

function stepEvent(step: string, at: string): EventRecord {
  return {
    at,
    event_id: `SIM-${step}`,
    type: "entity_step_passed",
    payload: { entity_id: "CAN-001", step },
  };
}

// --- deviationCurve ------------------------------------------------------

test("boundaries come out in the PLAN's own minute order", () => {
  // Insertion order scrambled on purpose: the sort is by plan minutes,
  // never by Object.keys order.
  const r = report({
    plan: { shipped: 245, receiving: 125, cut: 136 },
    actuals_min: { shipped: 245, receiving: 125, cut: 136 },
  });
  const curve = deviationCurve(r);
  assert.deepEqual(curve.boundaries, ["receiving", "cut", "shipped"]);
  assert.deepEqual(curve.plan, [125, 136, 245]);
  assert.deepEqual(curve.actuals, [125, 136, 245]);
  assert.deepEqual(curve.skipped, []);
});

test("equal plan minutes break the tie by boundary key, stably", () => {
  const r = report({
    plan: { packing: 160, loading: 160 },
    actuals_min: { packing: 160, loading: 160 },
  });
  const curve = deviationCurve(r);
  assert.deepEqual(curve.boundaries, ["loading", "packing"]);
});

test("a boundary missing its actual is NAMED in skipped, never placed", () => {
  const r = report({
    plan: { receiving: 125, cut: 136 },
    actuals_min: { receiving: 125 }, // cut never completed
  });
  const curve = deviationCurve(r);
  assert.deepEqual(curve.boundaries, ["receiving"]);
  assert.deepEqual(curve.skipped, ["cut"]);
});

test("an actuals-only key is named, never guessed onto the axis", () => {
  // No planned x exists for it — drawing it would invent a position.
  const r = report({
    plan: { receiving: 125 },
    actuals_min: { receiving: 125, ghost_step: 200 },
  });
  const curve = deviationCurve(r);
  assert.deepEqual(curve.boundaries, ["receiving"]);
  assert.deepEqual(curve.skipped, ["ghost_step"]);
});

test("the served eight-boundary fold places all eight (no skips)", () => {
  const curve = deviationCurve(report());
  assert.equal(curve.boundaries.length, 8);
  assert.deepEqual(curve.skipped, []);
  // Flow order: receiving first, cycle_closed last.
  assert.equal(curve.boundaries[0], "receiving");
  assert.equal(curve.boundaries[7], "cycle_closed");
});

// --- isCleanReport -------------------------------------------------------

test("findings [] and deltas {} — the fold's own verdict: clean", () => {
  assert.equal(isCleanReport(report()), true);
});

test("one delta makes the fold unclean, even with no findings", () => {
  assert.equal(isCleanReport(report({ deltas_min: { cut: 3 } })), false);
});

test("one finding makes the fold unclean, even with no deltas", () => {
  // Every field of DeviationFinding is optional — an empty finding is
  // still a finding. The fold's vocabulary, rendered as data.
  assert.equal(isCleanReport(report({ findings: [{}] })), false);
});

// --- foldEpochMs ---------------------------------------------------------

test("the epoch is the EARLIEST event's timestamp, not the first row", () => {
  // Rows arrive in log order, not time order — min wins.
  const epoch = foldEpochMs([
    stepEvent("cut", "2026-12-25T08:16:00Z"),
    stepEvent("receiving", "2026-12-25T06:00:00Z"),
    stepEvent("canning", "2026-12-25T07:00:00Z"),
  ]);
  assert.equal(epoch, Date.parse("2026-12-25T06:00:00Z"));
});

test("an empty fold has NO epoch — null, never a fabricated zero", () => {
  assert.equal(foldEpochMs([]), null);
});

// --- unitDotPoints -------------------------------------------------------

test("step markers land on (boundary index, minutes from epoch)", () => {
  const curve = deviationCurve(report());
  const epoch = Date.parse("2026-12-25T06:00:00Z"); // BASE_TIME
  // cut is boundary index 2; 08:16 UTC is 136 minutes after 06:00.
  const dots = unitDotPoints([stepEvent("cut", "2026-12-25T08:16:00Z")], curve, epoch);
  assert.deepEqual(dots, [{ x: 2, y: 136 }]);
});

test("a step that is not a boundary of this fold gets no dot", () => {
  // The curve's key set is the served fold's own; a step outside it has
  // nowhere to land — skipped, never stretched onto a guessed x.
  const curve = deviationCurve(report());
  const epoch = Date.parse("2026-12-25T06:00:00Z");
  const dots = unitDotPoints(
    [stepEvent("not_a_boundary", "2026-12-25T07:00:00Z")],
    curve,
    epoch,
  );
  assert.deepEqual(dots, []);
});

test("a record whose payload carries no step string is skipped", () => {
  const curve = deviationCurve(report());
  const epoch = Date.parse("2026-12-25T06:00:00Z");
  const dots = unitDotPoints(
    [
      {
        at: "2026-12-25T07:00:00Z",
        event_id: "SIM-X",
        type: "entity_step_passed",
        payload: { entity_id: "CAN-001", step: 42 }, // not a string
      },
    ],
    curve,
    epoch,
  );
  assert.deepEqual(dots, []);
});

test("no epoch (empty fold) means no dots — the named gap, not a zero", () => {
  const curve = deviationCurve(report());
  assert.deepEqual(unitDotPoints([stepEvent("cut", "2026-12-25T08:16:00Z")], curve, null), []);
});

test("an empty curve means no dots, whatever the events say", () => {
  const dots = unitDotPoints(
    [stepEvent("cut", "2026-12-25T08:16:00Z")],
    { boundaries: [], plan: [], actuals: [], skipped: [] },
    Date.parse("2026-12-25T06:00:00Z"),
  );
  assert.deepEqual(dots, []);
});
