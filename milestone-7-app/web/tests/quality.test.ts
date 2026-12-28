// O5 — the quality fold, pinned without a DOM. The panel renders the
// fold's numbers; this file proves the numbers: the family split against
// m1's contract, verdict counts from the log's OWN gate field (never
// recomputed), the mean's null safety, and the citation rule that gates
// every finding claim — cited or blocked, never laundered.
//
// The fixtures mirror the live log's shapes (inspection_recorded with
// model/score_total/gate; the sidecar's evidence dict) because the fold
// reads the contract, not the data.

import { test } from "node:test";
import assert from "node:assert/strict";

import type { EventRecord } from "../src/packages/floor/log.ts";
import type { SidecarFinding } from "../src/packages/floor/panels.ts";
import {
  FAMILY_OF,
  GATE_CONDITIONAL_MIN,
  GATE_PASS_MIN,
  citedEventIds,
  foldQuality,
  splitFindings,
} from "../src/packages/quality/fold.ts";

// --- fixtures -----------------------------------------------------------------

function inspection(
  eventId: string,
  model: string,
  score: unknown,
  gate: string,
  at = "2026-12-25T08:00:00",
): EventRecord {
  return {
    at,
    event_id: eventId,
    type: "inspection_recorded",
    payload: { model, score_total: score, gate, entity_id: "PIN-001" },
  };
}

function finding(
  findingId: string,
  evidence: Record<string, unknown>,
): SidecarFinding {
  return {
    finding_id: findingId,
    source: "watchdog",
    sentence: `claim ${findingId}`,
    evidence,
  };
}

// --- the family split: the contract's families, not the data's ------------------

test("the family split names exactly m1's four gates", () => {
  assert.deepEqual(FAMILY_OF, {
    cv_quality: "graded",
    cv_label: "graded",
    cv_cut: "boolean",
    cv_box: "boolean",
  });
});

test("the band constants are m1's own thresholds, mirrored not invented", () => {
  // quality.py: GATE_PASS_MIN = 7.0, GATE_CONDITIONAL_MIN = 5.0. If m1
  // moves these, the fold and the chart move with them — loudly, here.
  assert.equal(GATE_PASS_MIN, 7.0);
  assert.equal(GATE_CONDITIONAL_MIN, 5.0);
});

// --- the fold ------------------------------------------------------------------

test("foldQuality counts verdicts from the log's own gate field", () => {
  const events = [
    inspection("EV-000001", "cv_quality", 8.5, "pass"),
    inspection("EV-000002", "cv_quality", 6.2, "conditional"),
    inspection("EV-000003", "cv_quality", 4.1, "fail"),
    inspection("EV-000004", "cv_quality", 9.9, "weird"), // a novel verdict is data
  ];

  const fold = foldQuality(events);

  assert.equal(fold.total, 4);
  assert.equal(fold.families.length, 1);
  const row = fold.families[0]!;
  assert.equal(row.model, "cv_quality");
  assert.equal(row.family, "graded");
  assert.equal(row.n, 4);
  assert.equal(row.pass, 1);
  assert.equal(row.conditional, 1);
  assert.equal(row.fail, 1);
  assert.equal(row.other, 1); // "weird" lands in other, never force-fit
});

test("foldQuality ignores events that are not inspections", () => {
  const events: EventRecord[] = [
    {
      at: "2026-12-25T06:00:00",
      event_id: "EV-000001",
      type: "emergency_stock_set",
      payload: { stage: "pineapple", qty: 6 },
    },
    inspection("EV-000002", "cv_cut", 1.0, "pass"),
  ];

  const fold = foldQuality(events);

  assert.equal(fold.total, 1);
  assert.equal(fold.families.length, 1);
  assert.equal(fold.families[0]!.model, "cv_cut");
});

test("foldQuality counts an unknown model but never bands it", () => {
  const events = [
    inspection("EV-000001", "cv_mystery", 8.0, "pass"),
    inspection("EV-000002", "cv_quality", 8.0, "pass"),
  ];

  const fold = foldQuality(events);
  const mystery = fold.families.find((f) => f.model === "cv_mystery");

  assert.ok(mystery !== undefined);
  assert.equal(mystery.family, null); // counted, not banded
  assert.equal(mystery.n, 1);
  assert.equal(mystery.pass, 1);
  assert.deepEqual(mystery.scores, []); // never plotted on the 0-10 scale
  assert.equal(mystery.mean, null);
});

test("foldQuality carries graded scores in log order and averages them", () => {
  const events = [
    inspection("EV-000001", "cv_quality", 8.0, "pass", "2026-12-25T08:00:00"),
    inspection("EV-000002", "cv_quality", 4.0, "fail", "2026-12-25T09:00:00"),
  ];

  const row = foldQuality(events).families[0]!;

  assert.deepEqual(
    row.scores.map((s) => s.score),
    [8.0, 4.0],
  );
  assert.equal(row.mean, 6.0);
});

test("foldQuality's mean is null when no numeric score arrived", () => {
  // A missing score is a hole, never a zero — and a hole in every row
  // leaves the mean null, not 0.
  const events = [
    inspection("EV-000001", "cv_label", null, "pass"),
    inspection("EV-000002", "cv_label", "8.0", "pass"), // a string is not a number
  ];

  const row = foldQuality(events).families[0]!;

  assert.deepEqual(row.scores, []);
  assert.equal(row.mean, null);
  assert.equal(row.n, 2); // still counted — the inspections happened
});

test("foldQuality skips an inspection that names no model", () => {
  const events: EventRecord[] = [
    {
      at: "2026-12-25T08:00:00",
      event_id: "EV-000001",
      type: "inspection_recorded",
      payload: { score_total: 8.0, gate: "pass" }, // no model: not data
    },
  ];

  assert.equal(foldQuality(events).total, 0);
});

// --- citations: cited or blocked, the O5 gate rule -------------------------------

test("citedEventIds keeps only ids that resolve against the known log", () => {
  const f = finding("FND-001", {
    events: ["EV-000001", "EV-9999"], // the second never landed
  });
  const known = new Set(["EV-000001", "EV-000002"]);

  assert.deepEqual(citedEventIds(f, known), ["EV-000001"]);
});

test("citedEventIds harvests nested evidence one level deep, order kept", () => {
  // The evidence's own shape: a list of strings under a key — harvested
  // as-is, in order, alongside direct strings.
  const f = finding("FND-002", {
    refs: ["EV-000003", "not-an-id", 42],
    other: "EV-000004",
  });
  const known = new Set(["EV-000003", "EV-000004"]);

  assert.deepEqual(citedEventIds(f, known), ["EV-000003", "EV-000004"]);
});

test("citedEventIds does not dig past the documented nesting depth", () => {
  // The fold's contract is ONE level of nesting. A deeper shape is not
  // harvested — such a claim lands in the blocked count (the honest
  // remainder), never in a silent guess about where ids hide.
  const f = finding("FND-002b", {
    detail: { refs: ["EV-000003"] }, // two levels down: out of contract
  });
  const known = new Set(["EV-000003"]);

  assert.deepEqual(citedEventIds(f, known), []);
});

test("citedEventIds dedupes and ignores ids that only look right", () => {
  const f = finding("FND-003", {
    events: ["EV-000001", "EV-000001", "EV-12", "EV-000001x"],
  });
  const known = new Set(["EV-000001", "EV-12"]);

  // EV-12 fails the shape (needs 4+ digits); EV-000001x fails the shape;
  // the duplicate collapses.
  assert.deepEqual(citedEventIds(f, known), ["EV-000001"]);
});

test("splitFindings renders cited findings and blocks uncited claims", () => {
  const events = [
    inspection("EV-000001", "cv_quality", 8.0, "pass"),
    inspection("EV-000002", "cv_quality", 7.5, "pass"),
  ];
  const sidecar = [
    finding("FND-001", { events: ["EV-000001"] }), // cited
    finding("FND-002", { events: ["EV-9999"] }), // claimed, unresolved -> blocked
    finding("FND-003", {}), // no evidence at all -> blocked
  ];

  const split = splitFindings(sidecar, events);

  assert.deepEqual(
    split.cited.map((c) => c.finding.finding_id),
    ["FND-001"],
  );
  assert.deepEqual(split.cited[0]!.cites, ["EV-000001"]);
  assert.deepEqual(
    split.blocked.map((b) => b.finding_id),
    ["FND-002", "FND-003"],
  );
});

test("splitFindings on an empty sidecar blocks nothing and cites nothing", () => {
  // The live twin's honest state: the M1 run wrote no findings.
  const split = splitFindings([], []);
  assert.deepEqual(split.cited, []);
  assert.deepEqual(split.blocked, []);
});