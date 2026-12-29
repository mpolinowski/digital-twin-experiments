// Pure entity-motion derivation — the TS mirror of motion.py.
// No Babylon, no DOM: importable from node --test (Node 26 strips the
// types natively), which is where the oracle-parity assertions live.
//
// Motion rules (motion.py, ported exactly — nothing fabricated):
//   - dwell at the zone anchor between consecutive stops,
//   - straight-line interpolation between anchors while in transit,
//   - transit occupies the last TRAVEL_MIN before the next arrival and
//     compresses when the gap is shorter (arrivals are ground truth),
//   - entity_packed moves the CAN to pack (the box_out is already
//     there) and then takes it off the floor — a boxed can is no
//     longer an independent unit,
//   - order_shipped parks every box of the order at ship (finished
//     good, never consumed),
//   - consumption is inferred, never logged: an entity that is the
//     parent_id of created children (crate -> fruit, fruit -> can)
//     leaves the floor when its LAST child is created, and a can
//     leaves when it is packed. Removes entities, never moves them,
//   - rejected/disposed take an entity off the floor; reinstated puts
//     it back (parked at its last stop),
//   - after the last stop the entity parks at its last anchor,
//   - parking spots are zone anchor + sha256(entity_id) jitter — the same
//     hash the Python side runs (zones._jitter), so co-located entities
//     never overlap and replay is deterministic.
//
// Python's anchors carry a z (UNIT_Z) for Rerun; the 2D floor drops it.

import type { EventRecord } from "./log.ts";
import type { Layout } from "./layout.ts";

export const TRAVEL_MIN = 5.0;
const TRAVEL_MS = TRAVEL_MIN * 60_000;

export type Stop = { atMs: number; zone: string };

export type EntityPath = {
  id: string;
  kind: string;
  stops: Stop[]; // ts order
  floorExitMs: number | null; // rejected/disposed, or null (still on floor)
};

export type MotionCtx = {
  zones: Map<string, { x: number; y: number }>;
  jitter: Map<string, { dx: number; dy: number }>;
};

export type Sim = {
  paths: Map<string, EntityPath>;
  ctx: MotionCtx;
  t0Ms: number; // wall ms of the first logged fact
  tailMin: number; // latest minute seen in the log (live clamp target)
};

// Naive-UTC normalization (the parse_ts discipline): a bare datetime is
// UTC, never local time — mixed tz-aware/naive breaks every subtraction.
export function parseAtMs(at: string): number {
  const s = at.trim();
  const hasTz = /(?:Z|[+-]\d{2}:?\d{2})$/.test(s);
  const ms = Date.parse(hasTz ? s : `${s.replace(" ", "T")}Z`);
  if (Number.isNaN(ms)) throw new Error(`bad timestamp: ${at}`);
  return ms;
}

// sha256(entity_id) -> bounded jitter, byte-for-byte the Python side's
// zones._jitter (same hash, same scaling).
//
// crypto.subtle requires a SECURE context — https, or localhost/127.0.0.1.
// The Python server's 127.0.0.1 bind is what keeps the shipped path
// secure; serve dist/ from a bare LAN IP or a file:// URL and
// crypto.subtle is undefined, and positions fail loudly instead of
// faking a jitter. Node's test runner has Web Crypto everywhere.
export async function computeJitter(
  entityIds: Iterable<string>,
  extent: number,
): Promise<Map<string, { dx: number; dy: number }>> {
  const out = new Map<string, { dx: number; dy: number }>();
  const enc = new TextEncoder();
  for (const id of entityIds) {
    const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", enc.encode(id)));
    out.set(id, {
      dx: (digest[0] / 127.5 - 1.0) * extent,
      dy: (digest[1] / 127.5 - 1.0) * extent,
    });
  }
  return out;
}

function field(rec: EventRecord, key: string): string {
  const v = rec.payload[key];
  if (typeof v !== "string" || v.length === 0) {
    throw new Error(`${rec.type}: missing ${key}`);
  }
  return v;
}

// (entity_id, zone) pairs an event contributes — the mirror of
// motion._stops_from. One event may contribute several stops
// (order_shipped parks every box of the order at once).
function stopsFrom(ev: EventRecord, layout: Layout): { id: string; zone: string }[] {
  const p = ev.payload;
  if (ev.type === "entity_created" || ev.type === "entity_step_passed") {
    const zone = layout.stepZone[p.step as string];
    if (zone === undefined) return [];
    return [{ id: field(ev, "entity_id"), zone }];
  }
  if (ev.type === "entity_packed") {
    // The can arrives at pack; the box_out is already there.
    return [{ id: field(ev, "can_id"), zone: "pack" }];
  }
  if (ev.type === "order_shipped") {
    const boxes = Array.isArray(p.box_out_ids) ? (p.box_out_ids as unknown[]) : [];
    return boxes.map((b) => ({ id: String(b), zone: "ship" }));
  }
  return [];
}

/**
 * Derive every entity's motion path from the canonical log — the mirror
 * of motion.build_paths. Async only because the jitter hash is async;
 * everything downstream (positionAt/zoneAt/wipAt) is pure and sync.
 */
export async function buildPaths(events: EventRecord[], layout: Layout): Promise<Sim> {
  const kinds = new Map<string, string>();
  const stopsById = new Map<string, Stop[]>();
  const exits = new Map<string, number>();
  // Inferred consumption (mirror of motion.py): the log records creation
  // and passage but not transformation, so "when did this entity stop
  // being an independent floor unit" is derived here, never logged. Both
  // maps only ever REMOVE entities; they never move them.
  const consumedByParent = new Map<string, number>(); // parent -> last child created
  const packedAt = new Map<string, number>();         // can -> entity_packed ts
  let t0Ms = Number.POSITIVE_INFINITY;

  for (const ev of events) {
    const atMs = parseAtMs(ev.at);
    if (atMs < t0Ms) t0Ms = atMs;
    const p = ev.payload;
    if (ev.type === "entity_created") {
      kinds.set(field(ev, "entity_id"), typeof p.kind === "string" ? p.kind : "unknown");
      const parent = p.parent_id;
      if (typeof parent === "string" && parent.length > 0) {
        const prev = consumedByParent.get(parent);
        if (prev === undefined || atMs > prev) consumedByParent.set(parent, atMs);
      }
    } else if (ev.type === "entity_packed") {
      const canId = p.can_id;
      if (typeof canId === "string" && canId.length > 0) packedAt.set(canId, atMs);
    }
    for (const { id, zone } of stopsFrom(ev, layout)) {
      const stops = stopsById.get(id);
      if (stops) stops.push({ atMs, zone });
      else stopsById.set(id, [{ atMs, zone }]);
    }
    if (ev.type === "entity_rejected" || ev.type === "entity_disposed") {
      exits.set(field(ev, "entity_id"), atMs);
    } else if (ev.type === "entity_reinstated") {
      exits.delete(field(ev, "entity_id"));
    }
  }

  // Sort each entity's stops by ts anyway — a backdated injection must
  // not corrupt the timeline (motion.py: same rule, same reason).
  const jitterIds = new Set(stopsById.keys());
  const jitter = await computeJitter(jitterIds, layout.jitterExtent);

  const paths = new Map<string, EntityPath>();
  for (const [id, stops] of stopsById) {
    stops.sort((a, b) => a.atMs - b.atMs);
    // Exit precedence: explicit reject/dispose (popped by reinstate) wins;
    // otherwise inferred consumption — last-child-created for a parent,
    // packed-at for a can (mirror of motion.py).
    paths.set(id, {
      id,
      kind: kinds.get(id) ?? "unknown",
      stops,
      floorExitMs: exits.get(id) ?? consumedByParent.get(id) ?? packedAt.get(id) ?? null,
    });
  }

  const zones = new Map(layout.zones.map((z) => [z.id, { x: z.x, y: z.y }]));
  let tailMin = 0;
  for (const ev of events) {
    const atMin = (parseAtMs(ev.at) - t0Ms) / 60_000;
    if (atMin > tailMin) tailMin = atMin;
  }
  if (events.length === 0) t0Ms = 0;

  return { paths, ctx: { zones, jitter }, t0Ms, tailMin };
}

// Parking spot: zone anchor + entity jitter (zones.unit_anchor, minus z).
function anchor(zoneId: string, entityId: string, ctx: MotionCtx): { x: number; y: number } {
  const z = ctx.zones.get(zoneId);
  if (!z) throw new Error(`positionAt: unknown zone ${zoneId}`);
  const j = ctx.jitter.get(entityId) ?? { dx: 0, dy: 0 };
  return { x: z.x + j.dx, y: z.y + j.dy };
}

// (moveStartMs, travelMs) for the segment t0 -> t1: transit occupies the
// last TRAVEL_MIN before t1 (or the whole gap when shorter), so the
// entity arrives exactly at t1 — the motion._transit_window mirror.
function transitWindow(t0Ms: number, t1Ms: number): [number, number] {
  const gapMs = t1Ms - t0Ms;
  const travelMs = Math.min(TRAVEL_MS, gapMs);
  return [t1Ms - travelMs, travelMs];
}

/**
 * Position of one entity at wall-ms *tMs* — null while off-floor
 * (before its first stop, or at/after a floor exit). Deterministic:
 * same path + same t, same numbers, every run. This is the function
 * the scrub bar drives.
 */
export function positionAt(
  path: EntityPath,
  tMs: number,
  ctx: MotionCtx,
): { x: number; y: number } | null {
  const stops = path.stops;
  if (stops.length === 0 || tMs < stops[0].atMs) return null;
  if (path.floorExitMs !== null && tMs >= path.floorExitMs) return null;

  for (let i = 0; i < stops.length - 1; i++) {
    const s0 = stops[i];
    const s1 = stops[i + 1];
    if (!(s0.atMs <= tMs && tMs < s1.atMs)) continue;

    if (s0.zone === s1.zone) return anchor(s0.zone, path.id, ctx); // dwelling

    const [moveStart, travelMs] = transitWindow(s0.atMs, s1.atMs);
    if (tMs < moveStart) return anchor(s0.zone, path.id, ctx); // waiting at station
    const frac = (tMs - moveStart) / travelMs;
    const a = anchor(s0.zone, path.id, ctx);
    const b = anchor(s1.zone, path.id, ctx);
    return { x: a.x + (b.x - a.x) * frac, y: a.y + (b.y - a.y) * frac };
  }

  // After the last stop: parked at the last anchor until the shift ends
  // or the entity is disposed.
  return anchor(stops[stops.length - 1].zone, path.id, ctx);
}

/**
 * Zone the entity belongs to at *tMs* (the WIP convention): while moving
 * this is the TARGET zone — "heading to", same as the erp leg. Null
 * off-floor. The motion.zone_at mirror.
 */
export function zoneAt(path: EntityPath, tMs: number, ctx: MotionCtx): string | null {
  if (positionAt(path, tMs, ctx) === null) return null;
  const stops = path.stops;
  for (let i = 0; i < stops.length - 1; i++) {
    const s0 = stops[i];
    const s1 = stops[i + 1];
    if (s0.atMs <= tMs && tMs < s1.atMs) {
      if (s0.zone === s1.zone) return s0.zone;
      const [moveStart] = transitWindow(s0.atMs, s1.atMs);
      return tMs >= moveStart ? s1.zone : s0.zone;
    }
  }
  return stops[stops.length - 1].zone;
}

/** Entity counts per zone at *tMs* — only zones with >= 1 entity appear
 * (the Python defaultdict shape, mirrored exactly). The wip_at mirror. */
export function wipAt(paths: Map<string, EntityPath>, tMs: number, ctx: MotionCtx): Record<string, number> {
  const counts: Record<string, number> = {};
  for (const path of paths.values()) {
    const zone = zoneAt(path, tMs, ctx);
    if (zone !== null) counts[zone] = (counts[zone] ?? 0) + 1;
  }
  return counts;
}

/**
 * The scrub slider's max, rounded UP to the step grid (REVIEW.md): a raw
 * tail of 494.2333 min with a 0.5-min step tops the slider out at 494.0 —
 * the last half minute, where the demo's resolutions land, unreachable by
 * scrubbing. Rounding up keeps the whole tail reachable; scrubbing past
 * the tail is honest by construction (positionAt of an out-of-range t is
 * the final state, never invented motion).
 */
export function scrubGridMax(tailMin: number, stepMin: number): number {
  if (!Number.isFinite(tailMin) || tailMin <= 0) return 0;
  if (!Number.isFinite(stepMin) || stepMin <= 0) return tailMin;
  return Math.ceil(tailMin / stepMin) * stepMin;
}