// The layout contract — served by the twin at /v1/layout (m7's O2 scope
// change: read_layout() in zones.py is byte-identical to m2's
// layout_json(), so the contract below is the same contract m2 proved).
// Layout is data, not code: every rectangle, door and seam the scene
// draws comes from zones.py via the backend. This module only types,
// validates, and fetches — through the shell's ONE data path.
//
// Lift note: validateLayout and every type are byte-faithful from m2;
// only fetchLayout's URL/transport changed (/layout.json -> /v1/layout
// via api/client.ts).

export type Zone = { id: string; x: number; y: number; color: string };
export type Room = {
  id: string;
  x0: number;
  y0: number;
  x1: number;
  y1: number;
  color: string;
  label: string;
  steps: string;
};
export type Door = { a: string; b: string; x: number; y: number };
export type FloorPlan = {
  rooms: Room[];
  doors: Door[];
  doorWidth: number;
  conveyor: { x: number; y: number }[];
};
export type Layout = {
  zones: Zone[];
  kindColors: Record<string, string>;
  stepZone: Record<string, string>;
  jitterExtent: number;
  floor: FloorPlan;
};

function isObj(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null;
}

// Validate at the boundary — a malformed layout is a server bug and must
// fail loudly here, not as a NaN mesh three frames later.
export function validateLayout(raw: unknown): Layout {
  if (!isObj(raw) || !isObj(raw.floor)) throw new Error("layout.json: missing floor");
  const f = raw.floor;
  if (!Array.isArray(f.rooms) || f.rooms.length === 0) throw new Error("layout.json: rooms empty");
  if (!Array.isArray(f.doors)) throw new Error("layout.json: doors missing");
  if (typeof f.doorWidth !== "number" || !(f.doorWidth > 0)) throw new Error("layout.json: bad doorWidth");
  if (!Array.isArray(f.conveyor) || f.conveyor.length === 0) throw new Error("layout.json: conveyor empty");
  for (const raw of f.rooms as unknown[]) {
    if (!isObj(raw) || typeof raw.id !== "string") throw new Error("layout.json: room without id");
    const r = raw as { x0: number; y0: number; x1: number; y1: number };
    if (!(r.x0 < r.x1) || !(r.y0 < r.y1)) throw new Error(`layout.json: room ${raw.id} is not a rect`);
  }
  if (!Array.isArray(raw.zones)) throw new Error("layout.json: zones missing");
  // Zone anchors and the step->zone map get the same treatment as rooms:
  // layout is data, so a bad hand-edit must fail HERE, loudly — not as a
  // NaN anchor or an unknown-zone throw inside the render loop, every
  // frame, badge unchanged (REVIEW.md).
  const zoneIds = new Set<string>();
  for (const zraw of raw.zones as unknown[]) {
    if (!isObj(zraw) || typeof zraw.id !== "string") {
      throw new Error("layout.json: zone without id");
    }
    const z = zraw as { x: unknown; y: unknown };
    if (!Number.isFinite(z.x) || !Number.isFinite(z.y)) {
      throw new Error(`layout.json: zone ${zraw.id} has a non-finite anchor`);
    }
    zoneIds.add(zraw.id);
  }
  if (!isObj(raw.stepZone)) throw new Error("layout.json: stepZone missing");
  for (const [step, zoneId] of Object.entries(raw.stepZone)) {
    if (!zoneIds.has(zoneId as string)) {
      throw new Error(
        `layout.json: step ${step} routes to unknown zone ${String(zoneId)}`,
      );
    }
  }
  if (typeof raw.jitterExtent !== "number" || !(raw.jitterExtent >= 0)) {
    throw new Error("layout.json: bad jitterExtent");
  }
  return raw as Layout;
}

import { getJson } from "../../api/client.ts";

export async function fetchLayout(): Promise<Layout> {
  // The route returns the full Layout contract, unwrapped (read_layout()
  // takes no record input, so there is no evidence stamp — verified).
  // validateLayout is still the gate: a malformed contract is a server
  // bug and fails HERE, loudly.
  const raw = await getJson<unknown>("/v1/layout");
  return validateLayout(raw);
}