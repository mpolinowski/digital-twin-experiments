// The layout contract — what `m2-viewer` serves at /layout.json.
// Layout is data, not code: every rectangle, door and seam the scene draws
// comes from zones.py via the backend. This module only types and fetches.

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
  if (typeof raw.jitterExtent !== "number" || !(raw.jitterExtent >= 0)) {
    throw new Error("layout.json: bad jitterExtent");
  }
  return raw as Layout;
}

export async function fetchLayout(): Promise<Layout> {
  const res = await fetch("/layout.json", { cache: "no-store" });
  if (!res.ok) throw new Error(`layout.json: HTTP ${res.status}`);
  return validateLayout(await res.json());
}