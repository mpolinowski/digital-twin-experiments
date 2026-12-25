// Wall derivation — the pure core of the N2 floor plan.
//
// Input: rooms (axis-aligned rects) + doors (points on shared edges).
// Output: wall segments. Python ships neither — walls are *derived* from
// the room/door contract, so the plan can never disagree with itself.
//
// Rules:
//   - A shared edge between two rooms is a partition. If the pair has a
//     door, the door carves a gap of doorWidth centred on the door point.
//   - Edges not shared with any neighbour are perimeter — full walls.
//   - Collinear fragments that touch merge (no doubled vertices at joins).
//   - Point contacts (corner-only touches) are not shared edges.
//
// No Babylon, no DOM: node --test imports this directly.

export type Rect = { x0: number; y0: number; x1: number; y1: number };
export type Room = Rect & { id: string };
export type Door = { a: string; b: string; x: number; y: number };
export type WallSeg = { x0: number; y0: number; x1: number; y1: number };

const EPS = 1e-9;

function eq(a: number, b: number): boolean {
  return Math.abs(a - b) < EPS;
}

// One maximal collinear run of wall, with its fixed coordinate and span.
type Frag = { horiz: boolean; line: number; lo: number; hi: number };

/**
 * Derive wall segments from rooms + doors.
 * Segments are axis-aligned: horizontal ones have y0 === y1, vertical
 * ones x0 === x1, in the plan frame (x, y meters).
 */
export function wallsFromRooms(rooms: Room[], doors: Door[], doorWidth: number): WallSeg[] {
  const frags: Frag[] = [];
  // Per room, the spans already covered by a neighbour on each axis line.
  const subtracted = new Map<Room, { h: Frag[]; v: Frag[] }>();

  // 1. Shared edges: partitions (minus door gaps) + subtraction notes.
  for (let i = 0; i < rooms.length; i++) {
    for (let j = i + 1; j < rooms.length; j++) {
      const a = rooms[i];
      const b = rooms[j];
      const door = doors.find(
        (d) => (d.a === a.id && d.b === b.id) || (d.a === b.id && d.b === a.id),
      );

      // Horizontal shared edge: one room's y1 === other's y0.
      let line: number | null = null;
      if (eq(a.y1, b.y0)) line = a.y1;
      else if (eq(a.y0, b.y1)) line = a.y0;
      if (line !== null) {
        const lo = Math.max(a.x0, b.x0);
        const hi = Math.min(a.x1, b.x1);
        if (hi - lo > EPS) {
          addPartition(frags, true, line, lo, hi, door, doorWidth);
          noteSubtracted(subtracted, a, true, line, lo, hi);
          noteSubtracted(subtracted, b, true, line, lo, hi);
        }
      }

      // Vertical shared edge: one room's x1 === other's x0.
      line = null;
      if (eq(a.x1, b.x0)) line = a.x1;
      else if (eq(a.x0, b.x1)) line = a.x0;
      if (line !== null) {
        const lo = Math.max(a.y0, b.y0);
        const hi = Math.min(a.y1, b.y1);
        if (hi - lo > EPS) {
          addPartition(frags, false, line, lo, hi, door, doorWidth);
          noteSubtracted(subtracted, a, false, line, lo, hi);
          noteSubtracted(subtracted, b, false, line, lo, hi);
        }
      }
    }
  }

  // 2. Free edges: each room's four sides minus neighbour-covered spans.
  for (const r of rooms) {
    const sub = subtracted.get(r) ?? { h: [], v: [] };
    cutFreeEdge(frags, true, r.y0, r.x0, r.x1, sub.h);
    cutFreeEdge(frags, true, r.y1, r.x0, r.x1, sub.h);
    cutFreeEdge(frags, false, r.x0, r.y0, r.y1, sub.v);
    cutFreeEdge(frags, false, r.x1, r.y0, r.y1, sub.v);
  }

  // 3. Merge collinear touching fragments, then emit segments.
  return mergeAndEmit(frags);
}

function addPartition(
  frags: Frag[],
  horiz: boolean,
  line: number,
  lo: number,
  hi: number,
  door: Door | undefined,
  doorWidth: number,
): void {
  if (!door) {
    frags.push({ horiz, line, lo, hi });
    return;
  }
  const at = horiz ? door.x : door.y; // free-axis coordinate of the door
  const g0 = at - doorWidth / 2;
  const g1 = at + doorWidth / 2;
  // Clamp: a door misplaced outside the shared interval must not stretch
  // a fragment past the edge (Python's contract test guards placement;
  // this is the belt-and-braces version).
  if (Math.min(g0, hi) - lo > EPS) {
    frags.push({ horiz, line, lo, hi: Math.min(g0, hi) });
  }
  if (hi - Math.max(g1, lo) > EPS) {
    frags.push({ horiz, line, lo: Math.max(g1, lo), hi });
  }
}

function noteSubtracted(
  map: Map<Room, { h: Frag[]; v: Frag[] }>,
  r: Room,
  horiz: boolean,
  line: number,
  lo: number,
  hi: number,
): void {
  let e = map.get(r);
  if (!e) {
    e = { h: [], v: [] };
    map.set(r, e);
  }
  (horiz ? e.h : e.v).push({ horiz, line, lo, hi });
}

// Emit the parts of [lo, hi] not covered by any subtracted span on the line.
function cutFreeEdge(
  frags: Frag[],
  horiz: boolean,
  line: number,
  lo: number,
  hi: number,
  sub: Frag[],
): void {
  const spans = sub
    .filter((s) => eq(s.line, line))
    .map((s) => [s.lo, s.hi] as const)
    .sort((p, q) => p[0] - q[0]);
  let cursor = lo;
  for (const [s0, s1] of spans) {
    if (s0 - cursor > EPS) {
      frags.push({ horiz, line, lo: cursor, hi: Math.min(s0, hi) });
    }
    cursor = Math.max(cursor, s1);
    if (cursor >= hi - EPS) return;
  }
  if (hi - cursor > EPS) {
    frags.push({ horiz, line, lo: cursor, hi });
  }
}

function mergeAndEmit(frags: Frag[]): WallSeg[] {
  const out: WallSeg[] = [];
  // Group by collinearity: (orientation, fixed coordinate).
  const groups = new Map<string, Frag[]>();
  for (const f of frags) {
    const key = `${f.horiz ? "h" : "v"}:${f.line}`;
    const g = groups.get(key);
    if (g) g.push(f);
    else groups.set(key, [f]);
  }
  for (const g of groups.values()) {
    g.sort((p, q) => p.lo - q.lo);
    let cur = g[0];
    for (const f of g.slice(1)) {
      if (f.lo - cur.hi <= EPS) {
        cur = { ...cur, hi: Math.max(cur.hi, f.hi) }; // touching: merge
      } else {
        out.push(seg(cur));
        cur = f;
      }
    }
    out.push(seg(cur));
  }
  return out;

  function seg(f: Frag): WallSeg {
    return f.horiz
      ? { x0: f.lo, y0: f.line, x1: f.hi, y1: f.line }
      : { x0: f.line, y0: f.lo, x1: f.line, y1: f.hi };
  }
}