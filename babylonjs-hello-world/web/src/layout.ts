// The layout contract: Python owns the layout (zones, totes, shift frame)
// and serves it at /layout.json — the client never duplicates it. Same
// philosophy as milestone-1-app's zones.py, served instead of imported.

export type Zone = {
  id: string;
  label: string;
  x: number;
  z: number;
  w: number;
  h: number;
  color: string;
};

export type Tote = { id: string; color: string; startMin: number };

export type Layout = {
  shiftStart: string; // naive UTC ISO — the timeline's minute 0 reference
  shiftLenMin: number;
  dwellMin: number;
  travelMin: number;
  paceSPerMin: number; // server wall-seconds per shift minute (live rate)
  flow: string[];
  zones: Zone[];
  totes: Tote[];
};

export async function fetchLayout(url = "/layout.json"): Promise<Layout> {
  const res = await fetch(url, { cache: "no-store" });
  if (!res.ok) throw new Error(`layout: HTTP ${res.status}`);
  return (await res.json()) as Layout;
}