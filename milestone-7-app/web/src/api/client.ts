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
  constructor(
    public readonly status: number,
    public readonly path: string,
  ) {
    super(`GET ${path} failed: HTTP ${status}`);
    this.name = "ApiError";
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
  events: number;
}

export interface HierarchyNode {
  id: string;
  level?: string;
  name?: string;
  parent?: string | null;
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