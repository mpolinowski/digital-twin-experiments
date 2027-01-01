// The ONE data path. Every byte the shell shows comes through here or it
// does not come at all. The bearer is the signed-in USER's session token
// (m8 T3): the browser holds it in the session store (src/session.ts,
// tab-scoped) and every /v1/ call carries it — the dev proxy passes it
// through untouched, production terminates auth at the edge (O3).
//
// A 401 OUTSIDE the auth family is a dead session: this module signs the
// user out by name, and main.ts's session listener swaps the login view
// onto the screen. Auth-family 401s ("no roster user", bad shape) are
// the login card's own business — they render the edge's detail verbatim
// and must never nuke the screen mid-typing.
//
// The client renders WHAT ARRIVES. Absent fields are absent in the UI,
// never back-filled, never guessed (RBAC at the edge decides visibility).

import { currentSession, signOut } from "../session.ts";

/** The bearer for this call — the signed-in user's session token, when
 * there is one. No session = no header: the edge answers 401 by name,
 * which is the honest story for "nobody is signed in". */
function authHeaders(): Record<string, string> {
  const session = currentSession();
  return session === null ? {} : { Authorization: `Bearer ${session.token}` };
}

/** The 401 hook (m8 T3). A session token that comes back dead OUTSIDE
 * the auth family (revoked at the edge, or the gateway restarted and
 * lost its memory) is not a per-request failure — the session is over.
 * Sign out by name; the login view takes the screen through main.ts's
 * listener. The auth family is exempt: its 401s are answers to the
 * login card, not a dead session. */
function noteAuthFailure(status: number, path: string): void {
  if (status === 401 && !path.startsWith("/v1/auth/")) {
    signOut();
  }
}

/** The refusal's own words: the edge's envelope ``detail`` when it gave
 * one, the raw body otherwise (a proxy error, a torn response — the
 * text is the honest detail), null for an empty body (the error speaks
 * in its status alone). ONE extraction for both transport paths: a GET
 * refusal's words matter exactly where a POST's do — the refusal screen
 * and the alarm tooltip render them verbatim. */
function refusalDetail(text: string): string | null {
  if (text === "") return null;
  try {
    const doc = JSON.parse(text) as { detail?: unknown };
    if (typeof doc.detail === "string" && doc.detail !== "") {
      return doc.detail;
    }
  } catch {
    // Not JSON — fall through to the raw text.
  }
  return text;
}

export async function getJson<T>(path: string): Promise<T> {
  const res = await fetch(path, {
    headers: { Accept: "application/json", ...authHeaders() },
  });
  const text = await res.text();
  if (!res.ok) {
    noteAuthFailure(res.status, path);
    throw new ApiError(res.status, path, "GET", refusalDetail(text));
  }
  return (text === "" ? undefined : JSON.parse(text)) as T;
}

/** The write path's transport (O4, widened by O7's writes and m8 T3's
 * auth family). Every write is refused at the edge before it gets
 * anywhere; on failure the edge's envelope carries a human-readable
 * ``detail`` — that is what renders, never swallowed, never rewritten. */
export async function postJson<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(path, {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      ...authHeaders(),
    },
    body: JSON.stringify(body),
  });
  const text = await res.text();
  if (!res.ok) {
    noteAuthFailure(res.status, path);
    throw new ApiError(res.status, path, "POST", refusalDetail(text));
  }
  return (text === "" ? undefined : JSON.parse(text)) as T;
}

export class ApiError extends Error {
  readonly status: number;
  readonly path: string;
  readonly method: string;
  /** The edge's own human-readable reason, when it gave one. */
  readonly detail: string | null;

  constructor(
    status: number,
    path: string,
    method = "GET",
    detail: string | null = null,
  ) {
    super(
      `${method} ${path} failed: HTTP ${status}` +
        (detail !== null ? ` — ${detail}` : ""),
    );
    this.name = "ApiError";
    this.status = status;
    this.path = path;
    this.method = method;
    this.detail = detail;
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

/** The material-fulfillment fold (m8 T4): boxes shipped at the gate ÷
 * boxes received, both counted from the canonical log. A union like
 * energy's — the UI can never read a ratio off a fold that had no
 * denominator. ``basis`` rides the available arm: the ratio is NOT a
 * 0..1 fulfillment rate (finished boxes and raw-material boxes are
 * different units), and the payload says so. */
export type FulfillmentFold =
  | {
      available: true;
      ratio: number;
      received: number;
      shipped: number;
      basis: string;
      first_at: string;
      last_at: string;
    }
  | { available: false; reason: string };

/** One bucketed point of the windowed throughput ramp. ``minutes`` is
 * the elapsed coordinate from the window's start — the fold owns the
 * timestamp arithmetic, the client draws geometry (T4: the web renders
 * what arrives, never re-derives a count or a clock). */
export interface ThroughputPoint {
  at: string;
  minutes: number;
  received: number;
  shipped: number;
}

/** One selector window's cumulative ramp: 24 h / 6 h / 1 h / 30 m /
 * 10 m / 1 m. Bucket counts are adaptive on the backend (every edge
 * lands on an exact minute); the last point is exactly ``end``. */
export interface ThroughputWindow {
  minutes: number;
  start: string;
  end: string;
  points: ThroughputPoint[];
}

/** The windowed-throughput fold (m8 T4): every selector window in ONE
 * payload — the client picks a window and draws it; it never refetches
 * or recomputes. */
export interface ThroughputFold {
  as_of: string;
  windows: ThroughputWindow[];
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
  /** Energy rides the payload even though the tile moved on (m8 T4):
   * the m4 sidecar and compute() consumers still read it. */
  energy: EnergyFold;
  fulfillment: FulfillmentFold;
  throughput: ThroughputFold;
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

/** One violation, as the twin's scan declares it (m4 alarms.scan + the
 * route's stable-id stamp — O4). Every field here is the backend's: the
 * surface renders them, it never invents a schema the backend didn't
 * promise. ``id`` is the handle the audit lane records decisions against. */
export interface Violation {
  /** Deterministic occurrence id, e.g. "gate_failed:PIN-001#1". */
  id: string;
  kind: string;
  subject: string;
  check: string;
  /** The twin's own severity vocabulary: high / medium / low. */
  severity: string;
  fields: Record<string, unknown>;
  evidence: Record<string, unknown>;
}

/** The alarms route: the scan's violations (empty on a clean shift — an
 * honest zero, never a hidden gap) with the evidence stamp. */
export interface AlarmsResponse {
  as_of: string | null;
  evidence: { as_of: string; events: number; log: string };
  violations: Violation[];
}

/** One audit-lane decision row (O4). Written ONLY by the gateway's narrow
 * write path — the twin never writes this lane, so ``origin`` is "ui"
 * (human) for every row today; the column exists because DESIGN §8's
 * auto-vs-human distinction is a first-class citizen of the lane. */
export interface AuditEntry {
  /** 1-based line in the sidecar — the lane's own address. */
  line: number;
  at: string;
  /** The token subject that decided (e.g. "ops"). */
  actor: string;
  action: string;
  target: { kind: string; id: string };
  origin: string;
}

/** The audit lane: decisions newest-last (the route sorts ASCENDING by
 * (at, target.id) and stamps ``line`` — surfaces invert for newest-first).
 * ``note`` is the route's honest reason when the lane file is absent. */
export interface AuditResponse {
  entries: AuditEntry[];
  truncated: boolean;
  limit: number;
  note?: string;
  evidence?: { as_of: string; events: number; log: string };
}

/** The grounded ask's answer (O5). Produced by the GATEWAY's own /v1/ask
 * surface — grounding from the twin, one local-model call, citations
 * validated against the real log BEFORE this shape reaches the UI.
 * ``ungrounded`` is the honest flag: no resolving citation survived
 * validation, and the surface must render the answer as such. */
export interface AskResponse {
  answer: string;
  /** Event ids that resolved against the real log, in citation order. */
  citations: string[];
  /** Ids the model cited that did NOT resolve — named, never laundered. */
  unknown_citations: string[];
  ungrounded: boolean;
  model: string;
  grounded_on: { events: number; findings: number };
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

// ---------------------------------------------------------------------------
// Devices (O7) — the device lane: discovery, placement, profiles, users.
// Types mirror the fold's output byte for byte; the client renders WHAT
// ARRIVES, absent lanes stay absent.
// ---------------------------------------------------------------------------

/** One readout a profile declares. ``alarm`` is the allowed range in
 * ThingBoard alarm-condition shape — data, not code; a device's own
 * config override replaces it. */
export interface ProfileReadout {
  metric: string;
  primitive: string;
  unit?: string;
  min?: number;
  max?: number;
  alarm?: { min?: number; max?: number; note?: string };
}

export interface DeviceProfile {
  id: string;
  name: string;
  readouts: ProfileReadout[];
  controls: unknown[];
  note?: string;
}

/** One metric of a discovered device after auto-binding. ``binding`` is
 * null for a metric no profile declares — named, never guessed.
 * ``inferred`` is the primitive the fold inferred from the birth's
 * declared datatype (Mike's 2026-12-29 ruling: the datatype rides the
 * discovery, nobody assigns a type by hand) — null for legacy births
 * that carried no datatype. */
export interface DiscoveredMetric {
  name: string;
  topic: string;
  binding: {
    profile: string;
    primitive?: string;
    unit?: string;
    min?: number;
    max?: number;
  } | null;
  inferred?: string | null;
}

export interface DiscoveredDevice {
  device_id: string;
  discovered_at: string | null;
  emitter: string;
  metrics: DiscoveredMetric[];
  /** Best match: most bound metrics; ties go to the earlier profile. */
  profile: string | null;
  /** Metric names that bound to nothing — named, not guessed. */
  unbound: string[];
  /** T5's template binding: the template_id the device's NBIRTH hint
   * claimed — validated at the bridge against the registry BEFORE the
   * device existed anywhere — or null: pre-T5 devices and hintless
   * births never claim a template (the honest absence, never a
   * guess). Identical fields in BOTH fold modes. */
  template_id: string | null;
  /** The lifecycle lane's verdict (m8 T2): "online" / "offline" from
   * the store's devices table, or "unknown" for a device no wire has
   * ever announced (a historical import — the store never guesses
   * "offline"). Identical fields in BOTH fold modes: the read-only
   * edge answers "unknown"/null/{} and says so by shape, never by a
   * missing field. */
  state: string;
  /** The latest reading's timestamp, or null when nothing was ever
   * observed — never back-filled. */
  last_seen: string | null;
  /** Latest reading per metric ({value, ts}) — a missing metric is
   * absent, never a zero (the store's latest-wins rule, folded). */
  readings: Record<string, LiveReading>;
}

/** One metric's latest reading — the value the store holds, stated
 * with the timestamp it was observed at. The value is a JSON scalar
 * (number / string / boolean): the wire says what it is, surfaces
 * render it through fmtReadingValue and never re-type it. */
export interface LiveReading {
  value: unknown;
  ts: string;
}

/** A placed device. ``placement_id`` is the ITEM's UUID — Mike's ruling
 * (2026-12-29): a floor item is a placement, not a device; the edge
 * mints it at place time and every move/config/remove names it.
 * ``device_id`` is what NBIRTH announced — it rides along for the
 * record's self-description. ``room`` is DERIVED from point containment
 * (never stored twice); ``readings`` joins the room's telemetry zone
 * against the profile's metric names — a missing reading is not a zero,
 * so its key is simply absent. ``version`` is the optimistic-concurrency
 * counter: the ``base_version`` the next write must carry. */
export interface PlacedDevice {
  placement_id: string;
  device_id: string;
  point: { x: number; y: number };
  profile_id: string | null;
  config: Record<string, unknown> | null;
  version: number;
  room: string | null;
  /** Whether ``point`` sits on the doc's snap raster — a hand-edited
   * point is FLAGGED, never silently corrected. */
  grid_aligned: boolean;
  /** The journal lines this item was folded from — the gate's
   * provenance (opentwins pattern), {line, action, version} in sidecar
   * order. ``line`` is null only for a write that bypassed the
   * journal's line-stamped reader (never in production): unknown,
   * stated as such, never guessed. A seed-only item is []. */
  inputs_used: { line: number | null; action: string; version: number }[];
  /** Each reading states ITS input the same way — the canonical log
   * line it was folded from. */
  readings: Record<
    string,
    { value: unknown; ts: string; inputs_used: { line: number }[] }
  >;
}

/** One user of the roster — level is the shell's offer, subject is the
 * gateway's real decision (O7 settles O3's subject-mapping question). */
export interface DeviceUser {
  username: string;
  level: string;
  subject: string;
}

/** The doc's honest reasons for anything missing — every lane that
 * stays empty says WHY, in words. ``users_unapplied``/``names_unapplied``
 * name the writes the fold could NOT apply (a rename of an absent user,
 * a clear of a never-named room) — stated, never applied blind. */
export interface DevicesNotes {
  writes: string;
  discovered: string;
  discovered_skipped?: number;
  users_unapplied?: string[];
  names_unapplied?: string[];
  sidecar_skipped?: Record<string, number>;
}

/** The /v1/devices doc — the device lane as a pure fold. ``levels``,
 * ``bindable_subjects`` and ``users_version`` are the users menu's
 * vocabulary: dropdowns fill from the wire, and the write body's
 * ``base_version`` comes from the doc, so the edge agrees on every
 * number. */
export interface DevicesResponse {
  devices: {
    discovered: DiscoveredDevice[];
    placed: PlacedDevice[];
    profiles: DeviceProfile[];
    users: DeviceUser[];
    notifications: { enabled: boolean; note?: string } | null;
    levels: string[];
    bindable_subjects: string[] | null;
    users_version: number;
    /** Display-name overrides (O7 #11) — the fold's own shape: rooms
     * keyed by room id, devices keyed by the ITEM's placement UUID. A
     * name is an OVERRIDE, never a rename: surfaces resolve
     * ``display_name ?? layout label ?? device id`` and never
     * re-derive anything else. Empty objects mean nothing is named. */
    names: { rooms: Record<string, string>; devices: Record<string, string> };
    /** The names doc's version — ONE counter over the whole doc (a
     * write on any room or device advances it). The write body's
     * ``base_version`` comes from here, so the edge agrees on every
     * number (same discipline as ``users_version``). */
    names_version: number;
    snap_grid_m: number;
    notes: DevicesNotes;
  };
}

// --- the live lane (m8 T2) — /v1/live's wire contract ---------------------------------
//
// The SSE lane's payload shapes. The gateway streams frames as
// ``event: <type>\ndata: <json>\n\n``; the FIRST frame is the snapshot
// (the hub's full state at subscribe time, atomically), then deltas in
// the hub's 7-event vocabulary. These types are the contract both ends
// are tested against — the bridge/hub emit them (milestone-8-app), the
// client (api/live.ts) consumes them, and nothing re-derives a field.
//
// Honesty rules the shapes carry: a gap is named with its window and
// NEVER back-filled; the transport's state says what the BRIDGE's link
// is doing and nothing about any device (connection is not
// observation); refusals do NOT ride the lane — they land in the
// store's lifecycle table (the audit record), separable from malformed
// wire garbage.

/** The bridge's link state — a first-class fact, three words only.
 * ``detail`` names the failure when there is one (the broker's own
 * words where the wire carries them), null otherwise. */
export interface LiveTransport {
  state: "connecting" | "connected" | "down";
  at: string;
  detail: string | null;
}

/** One device row in the snapshot — the hub's mirror of the store's
 * lifecycle verdict plus its latest readings. ``state`` is "online" /
 * "offline" / null (never observed live); the readings map is
 * latest-wins per metric, a missing metric simply absent. */
export interface LiveDeviceRow {
  device_id: string;
  state: string | null;
  last_seen: string | null;
  emitter: string | null;
  metrics: string[];
  readings: Record<string, LiveReading>;
}

/** One OPEN blind window — declared at the loss (transport down, or a
 * restart rescan), closed only at the device's next NBIRTH. ``from``
 * is null when the loss has no last observation to window from; the
 * window is named while it is open, accounted at rebirth, never
 * back-filled. */
export interface LiveGap {
  device_id: string;
  from: string | null;
  reason: string;
}

/** The snapshot frame's payload — the hub's full state at subscribe
 * time (and what a reconnecting client gets again). */
export interface LiveSnapshot {
  transport: LiveTransport;
  devices: LiveDeviceRow[];
  gaps: LiveGap[];
}

/** The device write body (O7) — the gateway's write:devices contract.
 * ``base_version`` is the optimistic-concurrency token: the version the
 * client last saw; a stale base is refused with 409 naming the current
 * one. ``placement_id`` is the ITEM's UUID (Mike's ruling, 2026-12-29):
 * move/config/remove NAME it; place never carries one — the edge mints
 * the item's identity and ignores anything a client invents. ``point``
 * rides place/move, ``config`` is required for config, ``profile_id``
 * is optional at place. */
export interface DeviceWriteBody {
  action: "place" | "move" | "remove" | "config";
  device_id: string;
  placement_id?: string;
  base_version: number;
  point?: { x: number; y: number };
  profile_id?: string;
  config?: Record<string, unknown>;
}

/** The user write body (O7) — the gateway's write:users contract.
 * ``base_version`` is the users doc's version (the doc's
 * ``users_version``); ``level``/``subject`` ride add, ``new_username``
 * rides rename. */
export interface UserWriteBody {
  action: "add" | "rename" | "remove";
  username: string;
  base_version: number;
  level?: string;
  subject?: string;
  new_username?: string;
}

/** The display-name write body (O7 #11) — the gateway's write:names
 * contract. ``set`` overrides a name; ``clear`` restores the fallback
 * (the layout's room label, or the device's announced id). A device is
 * named by its PLACEMENT UUID — the floor item's identity (Mike's
 * ruling): a name dies with its item, and two items announcing one
 * device carry two names. ``base_version`` is the names doc's version
 * (the doc's ``names_version`` — ONE counter over the whole doc); a
 * stale base is refused with 409 naming the current one. ``name``
 * rides set only and must be a non-empty string — an empty override is
 * no override at all. */
export interface NameWriteBody {
  action: "set" | "clear";
  target: { kind: "room" | "device"; id: string };
  name?: string;
  base_version: number;
}