// N4 panels — pure derivations over the canonical log, mirroring
// milestone-1-app's viewer.replay() fold (orders / escalations / gates /
// throughput / telemetry) and findings_markdown() merge, minus Rerun.
//
// Same contract as position.ts: every panel is a pure function of
// (events, tMs) — scrub-safe by construction, no DOM, no Babylon, no
// shared state. Folding "as of t" means the panels scrub honestly:
// scrub back before a resolution and the finding is open again, because
// the log says so at that minute.
//
// One deliberate difference from milestone-1's static panels: the
// watchdog sidecar (findings.jsonl) carries no timestamp, so it merges
// as a whole-log fact. Resolution status, though, comes ONLY from
// finding_resolved events as of t — enforced, not just claimed: the
// sidecar's static status field is ignored by the fold, so a stray
// "resolved" in there can never bypass the time gate and show a finding
// resolved at t=0. The log outranks the sidecar, at every cursor
// position, by construction.

import type { EventRecord } from "./log.ts";
import { parseAtMs } from "./position.ts";

// --- orders -------------------------------------------------------------------

export type OrderStatus = "placed" | "shipped" | "closed";

export type OrderRow = {
  order_id: string;
  customer: string;
  product: string;
  qty_cans: number;
  qty_boxes: number;
  status: OrderStatus;
  placed_at: number;
  shipped_at: number | null;
  closed_at: number | null;
};

// order_placed -> "placed"; order_shipped -> "shipped" + shipped_at;
// cycle_closed -> "closed" + closed_at (milestone-1 viewer.replay).
//
// Two passes, not one: a lifecycle event can sit in the log BEFORE its
// parent row (a backdated injection — position.ts sorts around the same
// hazard and has a test for it), and a single pass would silently drop
// the child, leaving the order stuck one state too early forever. Pass 1
// creates every parent visible at t; pass 2 applies every transition
// visible at t. A transition whose parent is absent AT t stays absent —
// that is scrub honesty (the row does not exist yet at that minute),
// not a dropped event.
export function ordersAt(events: EventRecord[], tMs: number): OrderRow[] {
  const orders = new Map<string, OrderRow>();
  for (const ev of events) {
    if (ev.type !== "order_placed") continue;
    const at = parseAtMs(ev.at);
    if (at > tMs) continue;
    const p = ev.payload as Record<string, unknown>;
    orders.set(p["order_id"] as string, {
      order_id: p["order_id"] as string,
      customer: (p["customer"] as string) ?? "?",
      product: (p["product"] as string) ?? "?",
      qty_cans: (p["qty_cans"] as number) ?? 0,
      qty_boxes: (p["qty_boxes"] as number) ?? 0,
      status: "placed",
      placed_at: at,
      shipped_at: null,
      closed_at: null,
    });
  }
  for (const ev of events) {
    if (ev.type !== "order_shipped" && ev.type !== "cycle_closed") continue;
    const at = parseAtMs(ev.at);
    if (at > tMs) continue;
    const p = ev.payload as Record<string, unknown>;
    const o = orders.get(p["order_id"] as string);
    if (!o) continue; // parent not visible at t yet — correct, not lost
    if (ev.type === "order_shipped") {
      o.status = "shipped";
      o.shipped_at = p["shipped_at"] !== undefined ? parseAtMs(p["shipped_at"] as string) : at;
    } else {
      o.status = "closed";
      o.closed_at = at;
    }
  }
  return [...orders.values()].sort((a, b) => a.order_id.localeCompare(b.order_id));
}

// --- throughput -----------------------------------------------------------------

// Cumulative entity_step_passed counts per step, as of t. Never resets —
// milestone-1 M4 asserted cut climbs 1..24 over a clean cycle.
export function throughputAt(events: EventRecord[], tMs: number): Record<string, number> {
  const counts: Record<string, number> = {};
  for (const ev of events) {
    if (ev.type !== "entity_step_passed") continue;
    if (parseAtMs(ev.at) > tMs) continue;
    const step = (ev.payload as Record<string, unknown>)["step"] as string;
    counts[step] = (counts[step] ?? 0) + 1;
  }
  return counts;
}

// --- quality gates ----------------------------------------------------------------

export type GateCounts = { pass: number; conditional: number; fail: number };

export type NonPassGate = {
  entity_id: string;
  step: string;
  gate: string;
  score_total: unknown;
  reasons: unknown[];
};

export type GateSummary = { counts: GateCounts; non_pass: NonPassGate[] };

// inspection_recorded -> counts + the non-pass list (milestone-1
// viewer.replay). Only pass/conditional/fail are counted; anything else
// is ignored, same as the Python fold.
export function gatesAt(events: EventRecord[], tMs: number): GateSummary {
  const summary: GateSummary = {
    counts: { pass: 0, conditional: 0, fail: 0 },
    non_pass: [],
  };
  for (const ev of events) {
    if (ev.type !== "inspection_recorded") continue;
    if (parseAtMs(ev.at) > tMs) continue;
    const p = ev.payload as Record<string, unknown>;
    const gate = (p["gate"] as string) ?? "?";
    if (gate === "pass" || gate === "conditional" || gate === "fail") {
      summary.counts[gate] += 1;
    }
    if (gate !== "pass") {
      summary.non_pass.push({
        entity_id: (p["entity_id"] as string) ?? "?",
        step: (p["step"] as string) ?? "?",
        gate,
        score_total: p["score_total"] ?? "?",
        reasons: (p["reasons"] as unknown[]) ?? [],
      });
    }
  }
  return summary;
}

// --- escalations --------------------------------------------------------------------

export type EscalationRow = {
  escalation_id: string;
  severity: string;
  entity_id: string | null;
  step: string | null;
  detail: string | null;
  opened_at: number;
  resolved_at: number | null;
  resolved_by: string | null;
  resolution: string | null;
};

// escalation_opened -> row; escalation_resolved -> resolved_at/by/resolution
// (milestone-1 viewer.replay). Two passes for the same reason as ordersAt:
// a resolution listed before its opening event in the log must not be
// silently dropped (REVIEW.md — the backdating hazard position.ts sorts
// around); the resolution lands on the row as soon as the row exists at t.
export function escalationsAt(events: EventRecord[], tMs: number): EscalationRow[] {
  const escalations = new Map<string, EscalationRow>();
  for (const ev of events) {
    if (ev.type !== "escalation_opened") continue;
    const at = parseAtMs(ev.at);
    if (at > tMs) continue;
    const p = ev.payload as Record<string, unknown>;
    escalations.set(p["escalation_id"] as string, {
      escalation_id: p["escalation_id"] as string,
      severity: (p["severity"] as string) ?? "?",
      entity_id: (p["entity_id"] as string) ?? null,
      step: (p["step"] as string) ?? null,
      detail: (p["detail"] as string) ?? null,
      opened_at: p["opened_at"] !== undefined ? parseAtMs(p["opened_at"] as string) : at,
      resolved_at: null,
      resolved_by: null,
      resolution: null,
    });
  }
  for (const ev of events) {
    if (ev.type !== "escalation_resolved") continue;
    const at = parseAtMs(ev.at);
    if (at > tMs) continue;
    const p = ev.payload as Record<string, unknown>;
    const e = escalations.get(p["escalation_id"] as string);
    if (!e) continue; // opened after t (or never) — correct, not lost
    e.resolved_at = p["resolved_at"] !== undefined ? parseAtMs(p["resolved_at"] as string) : at;
    e.resolved_by = (p["resolved_by"] as string) ?? null;
    e.resolution = (p["resolution"] as string) ?? null;
  }
  return [...escalations.values()].sort((a, b) =>
    a.escalation_id.localeCompare(b.escalation_id),
  );
}

// --- findings -------------------------------------------------------------------------

// The watchdog sidecar (findings.jsonl): append-only, written by the
// watchdog and by report_finding. No timestamp — a whole-log fact.
export type SidecarFinding = {
  finding_id: string;
  source?: string;
  sentence?: string;
  evidence?: Record<string, unknown>;
  reported_at?: string;
  status?: string;
};

export type FindingRow = {
  finding_id: string;
  source: string;
  sentence: string;
  evidence: Record<string, unknown>;
  check: string;
  status: "open" | "resolved";
  resolved_at?: number;
  resolved_by?: string | null;
  resolution?: string | null;
};

// Full-log findings merge (milestone-1 findings_markdown semantics, made
// scrub-driven): process findings come from finding_reported events;
// watchdog findings from the sidecar; a finding_resolved event resolves
// either — the log outranks the sidecar's status field, which only
// records the agent's writes.
export function findingsAt(
  events: EventRecord[],
  sidecar: SidecarFinding[],
  tMs: number,
): FindingRow[] {
  const merged = new Map<string, FindingRow>();
  for (const ev of events) {
    if (ev.type !== "finding_reported") continue;
    if (parseAtMs(ev.at) > tMs) continue;
    const p = ev.payload as Record<string, unknown>;
    const evidence = (p["evidence"] as Record<string, unknown>) ?? {};
    merged.set(p["finding_id"] as string, {
      finding_id: p["finding_id"] as string,
      source: (p["source"] as string) ?? "process",
      sentence: (p["sentence"] as string) ?? "",
      evidence,
      check: checkOf(evidence),
      status: "open",
    });
  }
  // Sidecar rows overwrite same-id process rows (M1 merge order) and
  // enter as "open" ONLY: the sidecar carries no timestamp, so honoring
  // a static "resolved" here would show the finding resolved at every
  // cursor position — t=0 included — which is exactly the time-gate
  // bypass REVIEW.md flagged. Resolutions live in the log (the store's
  // own sync_findings says the same: event-backed state wins over the
  // append-only sidecar's status), and the loop below applies them with
  // the gate. The sidecar's status field stays in the type because the
  // data carries it — the fold just refuses to obey it.
  for (const f of sidecar) {
    const evidence = f.evidence ?? {};
    merged.set(f.finding_id, {
      finding_id: f.finding_id,
      source: f.source ?? "watchdog",
      sentence: f.sentence ?? "",
      evidence,
      check: checkOf(evidence),
      status: "open",
    });
  }
  for (const ev of events) {
    if (ev.type !== "finding_resolved") continue;
    if (parseAtMs(ev.at) > tMs) continue;
    const p = ev.payload as Record<string, unknown>;
    const row = merged.get(p["finding_id"] as string);
    if (row) {
      row.status = "resolved";
      row.resolved_at = parseAtMs(ev.at);
      row.resolved_by = (p["resolved_by"] as string) ?? null;
      row.resolution = (p["resolution"] as string) ?? null;
    }
  }
  return [...merged.values()].sort((a, b) =>
    a.finding_id.localeCompare(b.finding_id),
  );
}

function checkOf(evidence: Record<string, unknown>): string {
  const check = evidence["check"] ?? evidence["reason"];
  return typeof check === "string" && check.length > 0 ? check : "-";
}

// --- telemetry ------------------------------------------------------------------------

export type TelemetryPoint = { at: number; value: number };

export type TelemetrySeries = {
  zone: string;
  metric: string;
  points: TelemetryPoint[];
  latest: number | null;
};

// telemetry_read -> per (zone, metric) series as of t. The cold-store
// panel consumes the temp_c series; the band check (COLD_CHAIN_MIN_C /
// COLD_CHAIN_MAX_C) lives in quality.py, surfaced here as plain numbers.
export function telemetryAt(
  events: EventRecord[],
  tMs: number,
  zone?: string,
  metric?: string,
): TelemetrySeries[] {
  const series = new Map<string, TelemetrySeries>();
  for (const ev of events) {
    if (ev.type !== "telemetry_read") continue;
    const at = parseAtMs(ev.at);
    if (at > tMs) continue;
    const p = ev.payload as Record<string, unknown>;
    const z = (p["zone"] as string) ?? "?";
    const m = (p["metric"] as string) ?? "?";
    if (zone !== undefined && z !== zone) continue;
    if (metric !== undefined && m !== metric) continue;
    const key = `${z}/${m}`;
    let s = series.get(key);
    if (!s) {
      s = { zone: z, metric: m, points: [], latest: null };
      series.set(key, s);
    }
    s.points.push({ at, value: p["value"] as number });
    s.latest = p["value"] as number;
  }
  return [...series.values()].sort((a, b) =>
    a.zone === b.zone ? a.metric.localeCompare(b.metric) : a.zone.localeCompare(b.zone),
  );
}

// --- station temperature (P2 pill row) --------------------------------------------

export type StationTemp = {
  roomId: string;
  label: string;
  /** null = the twin's log carries no series for this station — honest empty. */
  latest: number | null;
};

// Per-station temperature for the P2 pill row (O2 flag #1 — Mike's
// 2026-12-30 ruling (a): honest-empty from existing routes, no new data).
//
// The frozen log carries NO per-station temperature: telemetry_read exists
// for cold_store/temp_c only (verified against the canonical log,
// b828439a…, 263 lines). So every room folds through the SAME telemetry
// fold and comes back null except cold_store — the UI renders "—" for
// null, never an invented number. The fold decides: when station
// telemetry streams in, the pills light up with no UI change.
//
// Rooms come from the layout contract (/v1/layout) — data, never invented
// here. Structurally typed so panels.ts stays free of the layout import
// (same separation position.ts keeps from the DOM layer).
export function stationTemps(
  rooms: readonly { id: string; label: string }[],
  events: EventRecord[],
  tMs: number,
): StationTemp[] {
  return rooms.map((room) => {
    const series = telemetryAt(events, tMs, room.id, "temp_c");
    return {
      roomId: room.id,
      label: room.label,
      latest: series[0]?.latest ?? null,
    };
  });
}
