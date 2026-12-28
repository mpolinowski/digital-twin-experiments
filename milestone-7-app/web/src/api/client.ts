// The ONE data path. Every byte the shell shows comes through here or it
// does not come at all. No token handling in the bundle: in dev the Vite
// proxy injects the bearer; in production the m6 gateway terminates auth
// at the edge (O3) and same-origin /v1/ calls just work.
//
// The client renders WHAT ARRIVES. Absent fields are absent in the UI,
// never back-filled, never guessed (RBAC at the edge decides visibility).

export async function getJson<T>(path: string): Promise<T> {
  const res = await fetch(path, { headers: { Accept: "application/json" } });
  if (!res.ok) {
    throw new ApiError(res.status, path);
  }
  return (await res.json()) as T;
}

export class ApiError extends Error {
  readonly status: number;
  readonly path: string;

  constructor(status: number, path: string) {
    super(`GET ${path} failed: HTTP ${status}`);
    this.name = "ApiError";
    this.status = status;
    this.path = path;
  }
}

// --- Shapes the O1 shell consumes (from the live /v1/ surface, verified
// --- with curl — not invented here; if the edge changes shape, these
// --- annotations drift and tsc says so).

export interface HealthResponse {
  status: string;
  events?: number;
  [k: string]: unknown;
}

export interface CycleOrderSummary {
  first_material_at: string | null;
  shipped_at: string | null;
  cycle_closed_at: string | null;
  production_minutes: number | null;
  order_minutes: number | null;
}

export interface OeeFold {
  availability: number | null;
  performance: number | null;
  quality: number | null;
  oee: number | null;
  /** Present when the fold couldn't compute (e.g. no production window). */
  reason?: string;
  detail?: unknown;
  per_center_availability?: unknown;
}

/** The fifth fold — the energy virtual meter (O1 scope change). A union,
 * not optional fields: the UI can never read a kWh off a fold that was
 * never configured. ``basis`` rides the available arm — the numbers are
 * MODELED (rated power × observed state), never a submeter's reading. */
export type EnergyFold =
  | {
      available: true;
      kwh: number;
      power_kw_now: number;
      peak_kw: number;
      cost_eur: number;
      tariff_eur_per_kwh: number;
      readings: number;
      first_at: string;
      last_at: string;
      basis: string;
    }
  | { available: false; reason: string };

export interface KpisResponse {
  as_of: string;
  cycle: { per_step: unknown; order: CycleOrderSummary };
  wip: {
    as_of: string;
    count: number;
    oldest: { entity_id: string; age_minutes: number } | null;
    entities: unknown[];
  };
  gates: {
    per_step: unknown;
    overall: { passed: number; total: number; rate: number };
  };
  oee: OeeFold;
  energy: EnergyFold;
  events: number;
}

export interface HierarchyNode {
  id: string;
  level?: string;
  name?: string;
  parent?: string | null;
}

/** The perception health doc (O1 scope change: /v1/perception-health).
 * Shapes mirror the twin's health.health_doc + the API's schema stamp —
 * verified against the live route, not invented here. */
export interface SchemaStamp {
  tag_field: string;
  tags: Record<string, number>;
  untagged: number;
  /** True when some records predate the versioning seam — visible,
   * never hidden. */
  stale: boolean;
}

export interface PerceptionSource {
  /** The doc's own vocabulary, verbatim: online, camera_offline,
   * broker_down, torn, unknown. The shell renders it as-is — health's
   * taxonomy is the twin's to define. */
  state: string;
  reason: string | null;
  last_seen_at: string | null;
  silent_for_s: number | null;
  last_seq: number | null;
  wire_events: number;
  lifecycle_events: number;
  births: number;
  gaps: unknown[];
  open_gaps: number;
  log_torn: boolean;
}

export interface PerceptionHealthResponse {
  t: number;
  silence_threshold_s: number;
  torn_tail: boolean;
  sources: Record<string, PerceptionSource>;
  summary: Record<string, number>;
  log: string;
  /** Line numbers the reader could not parse — the doc names its dirt
   * instead of dying on it (1-based, as read). */
  corrupt_lines: number[];
  schema: SchemaStamp;
}

/** The panel's load result: the doc, or the honest gap. The route's 503
 * ("unknown is not healthy") is a STATE to render, not a dead shell — so
 * this load never rejects; the panel shows what the twin declined to say. */
export type PerceptionLoad =
  | { ok: true; doc: PerceptionHealthResponse }
  | { ok: false; status: number | null; detail: string };

/** The lineage route (m1 genealogy): one tree per lot ROOT (box_in /
 * box_out), children = pineapples -> cans. Verified against the live
 * route — every node carries order_id, so a tree can be filtered by
 * order without a second fetch. */
export interface LineageNode {
  entity_id: string;
  kind: string;
  order_id: string;
  step: string;
  created_line: number;
  ended: boolean;
  children: LineageNode[];
}

export interface LineageResponse {
  evidence: { as_of: string; events: number; log: string };
  roots: string[];
  trees: LineageNode[];
}

/** The alarms route: currently-empty violations list on a clean shift.
 * The shape is loose ON PURPOSE — the twin declares violations, and the
 * surface renders the fields that arrive rather than inventing a schema
 * the backend never promised. */
export interface AlarmsResponse {
  as_of: string;
  evidence: { as_of: string; events: number; log: string };
  violations: Array<Record<string, unknown>>;
}

export interface HierarchyResponse {
  levels: string[] | null;
  root_level: string | null;
  nodes: HierarchyNode[] | null;
  placements: Record<string, unknown> | null;
  boundary_steps: unknown;
  step_center_map: unknown;
  flow_kinds: string[];
  hierarchy_version: string | number | null;
  registry_version: string | number | null;
}