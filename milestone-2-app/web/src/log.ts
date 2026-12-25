// The canonical log: append-only JSONL, one event per line
// {at, event_id, type, payload} — the same shape milestone-1-app writes
// and m2-viewer serves at /events.jsonl. The log is the source of
// truth; every position, WIP count and panel on screen derives from it.

import type { SidecarFinding } from "./panels.ts";

export type EventRecord = {
  at: string;
  event_id: string;
  type: string;
  payload: Record<string, unknown>;
};

export async function fetchLog(url = "/events.jsonl"): Promise<EventRecord[]> {
  const res = await fetch(url, { cache: "no-store" });
  if (res.status === 404) return []; // emit hasn't started yet — retry next poll
  if (!res.ok) throw new Error(`log: HTTP ${res.status}`);
  return parseLog(await res.text());
}

// The watchdog sidecar (N4 findings panel). Same append-only JSONL
// discipline; 404 means the watchdog never ran — an empty shift, not an
// error. parseLog's truncated-last-line tolerance applies here too.
export async function fetchSidecar(
  url = "/findings.jsonl",
): Promise<SidecarFinding[]> {
  const res = await fetch(url, { cache: "no-store" });
  if (res.status === 404) return [];
  if (!res.ok) throw new Error(`sidecar: HTTP ${res.status}`);
  return parseLog(await res.text()) as unknown as SidecarFinding[];
}

export function parseLog(text: string): EventRecord[] {
  const out: EventRecord[] = [];
  const lines = text.split("\n");
  for (let i = 0; i < lines.length; i++) {
    const trimmed = lines[i].trim();
    if (!trimmed) continue;
    try {
      out.push(JSON.parse(trimmed) as EventRecord);
    } catch (err) {
      // A truncated LAST line means the server caught a mid-write flush —
      // the next poll re-reads the whole file. Anything else is real
      // corruption and must not be silently swallowed.
      if (i === lines.length - 1) continue;
      throw new Error(`log line ${i + 1}: ${String(err)}`);
    }
  }
  return out;
}