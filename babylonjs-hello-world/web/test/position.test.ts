// Headless position tests (B2): the browser's pure positionAt() must
// agree with Python's hello.positions_at() — the reference implementation
// of the motion.py semantics — at every oracle sample, and must obey the
// motion rules on synthetic stops. No Babylon, no DOM: Node 26 strips the
// types natively (`npm test`).
//
// The oracle (test/oracle.json) is committed so this suite needs no
// Python; regenerate it after schedule/layout changes with:
//   uv run python web/test/gen_oracle.py

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { positionAt, parseAtMs, buildTimeline, type Stop } from "../src/position.ts";
import { parseLog, type EventRecord } from "../src/log.ts";
import type { Layout } from "../src/layout.ts";

const here = dirname(fileURLToPath(import.meta.url));
const oracle = JSON.parse(
  readFileSync(join(here, "oracle.json"), "utf8"),
) as {
  layout: Layout;
  samples: { t: number; positions: Record<string, [number, number] | null> }[];
};

const { layout } = oracle;
const zonePos = new Map(layout.zones.map((z) => [z.id, { x: z.x, z: z.z }]));

// Rebuild the toy schedule's stops the way the client will: start minute
// from the layout, then one stop per flow zone at dwell+travel intervals.
function syntheticStops(): Map<string, Stop[]> {
  const stops = new Map<string, Stop[]>();
  for (const tote of layout.totes) {
    const s: Stop[] = layout.flow.map((zone, i) => ({
      zone,
      atMin: tote.startMin + i * (layout.dwellMin + layout.travelMin),
    }));
    stops.set(tote.id, s);
  }
  return stops;
}

// --- the oracle: TS must equal Python, everywhere ----------------------------

test("positionAt matches the Python oracle at every sample", () => {
  const stopsByTote = syntheticStops();
  for (const sample of oracle.samples) {
    for (const tote of layout.totes) {
      const stops = stopsByTote.get(tote.id)!;
      const expected = sample.positions[tote.id];
      const actual = positionAt(
        stops,
        zonePos,
        sample.t,
        layout.dwellMin,
        layout.travelMin,
      );
      if (expected === null) {
        assert.equal(actual, null, `tote ${tote.id} @ ${sample.t}: expected off-floor`);
      } else {
        assert.notEqual(actual, null, `tote ${tote.id} @ ${sample.t}: expected on-floor`);
        assert.ok(
          Math.abs(actual!.x - expected[0]) < 1e-9 &&
            Math.abs(actual!.z - expected[1]) < 1e-9,
          `tote ${tote.id} @ ${sample.t}: TS (${actual!.x}, ${actual!.z}) != oracle (${expected[0]}, ${expected[1]})`,
        );
      }
    }
  }
});

test("positionAt is pure: same inputs, same numbers, every call", () => {
  const stops = syntheticStops().get("TOTE-01")!;
  for (const t of [0, 7.5, 20, 42.25, 108.5, 120]) {
    const a = positionAt(stops, zonePos, t, layout.dwellMin, layout.travelMin);
    const b = positionAt(stops, zonePos, t, layout.dwellMin, layout.travelMin);
    assert.deepEqual(a, b, `non-deterministic at t=${t}`);
  }
});

// --- the motion rules, on synthetic stops ------------------------------------

const A = { x: 0, z: 0 };
const B = { x: 10, z: 0 };
const SYNTH_ZONE: Map<string, { x: number; z: number }> = new Map([
  ["A", A],
  ["B", B],
]);
const DWELL = 15;
const TRAVEL = 5;

function stops(pairs: [string, number][]): Stop[] {
  return pairs.map(([zone, atMin]) => ({ zone, atMin }));
}

test("off-floor before the first arrival", () => {
  const s = stops([["A", 10], ["B", 30]]);
  assert.equal(positionAt(s, SYNTH_ZONE, 9.9, DWELL, TRAVEL), null);
});

test("dwells at the zone anchor through the dwell window", () => {
  const s = stops([["A", 10], ["B", 30]]);
  assert.deepEqual(
    positionAt(s, SYNTH_ZONE, 20, DWELL, TRAVEL), // arrival + 10 (dwell 15)
    A,
  );
});

test("travels in a straight line; midpoint of the window is the midpoint", () => {
  const s = stops([["A", 10], ["B", 30]]); // travel window [25, 30]
  const mid = positionAt(s, SYNTH_ZONE, 27.5, DWELL, TRAVEL);
  assert.deepEqual(mid, { x: 5, z: 0 });
});

test("travel window ends exactly at the next arrival", () => {
  const s = stops([["A", 10], ["B", 30]]);
  assert.deepEqual(positionAt(s, SYNTH_ZONE, 30, DWELL, TRAVEL), B);
});

test("parks at the final anchor after the last stop", () => {
  const s = stops([["A", 10], ["B", 30]]);
  assert.deepEqual(positionAt(s, SYNTH_ZONE, 500, DWELL, TRAVEL), B);
});

test("travel window compresses when the arrival gap is short", () => {
  // Gap 18 < dwell+travel (20): travelLen = min(5, 18-15) = 3, window [15, 18].
  const s = stops([["A", 0], ["B", 18]]);
  assert.deepEqual(positionAt(s, SYNTH_ZONE, 10, DWELL, TRAVEL), A); // still dwelling
  assert.deepEqual(positionAt(s, SYNTH_ZONE, 16.5, DWELL, TRAVEL), { x: 5, z: 0 }); // compressed midpoint
  assert.deepEqual(positionAt(s, SYNTH_ZONE, 18, DWELL, TRAVEL), B);
});

// --- log parsing --------------------------------------------------------------

test("parseAtMs treats naive timestamps as UTC (the parse_ts discipline)", () => {
  assert.equal(parseAtMs("2026-12-25T06:00:00"), Date.UTC(2026, 11, 25, 6, 0, 0));
  // tz-aware input is honored as written
  assert.equal(parseAtMs("2026-12-25T06:00:00Z"), Date.UTC(2026, 11, 25, 6, 0, 0));
  assert.equal(parseAtMs("2026-12-25T07:00:00+01:00"), Date.UTC(2026, 11, 25, 6, 0, 0));
});

test("parseAtMs rejects garbage loudly", () => {
  assert.throws(() => parseAtMs("not-a-date"), /bad timestamp/);
});

test("parseLog skips a truncated last line but rejects mid-file corruption", () => {
  const good = '{"at": "2026-12-25T06:00:00", "event_id": "EV-000001", "type": "shift_tick", "payload": {"minute": 0}}';
  const parsed = parseLog(`${good}\n{"at": "trunc`);
  assert.equal(parsed.length, 1);

  assert.throws(
    () => parseLog(`${good}\n{oops}\n${good}`),
    /log line 2/,
  );
});

// --- timeline derivation -------------------------------------------------------

function ev(minute: number, type: string, payload: Record<string, unknown> = {}): EventRecord {
  return {
    at: new Date(Date.UTC(2026, 11, 25, 6, minute)).toISOString().replace("Z", ""),
    event_id: `EV-${minute}`,
    type,
    payload,
  };
}

test("buildTimeline extracts stops, tail, and the done flag", () => {
  const events = [
    ev(0, "tote_arrived", { tote_id: "T1", zone: "receiving" }),
    ev(20, "tote_arrived", { tote_id: "T1", zone: "pack" }),
    ev(25, "shift_tick", { minute: 25 }),
    ev(30, "cycle_closed", {}),
  ];
  const timeline = buildTimeline(events, layout);
  assert.equal(timeline.stopsByTote.get("T1")!.length, 2);
  assert.equal(timeline.tailMin, 30);
  assert.equal(timeline.done, true);
  // minute 0 is the first logged fact -> t0
  assert.equal(timeline.t0Ms, Date.UTC(2026, 11, 25, 6, 0, 0));
});

test("buildTimeline on an empty log stays inert", () => {
  const timeline = buildTimeline([], layout);
  assert.equal(timeline.tailMin, 0);
  assert.equal(timeline.done, false);
  assert.equal(timeline.stopsByTote.size, 0);
});