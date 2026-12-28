// Perception health panel readers — pick fields off the /v1/
// perception-health doc, same discipline as kpi.ts: the twin derived
// every state; this module only selects and lines them up.
//
// The doc's state vocabulary (online, camera_offline, broker_down, torn,
// unknown) renders VERBATIM. Re-bucketing health states client-side would
// put the twin's taxonomy in the UI's hands — the one thing the panel
// exists to avoid. Unknown is rendered as unknown, never folded into
// "fine".

import type {
  PerceptionHealthResponse,
  PerceptionSource,
  SchemaStamp,
} from "./api/client.ts";

export interface SourceRow {
  id: string;
  state: string;
  reason: string | null;
  lastSeenAt: string | null;
  silentForS: number | null;
  lastSeq: number | null;
  openGaps: number;
}

/** Source rows in the doc's own order (first-appearance — the fold's
 * determinism carries through the JSON). */
export function perceptionRows(
  doc: PerceptionHealthResponse,
): SourceRow[] {
  return Object.entries(doc.sources).map(([id, s]: [string, PerceptionSource]) => ({
    id,
    state: s.state,
    reason: s.reason,
    lastSeenAt: s.last_seen_at,
    silentForS: s.silent_for_s,
    lastSeq: s.last_seq,
    openGaps: s.open_gaps,
  }));
}

/** The summary line: "2 online · 1 unknown", or null when the doc has
 * nothing to summarize (the shell then says so in its own words). */
export function summaryLine(doc: PerceptionHealthResponse): string | null {
  const parts = Object.entries(doc.summary).map(([state, n]) => `${n} ${state}`);
  return parts.length > 0 ? parts.join(" · ") : null;
}

/** The schema stamp as text: "schema: ingest/1 ×263 · v2 ×17". Unknown
 * tags render verbatim — named, never normalized away (the API's own
 * discipline, kept here). */
export function schemaLine(stamp: SchemaStamp): string {
  const tags = Object.entries(stamp.tags)
    .map(([tag, n]) => `${tag} ×${n}`)
    .join(" · ");
  return `schema: ${tags}`;
}