// The alarms package's language layer — pure mappers, no DOM, no fetching.
//
// DISCIPLINE: the twin declares violations and events; this module only
// puts labels on them. It NEVER composes sentences the backend didn't
// send (the m4 `compose()` templates stay server-side — porting them here
// would be a second truth that drifts from the first). What arrives as
// data renders as data: kinds get human labels, fields render as
// `key: value` facts, unknown kinds/types fall back to the twin's OWN
// words rather than a made-up sentence.
//
// Timestamps: wall-clock string slicing, never Date parsing (the fmtClock
// rule) — the log's timestamps are the plant's wall clock, and re-basing
// them through the browser's timezone would misreport what the twin says.

import { t } from "../../i18n/index.ts";
import type { Violation } from "../../api/client.ts";
import type { EventRecord } from "../floor/log.ts";

/** m4 alarms' violation kinds — the TEMPLATES keys. Unknown kinds (the
 * backend grows) render their own name: honest, never a silent label. */
const KIND_LABEL_KEYS: Record<string, string> = {
  gate_failed: "alarms.kind.gate_failed",
  count_mismatch: "alarms.kind.count_mismatch",
  wip_age_exceeded: "alarms.kind.wip_age_exceeded",
  machine_down: "alarms.kind.machine_down",
  fold_rejection: "alarms.kind.fold_rejection",
};

/** The canonical log's event types — the m1 vocabulary. Same rule: the
 * 18 types the shipped log carries get plain-language labels; anything
 * else renders its own type name plus its payload facts. */
const EVENT_LABEL_KEYS: Record<string, string> = {
  emergency_stock_set: "alarms.p7.type.emergency_stock_set",
  order_placed: "alarms.p7.type.order_placed",
  invoice_issued: "alarms.p7.type.invoice_issued",
  po_placed: "alarms.p7.type.po_placed",
  delivery_arrived: "alarms.p7.type.delivery_arrived",
  delivery_verified: "alarms.p7.type.delivery_verified",
  ocr_completed: "alarms.p7.type.ocr_completed",
  three_way_match: "alarms.p7.type.three_way_match",
  entity_created: "alarms.p7.type.entity_created",
  telemetry_read: "alarms.p7.type.telemetry_read",
  count_checked: "alarms.p7.type.count_checked",
  inspection_recorded: "alarms.p7.type.inspection_recorded",
  entity_step_passed: "alarms.p7.type.entity_step_passed",
  entity_packed: "alarms.p7.type.entity_packed",
  order_shipped: "alarms.p7.type.order_shipped",
  payment_settled: "alarms.p7.type.payment_settled",
  cycle_closed: "alarms.p7.type.cycle_closed",
  finding_reported: "alarms.p7.type.finding_reported",
};

export function kindLabel(kind: string): string {
  const key = KIND_LABEL_KEYS[kind];
  return key !== undefined ? t(key) : kind;
}

/** "2026-12-28T14:01:35.322560+00:00" -> "14:01:35"; "…T06:00" -> "06:00".
 * The string's own frame, sliced — no timezone math, ever. No "T" or no
 * parseable clock -> null (the caller renders "—": honest, not zero). */
export function wallClock(iso: string): string | null {
  const i = iso.indexOf("T");
  if (i < 0) return null;
  const m = /^(\d{2}:\d{2})(?::(\d{2}))?/.exec(iso.slice(i + 1));
  if (m === null) return null;
  return m[2] !== undefined ? `${m[1]}:${m[2]}` : m[1];
}

/** The violation's own timestamp when the twin states one — fields first
 * (machine_down.as_of, fold_rejection.at), then the evidence stamp
 * (wip_age_exceeded). Most kinds state NO time: null, rendered "—". The
 * scan time is not a violation time, and inventing one is fabrication. */
export function violationTime(v: Violation): string | null {
  const fields = v.fields ?? {};
  const evidence = v.evidence ?? {};
  for (const cand of [fields["at"], fields["as_of"], evidence["as_of"]]) {
    if (typeof cand === "string" && cand !== "") return wallClock(cand);
  }
  return null;
}

function factValue(val: unknown): string {
  return typeof val === "object" && val !== null ? JSON.stringify(val) : String(val);
}

/** The violation's fields as `key: value · key: value` — the twin's own
 * vocabulary, verbatim. null/undefined fields are dropped (absent, not
 * hidden-as-blank); the row's title attribute carries the full text. */
export function fieldFacts(v: Violation): string {
  const parts: string[] = [];
  for (const [k, val] of Object.entries(v.fields ?? {})) {
    if (val === null || val === undefined) continue;
    parts.push(`${k}: ${factValue(val)}`);
  }
  return parts.join(" · ");
}

/** One event as a plain-language row (DESIGN §4 P7): the type's label, or
 * the type itself when the log carries a type this surface has never
 * seen, followed by the payload's facts. Every fact is data; the sentence
 * scaffolding is the only thing this module adds. */
export function eventPlain(ev: EventRecord): string {
  const key = EVENT_LABEL_KEYS[ev.type];
  const label = key !== undefined ? t(key) : ev.type;
  const facts: string[] = [];
  for (const [k, val] of Object.entries(ev.payload ?? {})) {
    if (val === null || val === undefined) continue;
    facts.push(`${k}: ${factValue(val)}`);
  }
  return facts.length > 0 ? `${label} — ${facts.join(" · ")}` : label;
}
