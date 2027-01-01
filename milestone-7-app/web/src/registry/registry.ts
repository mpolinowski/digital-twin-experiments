// The registry — the shell's ONLY knowledge of packages (MISSION
// non-negotiable #2: the shell renders the registry and knows no
// domains). A package contributes doorways-badges, pop-ups and panels;
// the shell wires them, never the other way round.
//
// Doorway DEFINITIONS live in ../doorways.ts (tab-row chrome: labels +
// popup ids, one reviewed list in reference order). A package supplies
// the BADGES for its doorways and the OPENERS for its pop-ups; a
// doorway whose popupId has no opener renders inert until the gate that
// fills it lands (O2: Orders + Traceability live, the rest
// registered-but-empty).
//
// No DOM beyond the handles the shell passes in, no fetching, no plant
// knowledge — this module is wiring only.

import type { PopupHandle } from "../shell/popup.ts";
import type { KpisResponse } from "../api/client.ts";

/** The locale helper, narrowed — the registry never touches the i18n module. */
export type TFn = (key: string) => string;

export interface PopupSpec {
  id: string;
  titleKey: string;
  icon?: string; // single glyph; decorative chrome, never data
  tabs?: string[]; // locale keys; the shell resolves them through t()
}

/** What a pop-up opener gets: the locale helper, its own already-opened
 * handle (header/tabs exist; the body is theirs to fill), the shell's
 * popup path, and the shell's refresh path. */
export interface PopupCtx {
  t: TFn;
  handle: PopupHandle;
  /** Open another registered pop-up — an order card's click opens its P8
   * trace. The shell replaces the current pop-up (one at a time, by
   * design). Unknown ids throw at the shell — a typo'd popup id is a
   * build-time mistake, not a silent no-op. */
  openPopup(popupId: string, args?: Record<string, unknown>): void;
  refresh(): void;
  /** Refetch the devices doc and re-render the shell (O7). A successful
   * device/user write calls this: teardown closes THIS pop-up (acceptable
   * for rare writes) and the surface comes back carrying the new fold.
   * Rejects when the refetch itself fails — render THAT honestly (the
   * write landed, the surface did not refresh; ↻ is one click away).
   * Never touch ctx.handle after it resolves — this pop-up is gone. */
  reloadDevices(): Promise<void>;
}

export type PopupOpener = (
  args: Record<string, unknown>,
  ctx: PopupCtx,
) => void;

export interface PanelCtx {
  /** Open a registered pop-up (P1 from an entity click, P2 from a zone
   * click, P8 from an order row...). Unknown ids throw at the shell —
   * a typo'd popup id is a build-time mistake, not a silent no-op. */
  openPopup(popupId: string, args?: Record<string, unknown>): void;
  refresh(): void;
  /** The fold's /v1/kpis payload — the SAME object the KPI strip is
   * built from (m8 T4 ruling (a): the windowed throughput chart rides
   * WITH the fold, and the floor's rail charts it). A panel that uses
   * it never fetches a second time: one payload, one truth — tile and
   * chart can never disagree. Panels that don't chart the fold ignore
   * it; the shell re-renders (and remounts) on every data change, so
   * what a mount sees is the fold the strip was built from. */
  kpis: KpisResponse;
  /** The devices refetch (O7) — same contract as PopupCtx.reloadDevices:
   * after a successful write, the surface comes back carrying the new
   * fold; a failed refetch rejects and renders honestly. */
  reloadDevices(): Promise<void>;
  /** The mailbox-only devices refetch (O7's 409 arm): refold + reinstall
   * in the mailbox, NO re-render — the surface stays put so a banner
   * reporting the refusal survives, while the next arm reads the
   * CURRENT version. Rejects when the refetch itself fails. */
  reloadDevicesMailbox(): Promise<void>;
}

export interface PanelHandle {
  /** Re-render after shell refresh. Self-polling panels (the floor)
   * no-op here — their own loop owns their DOM. */
  update(): void;
  destroy(): void;
}

export interface PanelMount {
  id: string;
  mount(host: HTMLElement, ctx: PanelCtx): PanelHandle;
}

/** What a package says about the header's alert bell (O4). The severity
 * vocabulary ("high"/"medium"/"low") is the twin's own — m4 alarms' levels
 * — carried here as data, never interpreted by the shell. ``error`` is the
 * fail-closed signal: the bell must NOT render a confident 0 when the scan
 * is unreachable ("unknown is not healthy", the perception rule). ``detail``
 * is the reason in the edge's own words: it rides the merge into the
 * tooltip, so a bell that cannot scan still names what it cannot see. */
export interface BellState {
  count: number;
  worst: "high" | "medium" | "low" | null;
  error: boolean;
  detail: string | null;
}

/** The severity vocabulary's own order — declared once, next to the type
 * that carries it, so the bell's merge (shell) and the alarms' worst-of
 * computation (package) cannot drift apart. Unknown severity words rank
 * below every known one: a novel word is data, never a false alarm. */
export const SEVERITY_RANK: Record<"high" | "medium" | "low", number> = {
  high: 3,
  medium: 2,
  low: 1,
};

export interface Package {
  id: string;
  popups?: PopupSpec[];
  openers?: Record<string, PopupOpener>;
  panels?: PanelMount[];
  /** Doorway badges keyed by doorway id ("orders": "1"). Called on every
   * shell render; a package with no data yet returns nothing. */
  badges?(): Record<string, string>;
  /** The bell's voice (O4): null = nothing to say, the bell stays quiet
   * for this package. Called on every badge recompute; the shell merges
   * every package's state (counts sum, worst severity wins, any error
   * fails the bell closed, error details ride into the tooltip). */
  bell?(): BellState | null;
  /** Optional live-invalidation: the shell calls watch(recompute) once
   * per render and keeps the returned unsubscribe for its own teardown.
   * A package whose data changes outside a shell render (the replay
   * store's poll loop) calls recompute() so doorway badges stay honest.
   * Wiring only — the shell never learns what triggered the recompute. */
  watch?(recompute: () => void): () => void;
}

export interface PopupFound {
  pkg: Package;
  spec: PopupSpec;
  /** null = registered-but-empty: the doorway renders inert. */
  opener: PopupOpener | null;
}

const registry: Package[] = [];

export function register(pkg: Package): void {
  if (registry.some((p) => p.id === pkg.id)) {
    throw new Error(`registry: package "${pkg.id}" registered twice`);
  }
  registry.push(pkg);
}

export function packages(): readonly Package[] {
  return registry;
}

export function findPopup(popupId: string): PopupFound | null {
  for (const pkg of registry) {
    const spec = pkg.popups?.find((s) => s.id === popupId);
    if (spec !== undefined) {
      return { pkg, spec, opener: pkg.openers?.[popupId] ?? null };
    }
  }
  return null;
}

/** Test-only: drop every registration so suites don't leak into each
 * other. Production code never calls this. */
export function clearPackages(): void {
  registry.length = 0;
}
