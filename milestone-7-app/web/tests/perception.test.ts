// Perception panel readers pick fields off the /v1/perception-health doc.
// These tests pin the reading contract: states render VERBATIM (no
// client-side re-bucketing), the summary and schema stamp line up, and
// empty docs say so instead of inventing content.

import { test } from "node:test";
import assert from "node:assert/strict";

import { perceptionRows, summaryLine, schemaLine } from "../src/perception.ts";
import type {
  PerceptionHealthResponse,
  PerceptionSource,
} from "../src/api/client.ts";

function source(overrides: Partial<PerceptionSource> = {}): PerceptionSource {
  return {
    state: "online",
    reason: null,
    last_seen_at: "2026-12-25T10:04:00",
    silent_for_s: 12.5,
    last_seq: 87,
    wire_events: 80,
    lifecycle_events: 3,
    births: 1,
    gaps: [],
    open_gaps: 0,
    log_torn: false,
    ...overrides,
  };
}

function doc(overrides: Partial<PerceptionHealthResponse> = {}): PerceptionHealthResponse {
  return {
    t: 1798000000.0,
    silence_threshold_s: 60,
    torn_tail: false,
    sources: {},
    summary: {},
    log: "/run/ingest.jsonl",
    corrupt_lines: [],
    schema: { tag_field: "schema", tags: { "ingest/1": 263 }, untagged: 263, stale: true },
    ...overrides,
  };
}

test("rows carry the doc's states verbatim, in the doc's order", () => {
  const d = doc({
    sources: {
      "CAM-224": source(),
      "CAM-101": source({ state: "unknown", last_seen_at: null, silent_for_s: null, last_seq: null }),
    },
    summary: { online: 1, unknown: 1 },
  });
  const rows = perceptionRows(d);
  assert.equal(rows.length, 2);
  assert.equal(rows[0].id, "CAM-224");
  assert.equal(rows[0].state, "online");
  // Unknown stays unknown — the panel never folds it into "fine":
  assert.equal(rows[1].state, "unknown");
  assert.equal(rows[1].lastSeenAt, null);
  assert.equal(rows[1].silentForS, null);
});

test("rows keep the reason and the open-gap count as evidence", () => {
  const d = doc({
    sources: {
      "CAM-101": source({
        state: "camera_offline",
        reason: "silence_threshold",
        open_gaps: 2,
      }),
    },
  });
  const [row] = perceptionRows(d);
  assert.equal(row.reason, "silence_threshold");
  assert.equal(row.openGaps, 2);
});

test("summary line joins the doc's own counts", () => {
  const d = doc({
    sources: { A: source(), B: source({ state: "broker_down" }) },
    summary: { broker_down: 1, online: 1 },
  });
  assert.equal(summaryLine(d), "1 broker_down · 1 online");
});

test("an empty doc summarizes to null, never to a fake zero", () => {
  assert.equal(summaryLine(doc()), null);
  assert.deepEqual(perceptionRows(doc()), []);
});

test("schema line names every tag verbatim, counts included", () => {
  const line = schemaLine({
    tag_field: "schema",
    tags: { "ingest/1": 263, "ingest/2": 17 },
    untagged: 263,
    stale: true,
  });
  assert.equal(line, "schema: ingest/1 ×263 · ingest/2 ×17");
});