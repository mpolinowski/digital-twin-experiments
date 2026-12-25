// Pure position derivation — the TS mirror of hello.py's positions_at().
// No Babylon, no DOM: importable from node --test (Node 26 strips the
// types natively), which is where the determinism assertions live.
//
// Motion rules (ported from milestone-1-app's motion.py semantics, not
// its code): entities dwell at stops and travel in straight lines between
// zone anchors; the travel window ends exactly at the next arrival and
// compresses when the gap is shorter; before the first arrival the entity
// is off-floor; after the last arrival it parks at the final anchor.

import type { EventRecord } from "./log.ts";
import type { Layout } from "./layout.ts";

export type Stop = { zone: string; atMin: number };

export type Timeline = {
  t0Ms: number; // wall ms of the first logged fact = shift minute 0
  tailMin: number; // latest minute seen in the log (live-clock clamp target)
  done: boolean; // cycle_closed seen
  stopsByTote: Map<string, Stop[]>;
  zonePos: Map<string, { x: number; z: number }>;
};

// Naive-UTC normalization (the parse_ts discipline): a bare datetime is
// UTC, never local time — mixed tz-aware/naive breaks interpolation.
export function parseAtMs(at: string): number {
  const s = at.trim();
  const hasTz = /(?:Z|[+-]\d{2}:?\d{2})$/.test(s);
  const ms = Date.parse(hasTz ? s : `${s.replace(" ", "T")}Z`);
  if (Number.isNaN(ms)) throw new Error(`bad timestamp: ${at}`);
  return ms;
}

export function buildTimeline(events: EventRecord[], layout: Layout): Timeline {
  const zonePos = new Map(layout.zones.map((z) => [z.id, { x: z.x, z: z.z }]));
  const timeline: Timeline = {
    t0Ms: 0,
    tailMin: 0,
    done: false,
    stopsByTote: new Map(),
    zonePos,
  };
  if (events.length === 0) return timeline;

  let t0Ms = Number.POSITIVE_INFINITY;
  for (const ev of events) t0Ms = Math.min(t0Ms, parseAtMs(ev.at));
  timeline.t0Ms = t0Ms;

  for (const ev of events) {
    const atMin = (parseAtMs(ev.at) - t0Ms) / 60_000;
    if (atMin > timeline.tailMin) timeline.tailMin = atMin;
    if (ev.type === "cycle_closed") timeline.done = true;
    if (ev.type === "tote_arrived") {
      const toteId = String(ev.payload.tote_id);
      const stops = timeline.stopsByTote.get(toteId) ?? [];
      stops.push({ zone: String(ev.payload.zone), atMin });
      timeline.stopsByTote.set(toteId, stops);
    }
  }
  for (const stops of timeline.stopsByTote.values()) {
    stops.sort((a, b) => a.atMin - b.atMin);
  }
  return timeline;
}

// Position of one tote at shift minute t — null while off-floor
// (before its first arrival). Deterministic: same stops + same t,
// same numbers, every run. This is the function the scrub bar drives.
export function positionAt(
  stops: Stop[],
  zonePos: Map<string, { x: number; z: number }>,
  tMin: number,
  dwellMin: number,
  travelMin: number,
): { x: number; z: number } | null {
  if (stops.length === 0) return null;
  if (tMin < stops[0].atMin) return null; // off-floor before first arrival

  // Last stop with atMin <= t.
  let idx = 0;
  for (let k = 0; k < stops.length; k++) {
    if (stops[k].atMin <= tMin) idx = k;
    else break;
  }
  const a = stops[idx];
  const zoneA = zonePos.get(a.zone);
  if (!zoneA) throw new Error(`positionAt: unknown zone ${a.zone}`);

  // Dwelling at a, or parked at the final anchor after the last stop.
  if (tMin <= a.atMin + dwellMin || idx === stops.length - 1) return zoneA;

  const b = stops[idx + 1];
  const zoneB = zonePos.get(b.zone);
  if (!zoneB) throw new Error(`positionAt: unknown zone ${b.zone}`);

  // Travel window ends exactly at b.atMin; compresses when the gap
  // between arrivals is shorter than dwell + travel (motion.py rule).
  const travelLen = Math.min(travelMin, Math.max(0, b.atMin - a.atMin - dwellMin));
  const windowStart = b.atMin - travelLen;
  if (tMin < windowStart) return zoneA; // gap too short: dwell eats the travel

  const frac = travelLen === 0 ? 1 : Math.min(1, (tMin - windowStart) / travelLen);
  return {
    x: zoneA.x + (zoneB.x - zoneA.x) * frac,
    z: zoneA.z + (zoneB.z - zoneA.z) * frac,
  };
}