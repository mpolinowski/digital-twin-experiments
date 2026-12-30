// N4 panel tests — the replacements for milestone-1-app's deferred M4
// viewer tests (mapped in tests/test_m4.py's docstring):
//
//   test_throughput_is_cumulative_per_step        -> throughput block
//   test_orders_panel_tracks_the_lifecycle        -> orders block
//   test_findings_panel_log_outranks_sidecar_status -> findings block
//   test_clean_run_findings_panel_is_empty        -> clean-run block
//
// They run over the COMMITTED evidence dirs — run/ (clean cycle) and
// run-findings/ (ts_desync cycle + the agent demo's real MCP resolution)
// — so the assertions land on real logs, not mocks. No DOM: the panels
// are pure functions of (events, tMs), asserted with node --test.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { parseAtMs } from "../src/packages/floor/position.ts";
import {
  mergeEventRows,
  parseLog,
  type EventRecord,
} from "../src/packages/floor/log.ts";
import {
  escalationsAt,
  findingsAt,
  gatesAt,
  ordersAt,
  stationTemps,
  telemetryAt,
  throughputAt,
  type SidecarFinding,
} from "../src/packages/floor/panels.ts";

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = join(HERE, "fixtures"); // committed evidence fixtures (tests/fixtures/)

function loadLog(rel: string): EventRecord[] {
  return parseLog(readFileSync(join(ROOT, rel), "utf-8"));
}
function loadSidecar(rel: string): SidecarFinding[] {
  return readFileSync(join(ROOT, rel), "utf-8")
    .split("\n")
    .filter((l) => l.trim().length > 0)
    .map((l) => JSON.parse(l) as SidecarFinding);
}

const cleanEvents = loadLog(join("run", "events.jsonl"));
const findingsEvents = loadLog(join("run-findings", "events.jsonl"));
const findingsSidecar = loadSidecar(join("run-findings", "findings.jsonl"));

const T_START = parseAtMs("2026-12-25T06:00:00");
const T_SHIFT_END = parseAtMs("2026-12-25T10:06:00"); // clean log's last event
const T_BEFORE_DESYNC = parseAtMs("2026-12-25T12:00:00"); // after cycle, before the demo
const T_END = parseAtMs("2026-12-25T14:14:15"); // after finding_resolved

// --- throughput (replaces test_throughput_is_cumulative_per_step) ----------------

test("throughput over the committed clean log is cumulative per step and never resets", () => {
  // GIVEN the clean cycle's canonical log:
  // WHEN folding step_passed counts at every sample minute:
  const samples: Array<Record<string, number>> = [];
  for (let m = 0; m <= 246; m += 10) {
    samples.push(throughputAt(cleanEvents, T_START + m * 60_000));
  }
  // THEN counts only climb, and the end state matches M4's summary:
  const steps = ["quality", "cut", "canning", "packing", "loading"];
  for (const step of steps) {
    let prev = 0;
    for (const s of samples) {
      const n = s[step] ?? 0;
      assert.ok(n >= prev, `${step} went backwards: ${prev} -> ${n}`);
      prev = n;
    }
  }
  const end = throughputAt(cleanEvents, T_END);
  assert.equal(end["quality"], 24);
  assert.equal(end["cut"], 24);
  assert.equal(end["canning"], 24);
  assert.equal(end["packing"], 4);
  assert.equal(end["loading"], 4);
  // AND before the shift starts, nothing has passed:
  assert.deepEqual(throughputAt(cleanEvents, T_START - 1), {});
});

// --- orders (replaces test_orders_panel_tracks_the_lifecycle) ---------------------

test("orders panel tracks the full lifecycle: placed -> shipped -> closed", () => {
  // GIVEN the clean cycle's log:
  // BEFORE the order exists:
  assert.deepEqual(ordersAt(cleanEvents, T_START - 1), []);
  // WHEN crossing order_placed (06:00):
  const placed = ordersAt(cleanEvents, T_START);
  assert.equal(placed.length, 1);
  assert.equal(placed[0].order_id, "ORD-2026-0001");
  assert.equal(placed[0].status, "placed");
  assert.equal(placed[0].customer, "Demo Grocer Co.");
  // WHEN crossing order_shipped (09:50):
  const shipped = ordersAt(cleanEvents, parseAtMs("2026-12-25T09:50:00"));
  assert.equal(shipped[0].status, "shipped");
  assert.ok(shipped[0].shipped_at !== null);
  // THEN at the end of the log the order shows its full lifecycle:
  const final = ordersAt(cleanEvents, T_END);
  assert.equal(final[0].order_id, "ORD-2026-0001");
  assert.equal(final[0].status, "closed");
  assert.ok(final[0].closed_at !== null);
  assert.ok(final[0].shipped_at !== null);
});

// --- quality gates ------------------------------------------------------------------

test("quality gates count pass/conditional/fail and list every non-pass", () => {
  // GIVEN the clean cycle — every gate passed:
  const end = gatesAt(cleanEvents, T_END);
  assert.equal(end.counts.pass, 80);
  assert.equal(end.counts.conditional, 0);
  assert.equal(end.counts.fail, 0);
  assert.deepEqual(end.non_pass, []);
  // AND before the shift:
  const start = gatesAt(cleanEvents, T_START - 1);
  assert.deepEqual(start.counts, { pass: 0, conditional: 0, fail: 0 });
});

test("gatesAt captures conditional and fail gates in the non_pass list", () => {
  // GIVEN a synthetic log with one conditional and one fail inspection:
  const synthetic: EventRecord[] = [
    {
      at: "2026-12-25T08:00:00",
      event_id: "EV-1",
      type: "inspection_recorded",
      payload: {
        entity_id: "PIN-099", step: "quality", gate: "conditional",
        decision: "manual", score_total: 5.5, reasons: ["discolouration"],
      },
    },
    {
      at: "2026-12-25T08:01:00",
      event_id: "EV-2",
      type: "inspection_recorded",
      payload: {
        entity_id: "CAN-099", step: "canning", gate: "fail",
        decision: "auto", score_total: 9.0, reasons: ["seal"],
      },
    },
  ];
  // WHEN folding after both:
  const g = gatesAt(synthetic, parseAtMs("2026-12-25T09:00:00"));
  // THEN counts split and non_pass carries both, with reasons:
  assert.deepEqual(g.counts, { pass: 0, conditional: 1, fail: 1 });
  assert.equal(g.non_pass.length, 2);
  assert.deepEqual(g.non_pass[0], {
    entity_id: "PIN-099", step: "quality", gate: "conditional",
    score_total: 5.5, reasons: ["discolouration"],
  });
  assert.equal(g.non_pass[1].gate, "fail");
});

// --- the fresh-boot gap regression (MISSION.md finding, 2026-12-30) ----------------
//
// The live flood pushes the canonical head out of /v1/events' tail
// window (MAX_LIMIT 1000), so a fresh boot folded a HEADLESS window:
// the WIP/TP/gate rows built from nothing and reported zero — silently
// wrong. The store now seeds the full fold history at boot
// (HISTORY_SEED_TYPES) and merges the window on top (mergeEventRows).
// These pin the folds over the seeded union: the canonical counts land
// even though the window no longer carries them — and the old
// headless-window behavior is pinned beside them, so the regression can
// never come back quietly.

test("throughputAt over the seeded union counts canonical rows the window pushed out", () => {
  // GIVEN a fresh boot onto a long live log — the seed carries the
  // canonical step rows, the window carries only flood telemetry:
  const seed: EventRecord[] = [
    { line: 12, at: "2026-12-25T07:00:00", event_id: "EV-S1", type: "entity_step_passed", payload: { step: "cut" } },
    { line: 13, at: "2026-12-25T07:01:00", event_id: "EV-S2", type: "entity_step_passed", payload: { step: "cut" } },
    { line: 14, at: "2026-12-25T07:02:00", event_id: "EV-S3", type: "entity_step_passed", payload: { step: "ship" } },
  ];
  const windowed: EventRecord[] = [
    { line: 3025, at: "2026-12-25T13:00:00", event_id: "EV-W1", type: "telemetry_read", payload: {} },
    { line: 3026, at: "2026-12-25T13:00:30", event_id: "EV-W2", type: "telemetry_read", payload: {} },
  ];

  // WHEN the store merges seed + window (the boot write):
  const seeded = mergeEventRows(seed, windowed);

  // THEN the TP fold counts the canonical rows:
  const tp = throughputAt(seeded, parseAtMs("2026-12-25T14:00:00"));
  assert.equal(tp["cut"], 2);
  assert.equal(tp["ship"], 1);

  // AND the regression itself, pinned: folding the window ALONE (the
  // old behavior) reports nothing — that zero is the bug.
  assert.deepEqual(throughputAt(windowed, parseAtMs("2026-12-25T14:00:00")), {});
});

test("gatesAt over the seeded union counts canonical inspections the window pushed out", () => {
  const seed: EventRecord[] = [
    { line: 50, at: "2026-12-25T08:00:00", event_id: "EV-G1", type: "inspection_recorded", payload: { entity_id: "PIN-001", step: "quality", gate: "pass", score_total: 9.1, reasons: [] } },
    { line: 51, at: "2026-12-25T08:01:00", event_id: "EV-G2", type: "inspection_recorded", payload: { entity_id: "CAN-001", step: "canning", gate: "pass", score_total: 8.8, reasons: [] } },
  ];
  const windowed: EventRecord[] = [
    { line: 3100, at: "2026-12-25T13:00:00", event_id: "EV-G3", type: "inspection_recorded", payload: { entity_id: "PIN-900", step: "quality", gate: "fail", score_total: 3.0, reasons: ["seal"] } },
  ];

  const seeded = mergeEventRows(seed, windowed);
  const g = gatesAt(seeded, parseAtMs("2026-12-25T14:00:00"));

  // THEN the canonical passes count AND the window's own fail still lands:
  assert.deepEqual(g.counts, { pass: 2, conditional: 0, fail: 1 });
  assert.equal(g.non_pass.length, 1);
  assert.equal(g.non_pass[0].entity_id, "PIN-900");
});

// --- findings (replaces test_findings_panel_log_outranks_sidecar_status
//            and test_clean_run_findings_panel_is_empty) ----------------------------

test("findings: the log's finding_resolved outranks the sidecar's stale open status", () => {
  // GIVEN the committed ts_desync evidence: the watchdog sidecar still
  // says FND-W-001 is open, while the log carries the agent demo's
  // finding_resolved (real MCP resolve_escalation, wall-clock ts):
  assert.equal(findingsSidecar[0].finding_id, "FND-W-001");
  assert.equal(findingsSidecar[0].status, "open");
  // WHEN folding before the demo ran (shift end is 10:06, demo 14:14):
  const mid = findingsAt(findingsEvents, findingsSidecar, T_BEFORE_DESYNC);
  // THEN the sidecar fact is visible (whole-log merge), still open:
  assert.equal(mid.length, 1);
  assert.equal(mid[0].finding_id, "FND-W-001");
  assert.equal(mid[0].status, "open");
  assert.equal(mid[0].check, "timing_plausibility");
  // WHEN crossing the finding_resolved event:
  const end = findingsAt(findingsEvents, findingsSidecar, T_END);
  // THEN the log wins — resolved, with the human's resolution text:
  assert.equal(end[0].status, "resolved");
  assert.equal(end[0].resolved_by, "human");
  assert.ok((end[0].resolution ?? "").includes("CAN-003"));
});

test("clean run findings panel is empty — no findings anywhere", () => {
  // GIVEN the committed clean run: no finding events, no sidecar file:
  const rows = findingsAt(cleanEvents, [], T_END);
  // THEN the panel is empty:
  assert.deepEqual(rows, []);
});

// --- escalations ----------------------------------------------------------------------

test("escalations track opened -> resolved over the demo's real MCP call", () => {
  // GIVEN the ts_desync evidence (ESC-W-001 opened at 14:14:12 by the
  // watchdog scan, resolved at 14:14:14 by the agent demo):
  const before = escalationsAt(findingsEvents, T_BEFORE_DESYNC);
  assert.deepEqual(before, []); // nothing before the watchdog ran
  const end = escalationsAt(findingsEvents, T_END);
  // THEN the full lifecycle is on the panel:
  assert.equal(end.length, 1);
  assert.equal(end[0].escalation_id, "ESC-W-001");
  assert.equal(end[0].severity, "high");
  assert.equal(end[0].entity_id, "CAN-003");
  assert.ok(end[0].resolved_at !== null);
  assert.equal(end[0].resolved_by, "human");
});

// --- telemetry ------------------------------------------------------------------------

test("cold-store telemetry: series, latest value, and the quality band", () => {
  // GIVEN the clean log's telemetry_read events:
  const series = telemetryAt(cleanEvents, T_END, "cold_store", "temp_c");
  // THEN one series, three points, latest 3.9 — inside [2.0, 6.0]:
  assert.equal(series.length, 1);
  assert.equal(series[0].points.length, 3);
  assert.equal(series[0].latest, 3.9);
  for (const p of series[0].points) {
    assert.ok(p.value >= 2.0 && p.value <= 6.0, `out of band: ${p.value}`);
  }
  // AND before the first reading there is no series:
  assert.deepEqual(telemetryAt(cleanEvents, parseAtMs("2026-12-25T07:00:00")), []);
});

// --- station temperature (P2 pill row, O2 flag #1 honest-empty) ----------------

test("stationTemps: the layout's rooms fold through the telemetry fold — cold_store carries the twin's only series", () => {
  // GIVEN the clean log (3 telemetry_read rows, all cold_store/temp_c) and
  // the layout's own room ids:
  const rooms = [
    { id: "cold_store", label: "COLD STORE" },
    { id: "cut", label: "CUT" },
    { id: "ship", label: "SHIP" },
  ];

  // WHEN each room folds through the same telemetry fold as the cold panel:
  const temps = stationTemps(rooms, cleanEvents, T_END);

  // THEN cold_store shows its real latest (3.9) — and every room with no
  // series is null, which the UI renders as "—", never an invented number:
  const cold = temps.find((s) => s.roomId === "cold_store");
  assert.equal(cold?.latest, 3.9);
  assert.equal(temps.find((s) => s.roomId === "cut")?.latest, null);
  assert.equal(temps.find((s) => s.roomId === "ship")?.latest, null);
  // AND labels ride through untouched — data, never invented here:
  assert.equal(cold?.label, "COLD STORE");
});

test("stationTemps: scrub before the first reading — every pill is honestly empty", () => {
  // GIVEN a cursor before the clean log's first telemetry_read:
  const temps = stationTemps(
    [{ id: "cold_store", label: "COLD STORE" }],
    cleanEvents,
    parseAtMs("2026-12-25T07:00:00"),
  );

  // THEN the pill is null even for the zone that HAS a series later —
  // the fold scrubs honestly, same contract as telemetryAt:
  assert.equal(temps[0].latest, null);
});

// --- backdating defence -------------------------------------------------------------------

function ev(type: string, at: string, payload: Record<string, unknown>): EventRecord {
  return { at, event_id: `${type}#${at}`, type, payload };
}

test("orders: a lifecycle event listed before its parent is not silently dropped", () => {
  // GIVEN a log where order_shipped sits BEFORE its order_placed row
  // (a backdated injection — the hazard position.ts sorts around):
  const events: EventRecord[] = [
    ev("order_shipped", "2026-12-25T06:05:00", { order_id: "ORD-BACK", shipped_at: "2026-12-25T06:05:00" }),
    ev("order_placed", "2026-12-25T06:10:00", { order_id: "ORD-BACK", customer: "C", product: "P", qty_cans: 6, qty_boxes: 1 }),
  ];
  // WHEN the cursor is before the parent exists, THEN the row is absent —
  // scrub honesty, not a dropped event:
  assert.deepEqual(ordersAt(events, parseAtMs("2026-12-25T06:07:00")), []);
  // WHEN the cursor passes the parent, THEN the transition applies on top
  // of the freshly created row — a single-pass fold would have missed it
  // and left the order stuck at "placed" forever:
  const rows = ordersAt(events, parseAtMs("2026-12-25T06:20:00"));
  assert.equal(rows.length, 1);
  assert.equal(rows[0].status, "shipped");
  assert.ok(rows[0].shipped_at !== null);
});

test("escalations: a resolution listed before its opening event still lands", () => {
  // GIVEN escalation_resolved listed BEFORE escalation_opened (same
  // backdating hazard as ordersAt):
  const events: EventRecord[] = [
    ev("escalation_resolved", "2026-12-25T06:05:00", {
      escalation_id: "ESC-BACK",
      resolved_by: "human",
      resolution: "fixed",
    }),
    ev("escalation_opened", "2026-12-25T06:10:00", {
      escalation_id: "ESC-BACK",
      severity: "warn",
      entity_id: "BOX-1",
      step: "packing",
    }),
  ];
  // WHEN the cursor is past both events, THEN the row exists AND is
  // resolved — the resolution must not vanish into a missing parent:
  const rows = escalationsAt(events, parseAtMs("2026-12-25T06:20:00"));
  assert.equal(rows.length, 1);
  assert.equal(rows[0].escalation_id, "ESC-BACK");
  assert.ok(rows[0].resolved_at !== null);
  assert.equal(rows[0].resolved_by, "human");
  assert.equal(rows[0].resolution, "fixed");
});

test("findings: a static 'resolved' in the sidecar cannot bypass the time gate", () => {
  // GIVEN a sidecar row that (contrary to every current writer) claims
  // "resolved", with NO finding_resolved event anywhere in the log:
  const bogusSidecar: SidecarFinding[] = [
    {
      finding_id: "FND-W-002",
      source: "watchdog",
      sentence: "should not count as resolved",
      status: "resolved",
    },
  ];
  // THEN at EVERY cursor position the row is open — the fold refuses to
  // obey the sidecar's status field, because a static "resolved" would
  // show the finding resolved at t=0, before any log fact exists (the
  // time-gate bypass REVIEW.md flagged):
  for (const t of [T_START, T_SHIFT_END, T_END]) {
    const rows = findingsAt([], bogusSidecar, t);
    assert.equal(rows.length, 1);
    assert.equal(rows[0].status, "open", `t=${t}: static resolved leaked through`);
  }
  // AND once the log carries the resolution, the row flips — the log
  // still outranks the sidecar, just not by accident:
  const resolved = findingsAt(
    [ev("finding_resolved", "2026-12-25T07:00:00", { finding_id: "FND-W-002", resolution: "ok" })],
    bogusSidecar,
    T_END,
  );
  assert.equal(resolved[0].status, "resolved");
});

// --- purity / scrub determinism -----------------------------------------------------------

test("panels are pure: same (events, t) twice, and scrubbing back and forth, agree exactly", () => {
  const ts = [T_START, T_SHIFT_END, T_END];
  for (const t of ts) {
    assert.deepEqual(throughputAt(cleanEvents, t), throughputAt(cleanEvents, t));
    assert.deepEqual(ordersAt(cleanEvents, t), ordersAt(cleanEvents, t));
    assert.deepEqual(gatesAt(cleanEvents, t), gatesAt(cleanEvents, t));
    assert.deepEqual(
      findingsAt(findingsEvents, findingsSidecar, t),
      findingsAt(findingsEvents, findingsSidecar, t),
    );
  }
  // Scrub forward -> back -> forward: the findings panel must land on the
  // same rows every time (no accumulated state).
  const a = findingsAt(findingsEvents, findingsSidecar, T_END);
  findingsAt(findingsEvents, findingsSidecar, T_SHIFT_END);
  const b = findingsAt(findingsEvents, findingsSidecar, T_END);
  assert.deepEqual(a, b);
});