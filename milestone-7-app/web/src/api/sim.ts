// The sim-lane data path (O6) — the /v1/sim adapter. One route, one
// payload: the scenario menu (reports embedded whole, so the what-if
// pop-up renders without a second round trip) and BOTH deviation folds.
//
// The types mirror what the gateway serves — read-only m5 artifacts,
// folded no math of its own at the edge. Fields the artifacts may not
// carry are typed nullable and rendered named-or-absent, never
// back-filled (the client.ts rule: absent is absent in the UI).
//
// This adapter never retries and never swallows: a 403 (the edge's
// read:sim denial) or a 503 (--sim-root not configured) is a state the
// caller renders BY NAME — the envelope's detail is the edge's own
// sentence, not ours to rewrite.

import { getJson } from "./client.ts";

// --- the deviation fold (m5's deviation-report.json, both lanes) --------

/** One deviation finding — m5's Finding dataclass, served verbatim.
 * Findings cite the events they derive from; a human decides what they
 * mean (the fold's own stance). Currently both served folds are clean
 * (findings [], deltas {}); the renderer still names whatever arrives. */
export interface DeviationFinding {
  deviation_id?: string;
  lane?: string;
  /** dwell_deviation | ts_regression | count_drift — the fold's own
   * vocabulary; rendered as data, never translated here. */
  kind?: string;
  /** warn = act on it; info = watch it. */
  severity?: string;
  at?: string;
  subject?: string;
  expected?: number | null;
  actual?: number | null;
  delta?: number | null;
  detail?: string;
  evidence?: string[];
}

export interface DeviationReport {
  lane: string;
  /** Cumulative minutes per contract boundary (BASE_TIME epoch — the
   * process clock both logs start on). Plan = the contract schedule;
   * actuals = the log's own completion minutes. */
  plan: Record<string, number>;
  actuals_min: Record<string, number>;
  deltas_min: Record<string, number>;
  findings: DeviationFinding[];
  plan_source?: string;
  scanned_log?: string;
  log_sha256?: string;
  stance?: string;
}

// --- the what-if scenario report (m5's report.json, embedded whole) -----

export interface ScenarioFault {
  station: string;
  /** The injectable anomaly's own vocabulary (e.g. "slow"). */
  mode: string;
  factor: number;
  start_min: number;
  end_min: number;
}

export interface ScenarioCitation {
  event_id: string;
  type?: string;
  shows?: string;
}

export interface ScenarioSummary {
  events_logged?: number;
  cycle_closed_at?: string;
  exceptions?: Record<string, unknown>;
  by_type?: Record<string, number>;
  stations?: Record<
    string,
    {
      units_processed?: number;
      max_queue?: number;
      first_complete?: number;
      last_complete?: number;
    }
  >;
}

export interface WhatIfReport {
  scenario: string;
  label?: string;
  question?: string;
  /** The AMS problem taxonomy's own word (e.g. "micro_planning") — the
   * table's Group column; data, never a locale key. */
  ams_problem_type?: string;
  seed?: number;
  log?: string;
  stance?: string;
  order?: Record<string, number>;
  faults: ScenarioFault[];
  citations: ScenarioCitation[];
  summary?: ScenarioSummary;
}

// --- the /v1/sim payload ------------------------------------------------

export interface SimScenario {
  slug: string;
  label: string | null;
  question: string | null;
  ams_problem_type: string | null;
  /** Event census count from the report's summary.by_type; null when
   * the report carries no census — named, never guessed. */
  events: number | null;
  /** The report.json served whole (the gateway embeds it). */
  report: WhatIfReport;
}

export interface SimIndex {
  lane: string;
  sim_root: string;
  scenarios: SimScenario[];
  /** Scenario directories the scan refused (half-written runs, unreadable
   * reports) — NAMED by the gateway, rendered as named gaps here. */
  skipped: string[];
  /** Both deviation folds; null = the artifact is missing or unreadable,
   * and deviation_notes says which, in the edge's own words. */
  deviation: {
    physical: DeviationReport | null;
    simulation: DeviationReport | null;
  };
  deviation_notes: Record<string, string>;
  note?: string;
}

/** The deviation key the /v1/sim payload uses per UI lane. The wire
 * param is lane=sim; the artifact key is "simulation" — the mapping
 * lives HERE, once, so no package re-derives it. */
export function deviationKeyForLane(lane: "physical" | "sim"): "physical" | "simulation" {
  return lane === "sim" ? "simulation" : "physical";
}

export async function fetchSimIndex(): Promise<SimIndex> {
  return getJson<SimIndex>("/v1/sim");
}