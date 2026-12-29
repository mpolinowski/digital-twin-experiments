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
  params?: { lane?: "physical" | "sim"; scenario?: string | null },
): Promise<EventsEnvelope> {
  let url = "/v1/events?limit=1000";
  if (params?.lane === "sim") {
    url += "&lane=sim";
    if (params.scenario !== null && params.scenario !== undefined) {
      url += `&scenario=${encodeURIComponent(params.scenario)}`;
    }
  }
  return getJson<EventsEnvelope>(url);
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
