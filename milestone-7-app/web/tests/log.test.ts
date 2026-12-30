// The history-seed merge primitive (fresh-boot fix, MISSION.md finding
// 2026-12-30). The store unions seed rows + window rows by evidence
// ``line``; these pin the merge semantics the poll loop's reference-
// equality change check rides on. Pure functions only — no fetches.

import { test } from "node:test";
import assert from "node:assert/strict";

import {
  HISTORY_SEED_TYPES,
  mergeEventRows,
  type EventRecord,
} from "../src/packages/floor/log.ts";

function row(line: number, at: string, type = "entity_created"): EventRecord {
  return { line, at, event_id: `EV-${line}`, type, payload: {} };
}

test("mergeEventRows dedupes rows that appear in both seed and window", () => {
  // GIVEN a seed carrying the log's head and a window whose first rows
  // OVERLAP the seed (the boundary rows both lanes deliver):
  const seed = [row(1, "2026-12-25T06:00:00"), row(2, "2026-12-25T06:01:00")];
  const windowed = [row(2, "2026-12-25T06:01:00"), row(3, "2026-12-25T06:02:00")];

  // WHEN merged:
  const merged = mergeEventRows(seed, windowed);

  // THEN each line appears exactly once, in line order:
  assert.deepEqual(
    merged.map((r) => r.line),
    [1, 2, 3],
  );
});

test("mergeEventRows keeps line order across seed and window", () => {
  // GIVEN rows delivered out of order (window first, seed second):
  const windowed = [row(50, "2026-12-25T13:00:00"), row(52, "2026-12-25T13:01:00")];
  const seed = [row(3, "2026-12-25T07:00:00"), row(51, "2026-12-25T07:01:00")];

  // WHEN merged in either direction:
  const a = mergeEventRows(seed, windowed);
  const b = mergeEventRows(windowed, seed);

  // THEN both orderings come out sorted by line:
  assert.deepEqual(a.map((r) => r.line), [3, 50, 51, 52]);
  assert.deepEqual(b.map((r) => r.line), [3, 50, 51, 52]);
});

test("mergeEventRows returns the same array when nothing is new", () => {
  // GIVEN a store state and a window fully contained in it:
  const existing = [row(1, "2026-12-25T06:00:00"), row(2, "2026-12-25T06:01:00")];

  // WHEN the poll brings no new lines:
  const merged = mergeEventRows(existing, [row(1, "2026-12-25T06:00:00"), row(2, "2026-12-25T06:01:00")]);

  // THEN the SAME reference comes back — the poll's eventsChanged check
  // is reference equality, so no phantom rebuild fires in steady state:
  assert.equal(merged, existing);

  // AND an empty incoming window is the same deal:
  assert.equal(mergeEventRows(existing, []), existing);
});

test("mergeEventRows falls back to content identity without line numbers", () => {
  // GIVEN parseLog fixtures (no ``line`` field — only the server stamps
  // it) that overlap by content:
  const a: EventRecord[] = [
    { at: "2026-12-25T06:00:00", event_id: "EV-1", type: "entity_created", payload: {} },
    { at: "2026-12-25T06:01:00", event_id: "EV-2", type: "entity_created", payload: {} },
  ];
  const b: EventRecord[] = [
    { at: "2026-12-25T06:01:00", event_id: "EV-2", type: "entity_created", payload: {} },
    { at: "2026-12-25T06:02:00", event_id: "EV-3", type: "entity_created", payload: {} },
  ];

  // WHEN merged:
  const merged = mergeEventRows(a, b);

  // THEN content-identical rows dedupe, the new row lands:
  assert.deepEqual(
    merged.map((r) => r.event_id),
    ["EV-1", "EV-2", "EV-3"],
  );
});

test("HISTORY_SEED_TYPES excludes telemetry_read and covers the fold types", () => {
  // telemetry_read IS the flood (2360 of the live log's 3761 rows) —
  // seeding it would truncate forever. Every other fold-consumed type
  // must ride the seed, or a cumulative row goes headless again.
  assert.ok(!HISTORY_SEED_TYPES.includes("telemetry_read" as (typeof HISTORY_SEED_TYPES)[number]));
  for (const type of [
    "entity_created",
    "entity_step_passed",
    "entity_packed",
    "entity_rejected",
    "entity_disposed",
    "entity_reinstated",
    "inspection_recorded",
    "order_placed",
    "order_shipped",
    "cycle_closed",
    "emergency_stock_set",
  ]) {
    assert.ok(
      (HISTORY_SEED_TYPES as readonly string[]).includes(type),
      `seed set is missing fold-consumed type: ${type}`,
    );
  }
});
