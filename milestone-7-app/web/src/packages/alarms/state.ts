// The alarms package's state (O4) — the poll loop and the PURE selectors
// every surface reads. One module-level state, one writer (the poll), many
// honest readers (bell, P9, P5, the Logs popup).
//
// POLL HYGIENE — the floor's rules, lifted (floor/index.ts):
//   - POLL_MS = 2000, in-flight guard (a slow server must not stack polls)
//   - STALE_AFTER = 3 consecutive failures -> status "error" (fail-closed:
//     the bell says UNKNOWN, never a confident 0)
//   - 1–2 failures keep the last good data silently; recovery is automatic
//
// WHAT THIS STORE IS NOT: it is not the replay store. The floor's events
// fold is the log's projection; this is the twin's LIVE scan (/v1/alarms)
// plus the audit lane (/v1/audit) — two routes, one poll, no second truth.
//
// PURE SELECTORS (testable without a DOM): decisionIndex, lifecycleOf,
// bellState, p9Visible, p5Groups, auditNewestFirst. The route's contracts
// are pinned here, once: violations arrive FIRING only (a resolved
// violation that stops firing leaves the scan — its decision stays in the
// audit lane, which is why "Resolved" rows can vanish from P9 but never
// from Logs). The audit lane arrives ASCENDING (the route sorts it); every
// surface inverts.

import { getJson, postJson, ApiError } from "../../api/client.ts";
import type {
  AlarmsResponse,
  AuditEntry,
  AuditResponse,
  Violation,
} from "../../api/client.ts";
import { SEVERITY_RANK, type BellState } from "../../registry/registry.ts";
import { isSim, onLaneChange } from "../../lane.ts";

const POLL_MS = 2000;
const STALE_AFTER = 3; // consecutive failed polls before the error state (m2)

export type AlarmStatus = "booting" | "ok" | "error";

export interface AlarmsState {
  status: AlarmStatus;
  /** The twin's firing violations (the scan's whole truth, empty = clean). */
  violations: Violation[];
  /** The audit lane in ROUTE order — ascending by (at, target.id). */
  audit: AuditEntry[];
  /** The route's honest reason when the lane file is absent. */
  auditNote: string | null;
  auditTruncated: boolean;
  /** Wall-ms of the last successful poll (null until the first one). */
  lastOkAt: number | null;
  /** The last failure's reason — rendered verbatim, never swallowed. */
  errorDetail: string | null;
  failures: number;
  /** True while the surface renders the SIM lane (O6). The alarms + audit
   * lanes are physical-only — the gateway serves them by name on the
   * physical lane alone — so the poll PAUSES on a named gap instead of
   * polling into a 400 (a correct refusal is not a failure), and the bell
   * goes QUIET (null), not error: the sim lane works, it just has no
   * alarm surface. The panels name the gap; nothing here pretends. */
  simGap: boolean;
}

const state: AlarmsState = {
  status: "booting",
  violations: [],
  audit: [],
  auditNote: null,
  auditTruncated: false,
  lastOkAt: null,
  errorDetail: null,
  failures: 0,
  simGap: false,
};

let pollInFlight = false;
let pollStarted = false;
const listeners = new Set<() => void>();

export function alarmsSnapshot(): Readonly<AlarmsState> {
  return state;
}

/** Subscribe to state changes (poll results, write results). The shell's
 * watch() hook and the P9 opener ride this — the store never reaches into
 * the DOM itself. */
export function onAlarmsChange(fn: () => void): () => void {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

function notify(): void {
  for (const fn of listeners) fn();
}

async function poll(): Promise<void> {
  if (pollInFlight) return; // a slow server must not stack polls
  if (isSim()) return; // named pause — the lane subscription owns the gap
  pollInFlight = true;
  try {
    const [alarms, audit] = await Promise.all([
      getJson<AlarmsResponse>("/v1/alarms"),
      getJson<AuditResponse>("/v1/audit"),
    ]);
    state.violations = alarms.violations;
    state.audit = audit.entries;
    state.auditNote = audit.note ?? null;
    state.auditTruncated = audit.truncated;
    state.status = "ok";
    state.lastOkAt = Date.now();
    state.errorDetail = null;
    state.failures = 0;
  } catch (err) {
    state.failures += 1;
    if (state.failures >= STALE_AFTER) {
      // Unknown is not healthy: the surfaces say the scan is unreachable
      // instead of showing a stale board as if it were live. The last good
      // data stays in place (the floor's stale rule) but flagged.
      state.status = "error";
      state.errorDetail = err instanceof ApiError ? err.message : String(err);
    }
    // 1–2 failures: keep the last good data quietly (m2's grace window).
  } finally {
    pollInFlight = false;
    notify();
  }
}

/** Start the poll loop — ONCE per app lifetime (main.ts calls this through
 * alarmsPackage(); the registry has no boot hook, so the call IS the boot,
 * the same discipline the floor package follows). */
export function startAlarmsPolling(): void {
  if (pollStarted) return;
  pollStarted = true;
  void poll();
  window.setInterval(() => void poll(), POLL_MS);
  // Lane switch (O6): the alarms + audit lanes are physical-only. On the
  // sim lane the poll PAUSES on the named gap (the gateway would refuse
  // both routes by name — a 400 storm would stamp "error" on a lane that
  // is working exactly as designed); back on the physical lane the scan
  // resumes immediately. The bell rides the same state (bellState reads
  // simGap): quiet on the sim lane, never a confident 0 and never a
  // false alarm.
  onLaneChange(() => {
    state.simGap = isSim();
    notify();
    if (!isSim()) void poll();
  });
}

/** The manual refresh path (the Logs surface's ↻): one poll, now. The
 * in-flight guard means a click during a poll is a no-op, never a stampede. */
export async function refreshAlarms(): Promise<void> {
  await poll();
}

// --- the write path (O4's write, O5's approval) ------------------------------------

/** The action vocabulary the edge accepts (gateway DECISION_ACTIONS):
 * ack/resolve on violations (O4), approve on recommendations (O5 — the
 * advisory approval that lands in the audit lane). */
export type DecisionAction = "ack" | "resolve" | "approve";

/** The target kinds the edge accepts (gateway DECISION_TARGET_KINDS).
 * The UI offers violation + recommendation; "finding" exists at the
 * edge but no surface writes it yet. */
export type DecisionTargetKind = "violation" | "finding" | "recommendation";

/** Ack, resolve or approve through the gateway's narrow decision
 * endpoint — the app's only POST. On success the store refetches both
 * routes so the bell, the scan and the lane are all fresh before the
 * caller re-renders. The edge validates action + target + body; a
 * refusal (400/403) throws ApiError with the edge's own detail — the
 * opener renders it. */
export async function decide(
  action: DecisionAction,
  target: { kind: DecisionTargetKind; id: string },
): Promise<void> {
  await postJson<unknown>("/v1/alarms/decisions", {
    action,
    target: { kind: target.kind, id: target.id },
  });
  await poll();
}

// --- pure selectors -------------------------------------------------------------

export type Lifecycle = "new" | "acked" | "resolved";

/** target id -> the LATEST decision row for it. The route's order is
 * ascending, so a later row supersedes an earlier one (ack then resolve).
 * Rows for targets that never fired are kept: the lane is the record of
 * decisions, not of the current scan. */
export function decisionIndex(
  entries: readonly AuditEntry[],
): Map<string, AuditEntry> {
  const idx = new Map<string, AuditEntry>();
  for (const e of entries) idx.set(e.target.id, e);
  return idx;
}

/** A firing violation's lifecycle: New (no decision), Acked (acked, still
 * firing — a human owns it now), Resolved (a resolve row exists; the scan
 * may or may not still fire it — the twin takes no orders). The edge pins
 * the action vocabulary to ack|resolve; an anomalous action renders as its
 * own raw word on the Logs surface rather than being force-fit here. */
export function lifecycleOf(
  id: string,
  idx: Map<string, AuditEntry>,
): Lifecycle {
  const d = idx.get(id);
  if (d === undefined) return "new";
  return d.action === "resolve" ? "resolved" : "acked";
}

/** The worst severity among a set of violations — the twin's own words,
 * ranked by the registry's SEVERITY_RANK. Empty set = null (quiet). */
export function worstSeverity(
  violations: readonly Violation[],
): BellState["worst"] {
  let worst: BellState["worst"] = null;
  let rank = 0;
  for (const v of violations) {
    const r = SEVERITY_RANK[v.severity as "high" | "medium" | "low"] ?? 0;
    if (r > rank) {
      rank = r;
      worst = v.severity as BellState["worst"];
    }
  }
  return worst;
}

/** The bell's voice: UNACKNOWLEDGED firing violations (no decision row).
 * Acking moves a row out of the count — the badge → modal → ack → badge
 * path of DESIGN §11. Booting = nothing to say yet (null); error = the
 * fail-closed state (count 0 is a LIE when the scan is unreachable), and
 * the edge's words ride along in ``detail`` — the disabled bell's tooltip
 * is where the refusal lives now. */
export function bellState(): BellState | null {
  const st = alarmsSnapshot();
  // The sim lane has no alarm surface (O6) — quiet, not error, not a
  // confident 0. The P9/Logs panels name the gap; the bell says nothing.
  if (st.simGap) return null;
  if (st.status === "booting") return null;
  if (st.status === "error")
    return { count: 0, worst: null, error: true, detail: st.errorDetail };
  const idx = decisionIndex(st.audit);
  const fresh = st.violations.filter(
    (v) => lifecycleOf(v.id, idx) === "new",
  );
  return { count: fresh.length, worst: worstSeverity(fresh), error: false, detail: null };
}

// --- P9 (the notifications modal) ------------------------------------------------

export type P9Tab = "active" | "new" | "all";

export interface P9Filter {
  tab: P9Tab;
  /** Severity word to show, or null = all. */
  severity: string | null;
  /** Subject ("process") to show, or null = all. */
  subject: string | null;
}

export interface P9Row {
  v: Violation;
  lifecycle: Lifecycle;
}

/** The modal's visible rows, filtered PURELY by tab + severity + subject.
 * (The search box matches rendered text — kind labels included — so its
 * predicate lives with the opener, where the labels are resolved.)
 *   active = firing AND unresolved (New + Acked) — the default tab
 *   new    = firing AND no decision row
 *   all    = every firing violation, decided or not */
export function p9Visible(
  st: Readonly<AlarmsState>,
  f: P9Filter,
): P9Row[] {
  const idx = decisionIndex(st.audit);
  const rows: P9Row[] = [];
  for (const v of st.violations) {
    const lifecycle = lifecycleOf(v.id, idx);
    if (f.tab === "active" && lifecycle === "resolved") continue;
    if (f.tab === "new" && lifecycle !== "new") continue;
    if (f.severity !== null && v.severity !== f.severity) continue;
    if (f.subject !== null && v.subject !== f.subject) continue;
    rows.push({ v, lifecycle });
  }
  return rows;
}

// --- P5 (the maintenance pop-up) ---------------------------------------------------

export interface P5Group {
  severity: "high" | "medium" | "low";
  violations: Violation[];
}

/** Firing violations grouped by severity into the urgency taxonomy
 * (DESIGN §4 P5): Now = high, Soon = medium, Planned = low. ALL THREE
 * groups always exist (the taxonomy is visible even when a group is
 * empty — a missing "Now" section would hide that there is nothing now).
 * Findings are NOT here: they are advisory rows the opener appends from
 * the replay store, never folded into the urgency groups. */
export function p5Groups(st: Readonly<AlarmsState>): P5Group[] {
  const order: Array<"high" | "medium" | "low"> = ["high", "medium", "low"];
  return order.map((severity) => ({
    severity,
    violations: st.violations.filter((v) => v.severity === severity),
  }));
}

// --- the Logs surface (the audit lane) ----------------------------------------------

/** The lane, newest-first — the route sorts ASCENDING (it stamps `line`),
 * every surface presents the newest decision on top. A stable reverse:
 * rows sharing `at` keep their route order, flipped. */
export function auditNewestFirst(
  entries: readonly AuditEntry[],
): AuditEntry[] {
  return [...entries].reverse();
}