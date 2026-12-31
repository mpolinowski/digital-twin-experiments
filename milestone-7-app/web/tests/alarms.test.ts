// O4 — the alarms surface's model, pinned without a DOM: the bell's merge
// semantics (counts sum, worst severity wins, ANY error fails closed), the
// poll store's PURE selectors (decision index, lifecycle, P9 visibility,
// P5 groups, the lane's newest-first inversion), and the language layer
// (kind labels, wall-clock slicing, fact rows — labels only, never prose
// the backend didn't send).
//
// The poll loop itself (fetch, in-flight guard, STALE_AFTER) and the
// openers are exercised live in the dev loop (O4 evidence) — the same
// convention as the floor's badge state machine and the pop-up anatomy.

import { test } from "node:test";
import assert from "node:assert/strict";

import { mergeBell, bellClass, bellTitle } from "../src/shell/bell.ts";
import type { BellState } from "../src/registry/registry.ts";
import {
  decisionIndex,
  lifecycleOf,
  worstSeverity,
  p9Visible,
  p5Groups,
  auditNewestFirst,
  type AlarmsState,
} from "../src/packages/alarms/state.ts";
import {
  kindLabel,
  wallClock,
  violationTime,
  fieldFacts,
  eventPlain,
} from "../src/packages/alarms/text.ts";
import type { AuditEntry, Violation } from "../src/api/client.ts";

// --- fixtures -----------------------------------------------------------------

function violation(over: Partial<Violation> = {}): Violation {
  return {
    id: "gate_failed:PIN-001#1",
    kind: "gate_failed",
    subject: "PIN-001",
    check: "gate",
    severity: "high",
    fields: { gate: "QC-1", entity_id: "PIN-001" },
    evidence: {},
    ...over,
  };
}

function decision(over: Partial<AuditEntry> = {}): AuditEntry {
  return {
    line: 1,
    at: "2026-12-28T14:00:00+00:00",
    actor: "ops",
    action: "ack",
    target: { kind: "violation", id: "gate_failed:PIN-001#1" },
    origin: "ui",
    ...over,
  };
}

function state(over: Partial<AlarmsState> = {}): AlarmsState {
  return {
    status: "ok",
    violations: [],
    audit: [],
    auditNote: null,
    auditTruncated: false,
    lastOkAt: null,
    errorDetail: null,
    failures: 0,
    simGap: false,
    ...over,
  };
}

// --- the bell's merge (shell/bell.ts) ------------------------------------------

test("mergeBell with no packages is a quiet, healthy bell", () => {
  assert.deepEqual(mergeBell([]), { count: 0, worst: null, error: false, detail: null });
});

test("mergeBell skips silent packages without counting them", () => {
  const merged = mergeBell([
    null,
    { count: 2, worst: "medium", error: false, detail: null },
    null,
  ]);
  assert.deepEqual(merged, { count: 2, worst: "medium", error: false, detail: null });
});

test("mergeBell sums counts across packages", () => {
  const merged = mergeBell([
    { count: 2, worst: "low", error: false, detail: null },
    { count: 3, worst: null, error: false, detail: null },
  ]);
  assert.equal(merged.count, 5);
});

test("mergeBell: the worst severity wins (high > medium > low)", () => {
  const merged = mergeBell([
    { count: 1, worst: "medium", error: false, detail: null },
    { count: 1, worst: "high", error: false, detail: null },
    { count: 1, worst: "low", error: false, detail: null },
  ]);
  assert.equal(merged.worst, "high");
});

test("mergeBell: ANY package's error fails the bell closed — counts and all", () => {
  const merged = mergeBell([
    { count: 4, worst: "high", error: false, detail: null },
    { count: 0, worst: null, error: true, detail: null },
  ]);
  assert.equal(merged.error, true);
  // The count still sums: the bell shows what it knows AND says it is blind.
  assert.equal(merged.count, 4);
});

test("mergeBell carries the error reason into one tooltip sentence", () => {
  const single = mergeBell([
    { count: 0, worst: null, error: true, detail: "GET /v1/audit failed: HTTP 403" },
  ]);
  assert.equal(single.detail, "GET /v1/audit failed: HTTP 403");
  // Two refused lanes name both, in the edge's words, joined — the
  // deactivated bell must not hide half the refusal.
  const both = mergeBell([
    { count: 0, worst: null, error: true, detail: "GET /v1/alarms failed: HTTP 403" },
    { count: 0, worst: null, error: true, detail: "GET /v1/audit failed: HTTP 403" },
  ]);
  assert.equal(
    both.detail,
    "GET /v1/alarms failed: HTTP 403 · GET /v1/audit failed: HTTP 403",
  );
  // A healthy package's null detail never leaks into the refusal.
  const quiet = mergeBell([{ count: 1, worst: "low", error: false, detail: null }]);
  assert.equal(quiet.detail, null);
});

test("bellClass: error outranks severity; a quiet bell carries no severity", () => {
  assert.equal(
    bellClass({ count: 0, worst: null, error: true, detail: null }),
    "bell bell-error",
  );
  assert.equal(
    bellClass({ count: 3, worst: "high", error: true, detail: null }),
    "bell bell-error",
  );
  assert.equal(
    bellClass({ count: 0, worst: "high", error: false, detail: null }),
    "bell bell-quiet",
  );
  assert.equal(
    bellClass({ count: 2, worst: "medium", error: false, detail: null }),
    "bell bell-medium",
  );
  assert.equal(bellClass({ count: 1, worst: null, error: false, detail: null }), "bell");
});

test("bellTitle never shows a confident 0 on an error", () => {
  const err = bellTitle({ count: 0, worst: null, error: true, detail: null });
  assert.ok(!err.includes("0"));
  assert.ok(bellTitle({ count: 3, worst: null, error: false, detail: null }).startsWith("3 ·"));
});

test("bellTitle names the edge's words after the unknown-count sentence", () => {
  const named = bellTitle({
    count: 0,
    worst: null,
    error: true,
    detail: "GET /v1/audit failed: HTTP 403",
  });
  assert.ok(named.includes("GET /v1/audit failed: HTTP 403"));
  assert.ok(!named.includes("0 ·"));
});

// --- the poll store's pure selectors (state.ts) --------------------------------

test("decisionIndex: the route's ascending order means the LATEST row wins", () => {
  const idx = decisionIndex([
    decision({ line: 1, action: "ack", at: "2026-12-28T14:00:00+00:00" }),
    decision({ line: 2, action: "resolve", at: "2026-12-28T14:05:00+00:00" }),
  ]);
  assert.equal(idx.get("gate_failed:PIN-001#1")?.action, "resolve");
});

test("decisionIndex keeps rows for targets that never fired — the lane is the record", () => {
  const idx = decisionIndex([decision({ target: { kind: "violation", id: "gone#1" } })]);
  assert.ok(idx.has("gone#1"));
});

test("lifecycleOf: no row is New, ack is Acked, resolve is Resolved", () => {
  const idx = decisionIndex([
    decision({ target: { kind: "violation", id: "a#1" }, action: "ack" }),
    decision({ target: { kind: "violation", id: "b#1" }, action: "resolve" }),
  ]);
  assert.equal(lifecycleOf("c#1", idx), "new");
  assert.equal(lifecycleOf("a#1", idx), "acked");
  assert.equal(lifecycleOf("b#1", idx), "resolved");
});

test("worstSeverity: empty set is null; a novel severity word ranks below every known one", () => {
  assert.equal(worstSeverity([]), null);
  assert.equal(
    worstSeverity([violation({ severity: "medium" }), violation({ severity: "high" })]),
    "high",
  );
  assert.equal(worstSeverity([violation({ severity: "critical" })]), null);
});

test("p9Visible: Active hides resolved rows; New keeps only undecided ones", () => {
  const st = state({
    violations: [
      violation({ id: "a#1" }), // new
      violation({ id: "b#1" }), // acked
      violation({ id: "c#1" }), // resolved
    ],
    audit: [
      decision({ target: { kind: "violation", id: "b#1" }, action: "ack" }),
      decision({ target: { kind: "violation", id: "c#1" }, action: "resolve" }),
    ],
  });
  const active = p9Visible(st, { tab: "active", severity: null, subject: null });
  assert.deepEqual(active.map((r) => r.v.id), ["a#1", "b#1"]);
  const fresh = p9Visible(st, { tab: "new", severity: null, subject: null });
  assert.deepEqual(fresh.map((r) => r.v.id), ["a#1"]);
  const all = p9Visible(st, { tab: "all", severity: null, subject: null });
  assert.equal(all.length, 3);
});

test("p9Visible: severity and subject filters compose with the tab", () => {
  const st = state({
    violations: [
      violation({ id: "a#1", severity: "high", subject: "CUT-01" }),
      violation({ id: "b#1", severity: "medium", subject: "PACK-02" }),
    ],
  });
  const rows = p9Visible(st, { tab: "all", severity: "medium", subject: null });
  assert.deepEqual(rows.map((r) => r.v.id), ["b#1"]);
  const both = p9Visible(st, { tab: "all", severity: "high", subject: "CUT-01" });
  assert.deepEqual(both.map((r) => r.v.id), ["a#1"]);
});

test("p5Groups: all three urgency groups always exist — a missing section would hide the absence", () => {
  const st = state({
    violations: [violation({ severity: "medium" }), violation({ severity: "low" })],
  });
  const groups = p5Groups(st);
  assert.deepEqual(groups.map((g) => g.severity), ["high", "medium", "low"]);
  assert.deepEqual(groups[0].violations, []); // Now: empty but present
  assert.equal(groups[1].violations.length, 1);
});

test("auditNewestFirst inverts for display and never mutates the route's order", () => {
  const entries = [
    decision({ line: 1, at: "2026-12-28T14:00:00+00:00" }),
    decision({ line: 2, at: "2026-12-28T14:05:00+00:00" }),
  ];
  const newest = auditNewestFirst(entries);
  assert.equal(newest[0].line, 2);
  assert.equal(entries[0].line, 1); // the store's order is untouched
});

// --- the language layer (text.ts) -----------------------------------------------

test("kindLabel: known kinds get labels; novel kinds render their own name", () => {
  assert.equal(kindLabel("gate_failed"), "Gate failed");
  assert.equal(kindLabel("wip_age_exceeded"), "WIP age exceeded");
  assert.equal(kindLabel("quantum_fluctuation"), "quantum_fluctuation");
});

test("wallClock slices the string's own frame — no timezone math, ever", () => {
  assert.equal(wallClock("2026-12-28T14:01:35.322560+00:00"), "14:01:35");
  assert.equal(wallClock("2026-12-28T06:00"), "06:00");
  assert.equal(wallClock("2026-12-28"), null); // no T: no clock
  assert.equal(wallClock("not-a-timestamp"), null);
});

test("violationTime: fields' own stamp first, then the evidence stamp, else null", () => {
  assert.equal(
    violationTime(violation({ kind: "machine_down", fields: { as_of: "2026-12-28T09:30:00+00:00" } })),
    "09:30:00",
  );
  assert.equal(
    violationTime(
      violation({
        kind: "wip_age_exceeded",
        fields: {},
        evidence: { as_of: "2026-12-28T10:15:00+00:00" },
      }),
    ),
    "10:15:00",
  );
  // Most kinds state NO time — the scan time is not a violation time.
  assert.equal(violationTime(violation()), null);
});

test("fieldFacts: the twin's own vocabulary, verbatim; absent fields are dropped", () => {
  assert.equal(
    fieldFacts(violation({ fields: { gate: "QC-1", entity_id: "PIN-001", missing: null } })),
    "gate: QC-1 · entity_id: PIN-001",
  );
  assert.equal(fieldFacts(violation({ fields: {} })), "");
});

test("eventPlain: label plus payload facts — the only sentence scaffolding this layer adds", () => {
  assert.equal(
    eventPlain({
      at: "2026-12-28T14:00:00+00:00",
      event_id: "e1",
      type: "order_placed",
      payload: { order_id: "ORD-7" },
    }),
    "Order placed — order_id: ORD-7",
  );
  assert.equal(
    eventPlain({
      at: "2026-12-28T14:00:00+00:00",
      event_id: "e2",
      type: "something_new",
      payload: {},
    }),
    "something_new",
  );
});