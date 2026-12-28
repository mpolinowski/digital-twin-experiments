// N2 wall-derivation tests — pure logic, no Babylon, no DOM.
//
// Two kinds of coverage:
//   1. Hand-built fixtures: exact wall sets for small, countable plans.
//   2. The committed layout oracle (Python's zones.py floor contract):
//      invariants that must hold for the real floor — every room edge is
//      either wall or doorway, door gaps are clear, walls axis-aligned.
// Same oracle pattern as position.test.ts: Python owns the data, TS
// proves it derives correctly.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

import { wallsFromRooms, type Door, type Room, type WallSeg } from "../src/packages/floor/floorplan.ts";

const here = dirname(fileURLToPath(import.meta.url));
const oracle = JSON.parse(readFileSync(join(here, "layout_oracle.json"), "utf8"));

// Normalise a wall list for exact comparison: axis-aligned, endpoints
// ordered (lo before hi), sorted.
function norm(segs: WallSeg[]): string {
  return segs
    .map((s) => {
      const horiz = s.y0 === s.y1;
      const lo = horiz ? s.x0 : s.y0;
      const hi = horiz ? s.x1 : s.y1;
      const line = horiz ? s.y0 : s.x0;
      return `${horiz ? "h" : "v"}@${line}:${lo}..${hi}`;
    })
    .sort()
    .join(" ");
}

function room(id: string, x0: number, y0: number, x1: number, y1: number): Room {
  return { id, x0, y0, x1, y1 };
}

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

test("two rooms side by side with a door: partition keeps wall on both sides of the gap", () => {
  // GIVEN two rooms sharing the vertical edge x=2, door at y=0.5, width 0.4:
  const rooms = [room("a", 0, 0, 2, 1), room("b", 2, 0, 4, 1)];
  const doors: Door[] = [{ a: "a", b: "b", x: 2, y: 0.5 }];

  // WHEN the walls are derived:
  const walls = wallsFromRooms(rooms, doors, 0.4);

  // THEN the plan is: bottom, top (merged across the join), left, right,
  // and the partition in two pieces around the door gap:
  assert.equal(
    norm(walls),
    [
      "h@0:0..4",   // bottom
      "h@1:0..4",   // top
      "v@0:0..1",   // left
      "v@4:0..1",   // right
      "v@2:0..0.3", // partition below the door
      "v@2:0.7..1", // partition above the door
    ].sort().join(" "),
  );
});

test("two rooms side by side without a door: full partition, no gap", () => {
  const rooms = [room("a", 0, 0, 2, 1), room("b", 2, 0, 4, 1)];

  const walls = wallsFromRooms(rooms, [], 1.0);

  assert.equal(
    norm(walls),
    ["h@0:0..4", "h@1:0..4", "v@0:0..1", "v@2:0..1", "v@4:0..1"].sort().join(" "),
  );
});

test("annex on top merges with the main room's perimeter; door gap stays clear", () => {
  // GIVEN a main room and an annex sitting exactly on its top edge:
  const rooms = [room("main", 0, 0, 4, 2), room("annex", 1, 2, 3, 4)];
  const doors: Door[] = [{ a: "main", b: "annex", x: 2, y: 2 }]; // width 1 -> gap [1.5, 2.5]

  const walls = wallsFromRooms(rooms, doors, 1.0);

  // THEN the shared edge is NOT a wall except the two door-flank pieces,
  // which merge with the main room's free top-edge fragments (collinear):
  //   y=2: [0..1.5] and [2.5..4], gap [1.5..2.5] clear
  //   annex sides + top close the rest; the main room keeps bottom + sides.
  assert.equal(
    norm(walls),
    [
      "h@0:0..4",   // main bottom
      "v@0:0..2",   // main left
      "v@4:0..2",   // main right
      "h@2:0..1.5", // main top free + door-flank partition, merged
      "h@2:2.5..4", // ditto, other side of the gap
      "v@1:2..4",   // annex left
      "v@3:2..4",   // annex right
      "h@4:1..3",   // annex top
    ].sort().join(" "),
  );
});

test("corner-only touch is not a shared edge", () => {
  // GIVEN two rooms meeting at exactly one corner:
  const rooms = [room("a", 0, 0, 1, 1), room("b", 1, 1, 2, 2)];

  const walls = wallsFromRooms(rooms, [], 0.5);

  // THEN both keep all four sides (L-shape outline, 8 segments after
  // merge — the touching corner points produce no partition):
  const segs = wallsFromRooms(rooms, [], 0.5);
  assert.ok(segs.length >= 6);
  // No wall may run through the interior of either room:
  for (const s of segs) {
    const horiz = s.y0 === s.y1;
    if (horiz) {
      assert.ok(s.y0 === 0 || s.y0 === 1 || s.y0 === 2, `wall at y=${s.y0} inside a room`);
    } else {
      assert.ok(s.x0 === 0 || s.x0 === 1 || s.x0 === 2, `wall at x=${s.x0} inside a room`);
    }
  }
});

test("door wider than the shared edge removes the partition entirely", () => {
  const rooms = [room("a", 0, 0, 2, 1), room("b", 2, 0, 4, 1)];
  const doors: Door[] = [{ a: "a", b: "b", x: 2, y: 0.5 }];

  // doorWidth 2.0 on a shared edge of length 1: the whole edge is doorway.
  const walls = wallsFromRooms(rooms, doors, 2.0);

  const partition = walls.filter((s) => s.x0 === 2 && s.x1 === 2);
  assert.equal(partition.length, 0);
});

// ---------------------------------------------------------------------------
// Oracle — the real floor from zones.py
// ---------------------------------------------------------------------------

test("oracle: walls are axis-aligned and lie on room edge lines", () => {
  const rooms: Room[] = oracle.rooms;
  const linesH = new Set<number>();
  const linesV = new Set<number>();
  for (const r of rooms) {
    linesH.add(r.y0); linesH.add(r.y1);
    linesV.add(r.x0); linesV.add(r.x1);
  }
  for (const s of wallsFromRooms(rooms, oracle.doors, oracle.doorWidth)) {
    if (s.y0 === s.y1) {
      assert.ok(linesH.has(s.y0), `horizontal wall off-line at y=${s.y0}`);
    } else {
      assert.equal(s.x0, s.x1);
      assert.ok(linesV.has(s.x0), `vertical wall off-line at x=${s.x0}`);
    }
  }
});

test("oracle: every room edge point is wall or doorway — no holes", () => {
  // The completeness invariant: walk each room edge in fine steps; every
  // point must be covered by a wall segment or sit inside a door gap.
  // A gap in the builder shows up here as an uncovered point.
  const rooms: Room[] = oracle.rooms;
  const doors: Door[] = oracle.doors;
  const w = oracle.doorWidth;
  const walls = wallsFromRooms(rooms, doors, w);
  const eps = 1e-6;

  const covered = (horiz: boolean, line: number, at: number): boolean => {
    for (const s of walls) {
      const sHoriz = s.y0 === s.y1;
      if (sHoriz !== horiz) continue;
      const sLine = horiz ? s.y0 : s.x0;
      if (Math.abs(sLine - line) > eps) continue;
      const lo = horiz ? s.x0 : s.y0;
      const hi = horiz ? s.x1 : s.y1;
      if (at >= lo - eps && at <= hi + eps) return true;
    }
    // door gap?
    for (const d of doors) {
      const dLine = horiz ? d.y : d.x;
      if (Math.abs(dLine - line) > eps) continue;
      const dAt = horiz ? d.x : d.y;
      if (Math.abs(at - dAt) <= w / 2 + eps) return true;
    }
    return false;
  };

  let checked = 0;
  for (const r of rooms) {
    const step = 0.05;
    for (let x = r.x0; x <= r.x1 + eps; x += step) {
      assert.ok(covered(true, r.y0, x), `hole under room ${r.id} at y=${r.y0}, x=${x}`);
      assert.ok(covered(true, r.y1, x), `hole over room ${r.id} at y=${r.y1}, x=${x}`);
      checked++;
    }
    for (let y = r.y0; y <= r.y1 + eps; y += step) {
      assert.ok(covered(false, r.x0, y), `hole west of room ${r.id} at x=${r.x0}, y=${y}`);
      assert.ok(covered(false, r.x1, y), `hole east of room ${r.id} at x=${r.x1}, y=${y}`);
      checked++;
    }
  }
  assert.ok(checked > 500, `fixture too small to be meaningful (${checked} samples)`);
});

test("oracle: every door gap is clear of walls", () => {
  const walls = wallsFromRooms(oracle.rooms, oracle.doors, oracle.doorWidth);
  const eps = 1e-6;
  for (const d of oracle.doors) {
    // Edge orientation from the two rooms: vertical partition or horizontal.
    const ra = oracle.rooms.find((r: Room) => r.id === d.a)!;
    const rb = oracle.rooms.find((r: Room) => r.id === d.b)!;
    const vertical = Math.abs(ra.x1 - rb.x0) < eps || Math.abs(ra.x0 - rb.x1) < eps;
    for (const s of walls) {
      if (vertical) {
        if (s.x0 !== s.x1) continue; // vertical wall
        const onLine = Math.abs(s.x0 - (Math.abs(ra.x1 - rb.x0) < eps ? ra.x1 : ra.x0)) < eps;
        if (!onLine) continue;
        const lo = Math.min(s.y0, s.y1);
        const hi = Math.max(s.y0, s.y1);
        // wall must not overlap the gap [d.y - w/2, d.y + w/2]:
        assert.ok(hi <= d.y - oracle.doorWidth / 2 + eps || lo >= d.y + oracle.doorWidth / 2 - eps,
          `wall on x=${s.x0} overlaps door ${d.a}|${d.b}`);
      } else {
        if (s.y0 !== s.y1) continue; // horizontal wall
        const onLine = Math.abs(s.y0 - (Math.abs(ra.y1 - rb.y0) < eps ? ra.y1 : ra.y0)) < eps;
        if (!onLine) continue;
        const lo = Math.min(s.x0, s.x1);
        const hi = Math.max(s.x0, s.x1);
        assert.ok(hi <= d.x - oracle.doorWidth / 2 + eps || lo >= d.x + oracle.doorWidth / 2 - eps,
          `wall on y=${s.y0} overlaps door ${d.a}|${d.b}`);
      }
    }
  }
});

test("oracle: conveyor doors sit on the conveyor line", () => {
  // The five strip doors must be the conveyor's path — the seams pass
  // through exactly those gaps (complements the Python-side test).
  const stripDoors = oracle.doors.filter((d: Door) => d.y === 0);
  assert.equal(stripDoors.length, 5);
  for (const d of stripDoors) {
    const xs = oracle.conveyor.map((p: { x: number }) => p.x);
    assert.ok(
      xs.some((x0: number, i: number) => i < xs.length - 1 && d.x > x0 && d.x < xs[i + 1]),
      `door at x=${d.x} not between conveyor points`,
    );
  }
});