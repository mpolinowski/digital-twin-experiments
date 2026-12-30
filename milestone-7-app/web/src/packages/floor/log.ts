// The canonical log — m7's adapter over the twin's /v1/ surface.
//
// WHAT CHANGED FROM m2 (deliberate, and only here): m2 read raw JSONL
// from /events.jsonl and /findings.jsonl. The twin serves BOTH as
// evidence-stamped /v1/ envelopes, and every byte in this app goes
// through the shell's ONE data path (api/client.ts getJson) — so the
// fetch adapters live here and nothing else knows the envelope shapes.
//
// WHAT STAYED BYTE-FAITHFUL: EventRecord and parseLog. The record shape
// is the twin's ({at, event_id, type, payload} — /v1/events adds a
// "line" evidence field the folds ignore), and parseLog's
// truncated-last-line tolerance still governs any JSONL a test feeds it.
//
// The m2 404-means-not-started-yet rule does NOT carry over: a 404 on a
// /v1/ route is a misconfiguration, not an empty shift. ApiError
// propagates; the floor panel's poll loop turns repeated failures into
// the stale badge (REVIEW.md hygiene), never a silently empty board.

import { getJson } from "../../api/client.ts";
import type { SidecarFinding } from "./panels.ts";

export type EventRecord = {
  at: string;
  event_id: string;
  type: string;
  payload: Record<string, unknown>;
  /** O6: the sim fold passes the m5 records through verbatim, and they
   * carry a top-level ``source: "sim"`` — typed here so a surface can
   * NAME the tag (P7's chip) instead of discovering it by accident.
   * The physical log carries no such field; absent is absent. */
  source?: string;
  /** The /v1/events evidence field (both lanes: the twin stamps it, the
   * gateway's sim fold mirrors it — gateway.py "Mirrors m4's read_events
   * discipline exactly"). The FOLDS ignore it; the store's merge keys on
   * it (an append-only log never rewrites a line). Absent only on
   * parseLog fixtures — the store never sees those. */
  line?: number;
};

/** The /v1/events envelope, verified against the live route. MAX_LIMIT
 * is 1000; the twin's cap keeps the NEWEST window of the log (tail
 * retention — a growing log must not starve the LIVE tail), so a log
 * longer than the limit truncates its OLDER head — the truncated flag
 * is the honest warning, and the floor surface renders it instead of
 * pretending a complete replay. */
export interface EventsEnvelope {
  events: EventRecord[];
  evidence: { as_of: string; events: number; log: string };
  limit: number;
  truncated: boolean;
}

/** The sim lane's ask (O6): the SAME endpoint, one query param. The
 * gateway folds the m5 artifacts at the edge and answers in the twin's
 * exact envelope — the adapter cannot tell the lanes apart, and neither
 * can the fold. Physical lane: no param at all, byte-identical to
 * before (the twin's own default; an explicit lane=physical would only
 * re-state it). The edge validates every param and refuses malformed
 * asks by name — those errors propagate, never get smoothed over. */
export async function fetchEvents(
  params?: {
    lane?: "physical" | "sim";
    scenario?: string | null;
    /** Server-side type filter — the history seed fetches one type at a
     * time (each under the cap) instead of one flood-shaped window. */
    type?: string;
  },
): Promise<EventsEnvelope> {
  let url = "/v1/events?limit=1000";
  if (params?.lane === "sim") {
    url += "&lane=sim";
    if (params.scenario !== null && params.scenario !== undefined) {
      url += `&scenario=${encodeURIComponent(params.scenario)}`;
    }
  }
  if (params?.type !== undefined) {
    url += `&type=${encodeURIComponent(params.type)}`;
  }
  return getJson<EventsEnvelope>(url);
}

// --- the history seed (the fresh-boot gap fix) --------------------------------------
//
// /v1/events tail-caps at MAX_LIMIT (1000): a live flood past the cap
// pushes the OLDER head out — and the cumulative folds (TP, gates, WIP
// paths, order status) fold over whatever the store holds. A fresh boot
// onto a long log therefore folded a window with NO canonical history
// and the rows built wrong, silently (MISSION.md open finding,
// 2026-12-30: "the WIP/TP/gate rows never build").
//
// The fix: at boot (and lane switch) the store seeds itself with the
// FULL history of every event type a fold consumes — one typed fetch per
// type, each under the cap — then merges the live window on top. The
// folds stay pure folds over ONE set of events; the server's cap becomes
// a delivery detail, not a silent data loss. Option (b) of the finding
// (client-side windowed counts) stays rejected: this is not a second
// source of truth, it is the SAME log delivered whole.

/** Every event type a fold consumes, with its consumer named. NOT
 * seeded: telemetry_read — it IS the flood (2360 of the live log's
 * 3761 rows), so a typed seed of it truncates forever. The §5 chart is
 * windowed BY DESIGN (§5 grammar) and the P2 pills fold honest-empty
 * over the window — the latest reading rides the live tail. */
export const HISTORY_SEED_TYPES = [
  "entity_created", // paths + kinds (buildPaths), orders Done%, P4 drill-in
  "entity_step_passed", // TP row (throughputAt), paths
  "entity_packed", // paths, orders Done%
  "entity_rejected", // paths exits (position.ts)
  "entity_disposed", // paths exits
  "entity_reinstated", // paths exit removal
  "inspection_recorded", // gate row (gateSummary)
  "order_placed", // order-status fold (panels.ts)
  "order_shipped", // paths, order status
  "cycle_closed", // order status
  "emergency_stock_set", // insights recs fold (recs.ts)
] as const;

/** The store's write primitive: union by evidence line, append-only.
 * A log never rewrites a line, so ``line`` is the identity; a row
 * without one (parseLog fixtures) falls back to content identity.
 * Returns the SAME array when nothing is new — the poll's change check
 * rides on reference equality, so a steady-state poll costs no second
 * JSON.stringify and fires no phantom rebuild. */
export function mergeEventRows(
  existing: EventRecord[],
  incoming: EventRecord[],
): EventRecord[] {
  if (incoming.length === 0) return existing;
  if (existing.length === 0) return [...incoming].sort(byLine);
  const seen = new Set(existing.map(rowKey));
  const added = incoming.filter((r) => !seen.has(rowKey(r)));
  if (added.length === 0) return existing;
  return [...existing, ...added].sort(byLine);
}

function rowKey(r: EventRecord): string {
  return r.line !== undefined ? `l:${r.line}` : `j:${JSON.stringify(r)}`;
}

function byLine(a: EventRecord, b: EventRecord): number {
  return (a.line ?? 0) - (b.line ?? 0);
}

export interface HistorySeed {
  /** Every seeded row, merged by line. */
  rows: EventRecord[];
  /** Types whose fetch FAILED or came back truncated: the history is
   * incomplete for them. The surface names the gap (historyTruncated)
   * instead of under-counting silently — the findings discipline. */
  gaps: string[];
}

/** The boot/lane-switch seed: one typed fetch per HISTORY_SEED_TYPES
 * entry, all in parallel (a failing type never fails the seed — it
 * lands in ``gaps``; truncation is the same fact from the server's
 * side). Steady-state polls skip this entirely and just merge. */
export async function fetchHistorySeed(
  params?: { lane?: "physical" | "sim"; scenario?: string | null },
): Promise<HistorySeed> {
  const results = await Promise.allSettled(
    HISTORY_SEED_TYPES.map((type) => fetchEvents({ ...params, type })),
  );
  const rows: EventRecord[] = [];
  const gaps: string[] = [];
  results.forEach((result, i) => {
    const type = HISTORY_SEED_TYPES[i];
    if (result.status === "fulfilled" && !result.value.truncated) {
      rows.push(...result.value.events);
    } else {
      gaps.push(type);
      if (result.status === "rejected") {
        console.warn(`history seed: ${type} fetch failed:`, result.reason);
      } else {
        console.warn(
          `history seed: ${type} exceeded the route cap — ` +
            "history incomplete for that type",
        );
      }
    }
  });
  return { rows: mergeEventRows([], rows), gaps };
}

/** The /v1/findings envelope — the watchdog sidecar as a route. The
 * findings themselves are SidecarFinding records (the fold in panels.ts
 * refuses to obey their static status field; the log outranks them at
 * every cursor). The route's `note` explains an empty list honestly
 * ("no findings sidecar yet — the shift's record is clean, or findings
 * were never written"); the adapter passes it through for the panel to
 * show rather than swallowing it. */
export interface FindingsEnvelope {
  findings: SidecarFinding[];
  note: string;
  truncated: boolean;
  evidence: { as_of: string; events: number; log: string };
}

export async function fetchFindings(): Promise<FindingsEnvelope> {
  return getJson<FindingsEnvelope>("/v1/findings");
}

// --- JSONL parsing (byte-faithful lift from m2) ---------------------------------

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
