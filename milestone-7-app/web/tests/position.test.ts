// N3 headless position tests: the browser's pure positionAt()/zoneAt()/
// wipAt() must agree with Python's motion.py — the reference
// implementation — at every oracle sample, and must obey the motion
// rules on synthetic stops. No Babylon, no DOM: Node 26 strips the
// types natively (`npm test`).
//
// The oracle (tests/position_oracle.json) is committed so this suite
// needs no Python and no run dir; regenerate after schedule/layout/
// motion changes with:
//   uv run python web/test/gen_position_oracle.py

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import {
  buildPaths,
  computeJitter,
  parseAtMs,
  positionAt,
  scrubGridMax,
  wipAt,
  zoneAt,
  TRAVEL_MIN,
  type Sim,
} from "../src/packages/floor/position.ts";
import { parseLog, type EventRecord } from "../src/packages/floor/log.ts";
import type { Layout } from "../src/packages/floor/layout.ts";

const here = dirname(fileURLToPath(import.meta.url));
const oracle = JSON.parse(
  readFileSync(join(here, "position_oracle.json"), "utf8"),
) as {
  layout: Layout;
  events: EventRecord[];
  samples: {
    t: string;
    positions: Record<string, [number, number] | null>;
    wip: Record<string, number>;
  }[];
};

// One build for the whole suite (jitter hashing is async; everything
// downstream is pure and sync).
const sim: Sim = await buildPaths(oracle.events, oracle.layout);

// --- the oracle: TS must equal Python, everywhere ----------------------------

test("positionAt matches the Python oracle at every sample", () => {
  assert.ok(oracle.samples.length > 100, "oracle too small — regenerate it");
  assert.equal(sim.paths.size, 54, "committed log has 54 entities");

  for (const sample of oracle.samples) {
    const tMs = parseAtMs(sample.t);
    for (const [entityId, expected] of Object.entries(sample.positions)) {
      const path = sim.paths.get(entityId);
      assert.ok(path, `oracle references unknown entity ${entityId}`);
      const actual = positionAt(path, tMs, sim.ctx);
      if (expected === null) {
        assert.equal(actual, null, `${entityId} @ ${sample.t}: expected off-floor`);
      } else {
        assert.notEqual(actual, null, `${entityId} @ ${sample.t}: expected on-floor`);
        assert.ok(
          Math.abs(actual!.x - expected[0]) < 1e-9 &&
            Math.abs(actual!.y - expected[1]) < 1e-9,
          `${entityId} @ ${sample.t}: TS (${actual!.x}, ${actual!.y}) != oracle (${expected[0]}, ${expected[1]})`,
        );
      }
    }
    assert.deepEqual(wipAt(sim.paths, tMs, sim.ctx), sample.wip, `wip @ ${sample.t}`);
  }
});

test("positionAt is pure: same inputs, same numbers, every call", () => {
  const path = sim.paths.get("PIN-001")!;
  for (const tMin of [0, 13.5, 97.25, 180, 246]) {
    const tMs = sim.t0Ms + tMin * 60_000;
    assert.deepEqual(positionAt(path, tMs, sim.ctx), positionAt(path, tMs, sim.ctx));
  }
});

test("jitter is deterministic, bounded, and id-keyed", async () => {
  // GIVEN the extent the layout contract serves:
  const extent = oracle.layout.jitterExtent;

  // WHEN the same ids are hashed twice:
  const a = await computeJitter(["PIN-001", "CAN-013", "BOXOUT-1"], extent);
  const b = await computeJitter(["PIN-001", "CAN-013", "BOXOUT-1"], extent);

  // THEN every offset is within the extent, and replay is deterministic
  // (same id -> same spot, every run — zones._jitter parity):
  assert.deepEqual(a, b);
  for (const { dx, dy } of a.values()) {
    assert.ok(Math.abs(dx) <= extent + 1e-12);
    assert.ok(Math.abs(dy) <= extent + 1e-12);
  }
  assert.notDeepEqual(a.get("PIN-001"), a.get("CAN-013"));
});

// --- parseAtMs / parseLog -----------------------------------------------------

test("parseAtMs treats naive timestamps as UTC, keeps explicit offsets", () => {
  assert.equal(parseAtMs("2026-12-25T06:00:00"), Date.parse("2026-12-25T06:00:00Z"));
  assert.equal(parseAtMs("2026-12-25 06:00:00"), Date.parse("2026-12-25T06:00:00Z"));
  assert.equal(parseAtMs("2026-12-25T06:00:00+00:00"), Date.parse("2026-12-25T06:00:00Z"));
  assert.throws(() => parseAtMs("not a timestamp"), /bad timestamp/);
});

test("parseLog skips a truncated last line but rejects mid-file corruption", () => {
  const good = '{"at":"2026-12-25T06:00:00","event_id":"e1","type":"tick","payload":{}}';
  assert.equal(parseLog(`${good}\n${good}\n`).length, 2);
  assert.equal(parseLog(`${good}\n{"at": "trunc`).length, 1); // mid-write flush: retry next poll
  assert.throws(() => parseLog(`${good}\n{oops}\n${good}`), /log line 2/); // real corruption: loud
});

// --- synthetic fixtures: the motion rules, one at a time ----------------------

function miniLayout(): Layout {
  const zones = [
    { id: "cut", x: -9, y: 0, color: "#aaa" },
    { id: "canning", x: -3, y: 0, color: "#aaa" },
    { id: "pack", x: 3, y: 0, color: "#aaa" },
    { id: "ship", x: 9, y: 0, color: "#aaa" },
  ];
  return {
    zones,
    kindColors: { can: "#c8a000", pineapple: "#3f7d20", box_in: "#8b5a2b", box_out: "#a0522d" },
    stepZone: { cut: "cut", canning: "canning", packing: "pack", loading: "ship" },
    jitterExtent: 0.3,
    floor: { rooms: [], doors: [], doorWidth: 1, conveyor: [{ x: 0, y: 0 }] },
  };
}

function ev(type: string, at: string, payload: Record<string, unknown>): EventRecord {
  return { at, event_id: `${type}@${at}#${payload.entity_id ?? ""}`, type, payload };
}

const T = (min: number) => `2026-12-25T${String(6 + Math.floor(min / 60)).padStart(2, "0")}:${String(min % 60).padStart(2, "0")}:00`;

// Entities:
//   STD-A   cut @0 -> pack @60            (long gap: full TRAVEL_MIN window)
//   STD-B   cut @0 -> canning @2          (short gap: compressed window)
//   STD-C   cut @0, rejected @30          (off-floor for good)
//   STD-F   cut @0, rejected @30, reinstated @40 (exit erased: back on floor)
//   STD-D   canning @0, entity_packed @60 (the can -> pack move)
//   STD-E   cut @0 -> cut @30             (two stops, same zone: pure dwell)
//   BOX-X/Y cut @0, order_shipped @120    (every box parks at ship)
//   GHOST   step_passed only              (kind unknown, still moves)
//   LATE    events out of ts order        (backdated injection must not corrupt)
const SYNTH_EVENTS: EventRecord[] = [
  ev("entity_created", T(0), { entity_id: "STD-A", kind: "can", step: "cut" }),
  ev("entity_step_passed", T(60), { entity_id: "STD-A", step: "packing" }),
  ev("entity_created", T(0), { entity_id: "STD-B", kind: "can", step: "cut" }),
  ev("entity_step_passed", T(2), { entity_id: "STD-B", step: "canning" }),
  ev("entity_created", T(0), { entity_id: "STD-C", kind: "pineapple", step: "cut" }),
  ev("entity_rejected", T(30), { entity_id: "STD-C" }),
  ev("entity_created", T(0), { entity_id: "STD-F", kind: "pineapple", step: "cut" }),
  ev("entity_rejected", T(30), { entity_id: "STD-F" }),
  ev("entity_reinstated", T(40), { entity_id: "STD-F" }),
  ev("entity_created", T(0), { entity_id: "STD-D", kind: "can", step: "canning" }),
  ev("entity_packed", T(60), { can_id: "STD-D" }),
  ev("entity_created", T(0), { entity_id: "STD-E", kind: "pineapple", step: "cut" }),
  ev("entity_step_passed", T(30), { entity_id: "STD-E", step: "cut" }),
  ev("entity_created", T(0), { entity_id: "BOX-X", kind: "box_out", step: "cut" }),
  ev("entity_created", T(0), { entity_id: "BOX-Y", kind: "box_out", step: "cut" }),
  ev("order_shipped", T(120), { box_out_ids: ["BOX-X", "BOX-Y"] }),
  ev("entity_step_passed", T(0), { entity_id: "GHOST", step: "cut" }),
  ev("entity_step_passed", T(60), { entity_id: "LATE", step: "packing" }), // backdated: listed first...
  ev("entity_created", T(0), { entity_id: "LATE", kind: "can", step: "cut" }), // ...created later in the log
];

const synth = await buildPaths(SYNTH_EVENTS, miniLayout());

function at(min: number): number {
  return synth.t0Ms + min * 60_000;
}

// Anchor for (zone, entity) recomputed from the ctx — the same numbers
// positionAt must produce while dwelling.
function anchorOf(zoneId: string, entityId: string): { x: number; y: number } {
  const z = synth.ctx.zones.get(zoneId)!;
  const j = synth.ctx.jitter.get(entityId)!;
  return { x: z.x + j.dx, y: z.y + j.dy };
}

function pos(id: string, min: number) {
  return positionAt(synth.paths.get(id)!, at(min), synth.ctx);
}

function assertNear(actual: { x: number; y: number } | null, expected: { x: number; y: number }, what: string): void {
  assert.notEqual(actual, null, `${what}: expected on-floor`);
  assert.ok(
    Math.abs(actual!.x - expected.x) < 1e-9 && Math.abs(actual!.y - expected.y) < 1e-9,
    `${what}: (${actual!.x}, ${actual!.y}) != (${expected.x}, ${expected.y})`,
  );
}

test("off-floor before the first stop, parked after the last", () => {
  // GIVEN STD-A's first stop is minute 0:
  // THEN anything earlier is off the floor:
  assert.equal(pos("STD-A", -1), null);
  assert.equal(zoneAt(synth.paths.get("STD-A")!, at(-1), synth.ctx), null);

  // AND after its last stop (minute 60) it parks at the last anchor:
  assertNear(pos("STD-A", 60), anchorOf("pack", "STD-A"), "STD-A at arrival");
  assertNear(pos("STD-A", 200), anchorOf("pack", "STD-A"), "STD-A long after");
});

test("dwelling: consecutive stops in the same zone mean no motion at all", () => {
  // GIVEN STD-E's stops are cut @0 and cut @30 (same zone twice):
  // THEN it never moves — the dwell branch holds it at the anchor:
  assertNear(pos("STD-E", 5), anchorOf("cut", "STD-E"), "STD-E dwelling");
  assertNear(pos("STD-E", 15), anchorOf("cut", "STD-E"), "STD-E mid-dwell");
  assertNear(pos("STD-E", 30), anchorOf("cut", "STD-E"), "STD-E at the second stop");
  assert.equal(zoneAt(synth.paths.get("STD-E")!, at(15), synth.ctx), "cut");
});

test("transit occupies the last TRAVEL_MIN and arrives exactly at the stop ts", () => {
  // GIVEN STD-A: cut @0 -> pack @60 (gap 60 min >> TRAVEL_MIN):
  const travelMs = TRAVEL_MIN * 60_000;
  const moveStart = at(60) - travelMs; // minute 55

  // THEN it waits at cut until minute 55:
  assertNear(pos("STD-A", 54), anchorOf("cut", "STD-A"), "STD-A before window");
  assertNear(pos("STD-A", 55), anchorOf("cut", "STD-A"), "STD-A at window start");

  // AND crosses in a straight line, midpoint at the window middle:
  const a = anchorOf("cut", "STD-A");
  const b = anchorOf("pack", "STD-A");
  const mid = pos("STD-A", 57.5)!;
  assertNear(mid, { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }, "STD-A mid-transit");

  // AND arrives exactly at minute 60 — the arrival ts is ground truth:
  assertNear(pos("STD-A", 60), b, "STD-A arrival");
});

test("travel compresses when the gap is shorter than TRAVEL_MIN", () => {
  // GIVEN STD-B: cut @0 -> canning @2 (gap 2 min < TRAVEL_MIN = 5):
  // THEN the whole gap is the transit window:
  const a = anchorOf("cut", "STD-B");
  const b = anchorOf("canning", "STD-B");
  assertNear(pos("STD-B", 0), a, "STD-B at window start");
  assertNear(pos("STD-B", 1), { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }, "STD-B mid-transit");
  assertNear(pos("STD-B", 2), b, "STD-B arrives at 2, not 5");
});

test("zoneAt is the target zone once moving, the origin zone while waiting", () => {
  const pathA = synth.paths.get("STD-A")!;
  // GIVEN the window is minutes 55..60 (cut -> pack):
  // THEN before it: cut. Once moving: pack (the erp "heading to" rule):
  assert.equal(zoneAt(pathA, at(50), synth.ctx), "cut");
  assert.equal(zoneAt(pathA, at(57.5), synth.ctx), "pack");
  assert.equal(zoneAt(pathA, at(61), synth.ctx), "pack");
});

test("rejected/disposed take an entity off the floor for good", () => {
  const pathC = synth.paths.get("STD-C")!;
  // GIVEN STD-C is rejected at minute 30:
  assertNear(pos("STD-C", 29), anchorOf("cut", "STD-C"), "STD-C before rejection");
  // THEN it vanishes at the exit ts and stays gone (the exit is final state):
  assert.equal(pos("STD-C", 30), null);
  assert.equal(pos("STD-C", 200), null);
  assert.equal(zoneAt(pathC, at(35), synth.ctx), null);
});

test("reinstated erases the exit: the entity is back, parked at its last stop", () => {
  const pathF = synth.paths.get("STD-F")!;
  // GIVEN STD-F was rejected at 30 but reinstated at 40 — motion.py pops
  // the exit, so the rejection leaves no trace in the derived path:
  assert.equal(pathF.floorExitMs, null);
  // THEN it is on-floor throughout, parked at its last stop (cut):
  assertNear(pos("STD-F", 29), anchorOf("cut", "STD-F"), "STD-F before the episode");
  assertNear(pos("STD-F", 35), anchorOf("cut", "STD-F"), "STD-F during the episode");
  assertNear(pos("STD-F", 45), anchorOf("cut", "STD-F"), "STD-F after reinstating");
  assert.equal(zoneAt(pathF, at(45), synth.ctx), "cut");
});

test("entity_packed boxes the can (off-floor at pack); order_shipped parks every box at ship", () => {
  // GIVEN STD-D is created at canning and packed at minute 60:
  assertNear(pos("STD-D", 30), anchorOf("canning", "STD-D"), "STD-D dwelling at canning");
  // WHEN it is packed at minute 60 it is boxed — off the floor from then on
  // (a boxed can is no longer an independent unit):
  assert.notEqual(pos("STD-D", 59), null, "STD-D still on the floor while being boxed");
  assert.equal(pos("STD-D", 60), null);
  assert.equal(pos("STD-D", 200), null);

  // AND BOX-X/BOX-Y sit at cut until order_shipped parks both at ship
  // (finished good is never consumed):
  assertNear(pos("BOX-X", 60), anchorOf("cut", "BOX-X"), "BOX-X before shipping");
  assertNear(pos("BOX-X", 120), anchorOf("ship", "BOX-X"), "BOX-X at ship");
  assertNear(pos("BOX-Y", 120), anchorOf("ship", "BOX-Y"), "BOX-Y at ship");
});

test("consumed entities leave the floor: a crate exits when its last fruit is created, a can when it is packed", async () => {
  // GIVEN a crate, two fruits cut from it, and a can packed from one fruit —
  // the consumption the log never records, derived from parent lineage and
  // the packed marker (the ghost-entity fix):
  const evs: EventRecord[] = [
    ev("entity_created", T(0), { entity_id: "CRATE", kind: "box_in", step: "cut" }),
    ev("entity_created", T(10), { entity_id: "FRUIT-A", kind: "pineapple", step: "cut", parent_id: "CRATE" }),
    ev("entity_created", T(25), { entity_id: "FRUIT-B", kind: "pineapple", step: "cut", parent_id: "CRATE" }),
    ev("entity_created", T(0), { entity_id: "CAN", kind: "can", step: "canning" }),
    ev("entity_packed", T(40), { can_id: "CAN" }),
  ];
  const line = await buildPaths(evs, miniLayout());
  const atMin = (m: number) => line.t0Ms + m * 60_000;
  const anchor = (zoneId: string, id: string) => {
    const z = line.ctx.zones.get(zoneId)!;
    const j = line.ctx.jitter.get(id)!;
    return { x: z.x + j.dx, y: z.y + j.dy };
  };
  const p = (id: string, m: number) => positionAt(line.paths.get(id)!, atMin(m), line.ctx);

  // THEN the crate is on the floor while its fruit is being cut, and gone the
  // moment its LAST fruit (FRUIT-B, minute 25) is created:
  assertNear(p("CRATE", 10), anchor("cut", "CRATE"), "crate on floor with first fruit");
  assertNear(p("CRATE", 24), anchor("cut", "CRATE"), "crate on floor before last fruit");
  assert.equal(p("CRATE", 25), null, "crate gone when last fruit created");

  // AND the can is boxed — off the floor — at its entity_packed instant:
  assertNear(p("CAN", 20), anchor("canning", "CAN"), "can dwelling at canning");
  assert.equal(p("CAN", 40), null, "can boxed at entity_packed");

  // AND the fruits are not consumed by this fixture, so they remain:
  assert.deepEqual(wipAt(line.paths, atMin(50), line.ctx), { cut: 2 });
});

test("kind comes from entity_created; an entity without one is 'unknown'", () => {
  assert.equal(synth.paths.get("STD-A")!.kind, "can");
  assert.equal(synth.paths.get("BOX-X")!.kind, "box_out");
  assert.equal(synth.paths.get("GHOST")!.kind, "unknown");
  // GHOST still moves (its stop came from a step_passed event):
  assertNear(pos("GHOST", 10), anchorOf("cut", "GHOST"), "GHOST on the floor");
});

test("stops are sorted by ts: backdated events must not corrupt the timeline", () => {
  // GIVEN LATE's step_passed (minute 60) is logged before its created (minute 0):
  const path = synth.paths.get("LATE")!;
  assert.deepEqual(
    path.stops.map((s) => s.atMs),
    [...path.stops.map((s) => s.atMs)].sort((a, b) => a - b),
    "stops out of order",
  );
  // THEN minute 30 is still the cut stretch, minute 90 the pack anchor:
  assertNear(pos("LATE", 30), anchorOf("cut", "LATE"), "LATE before its later stop");
  assertNear(pos("LATE", 90), anchorOf("pack", "LATE"), "LATE after packing");
});

test("wipAt counts only on-floor entities, target-zone convention", () => {
  // GIVEN the synthetic floor at minute 29 (STD-C and STD-F still on,
  // STD-B parked at canning, STD-E dwelling at cut):
  assert.deepEqual(wipAt(synth.paths, at(29), synth.ctx), { cut: 8, canning: 2 });
  // WHEN STD-C's rejection takes effect at 30 (STD-F is reinstated, stays):
  assert.deepEqual(wipAt(synth.paths, at(35), synth.ctx), { cut: 7, canning: 2 });
  // AND at minute 45 the counts are unchanged — reinstating erased the exit:
  assert.deepEqual(wipAt(synth.paths, at(45), synth.ctx), { cut: 7, canning: 2 });
  // AND after the shift's last facts everything has settled — STD-D is
  // boxed (packed) so it left the floor, dropping pack to 2:
  assert.deepEqual(wipAt(synth.paths, at(200), synth.ctx), {
    cut: 3,
    canning: 1,
    pack: 2,
    ship: 2,
  });
});

test("buildPaths over an empty log is empty, not a crash", async () => {
  const empty = await buildPaths([], miniLayout());
  assert.equal(empty.paths.size, 0);
  assert.equal(empty.tailMin, 0);
});

test("scrubGridMax rounds the log tail UP to the slider's step grid", () => {
  // GIVEN the committed evidence's tail: 494.2333 min on a 0.5-min grid.
  // WHEN computing the scrub max:
  const max = scrubGridMax(494.2333, 0.5);
  // THEN the tail is reachable: the old floor behaviour (494.0) stranded
  // the last 0.2333 min — where the demo's resolutions land — out of
  // scrubbing reach entirely (REVIEW.md).
  assert.equal(max, 494.5);
  assert.ok(max >= 494.2333);
  // Exact grid points are preserved (no drift): 494.0 stays 494.0.
  assert.equal(scrubGridMax(494.0, 0.5), 494.0);
  // Edge shapes: empty tail, and a degenerate step falls back to the raw
  // tail rather than NaN or an infinite loop.
  assert.equal(scrubGridMax(0, 0.5), 0);
  assert.equal(scrubGridMax(-3, 0.5), 0);
  assert.equal(scrubGridMax(494.2333, 0), 494.2333);
});