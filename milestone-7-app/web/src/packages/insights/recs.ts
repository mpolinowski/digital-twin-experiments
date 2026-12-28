// ADVISORY recommendations (O5) — derived from the canonical log, PURE.
//
// WHY THIS FOLD LOOKS LIKE IT DOES: the live twin serves the M1 run —
// its log carries NO finding_reported events and no findings sidecar,
// so there are no findings to seed recommendations from. The signals
// that ARE in the log are the emergency_stock_set events (m1's stock
// rescue path). This fold harvests those, one rec per signal, mirroring
// m5's Recommendation shape: id, status ADVISORY, the seed rule that
// fired, the subject, and the EXACT event ids as evidence.
//
// The template sentence is NOT composed here — the opener fills the
// locale template from the fields below (this module never writes
// prose). When the log carries findings, this fold grows a findings
// path; today it says what it can prove and nothing more.

import type { EventRecord } from "../floor/log.ts";

export interface AdvisoryRec {
  /** ADV-nnnnnn, in lane order — m5's id vocabulary. */
  recommendation_id: string;
  /** Always ADVISORY: a recommendation is advice, never an order. */
  status: "ADVISORY";
  /** The seed rule that fired (m5's `rule`, as data). */
  rule: string;
  /** The station stage the signal is about. */
  subject: string;
  /** The template's data — the opener fills the locale template. */
  stage: string;
  qty: number | null;
  certified_at: string | null;
  /** The exact event ids the rec derives from — the citation
   * vocabulary, nothing invented. */
  evidence: string[];
}

/** The fold: emergency_stock_set events in, ADVISORY recs out. Events
 * that are not stock signals are ignored; a signal without a stage is
 * not data (m5's discipline: an unknown kind gets no advice, never a
 * guess). */
export function buildRecs(events: readonly EventRecord[]): AdvisoryRec[] {
  const recs: AdvisoryRec[] = [];
  for (const ev of events) {
    if (ev.type !== "emergency_stock_set") continue;
    const p = ev.payload;
    const stage = typeof p["stage"] === "string" ? p["stage"] : "";
    if (stage === "") continue;
    recs.push({
      recommendation_id: `ADV-${String(recs.length + 1).padStart(6, "0")}`,
      status: "ADVISORY",
      rule: "emergency_stock_set",
      subject: stage,
      stage,
      qty: typeof p["qty"] === "number" ? p["qty"] : null,
      certified_at:
        typeof p["certified_at"] === "string" ? p["certified_at"] : null,
      evidence: [ev.event_id],
    });
  }
  return recs;
}