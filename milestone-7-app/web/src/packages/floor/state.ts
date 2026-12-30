// The replay store — the ONE shared fact source for the whole surface.
//
// The floor package owns it: its boot + poll loop are the only writers.
// Every panel and pop-up (floor's own, orders' cards, P8's trace) reads
// through it. One poller, one clock, one set of events — packages cannot
// drift from each other because there is nothing to drift from. This is
// why orders does NOT fetch /v1/events a second time: two pollers would
// render two slightly-different snapshots of the same shift, and the
// "one clock" rule (DESIGN §1, rule 5) would be a lie in one of them.
//
// Pure data + a listener list. No DOM, no fetching, no plant knowledge —
// this module is a mailbox, and main.ts's registration order is what puts
// the writers and readers on the same singleton.

import type { Layout } from "./layout.ts";
import type { EventRecord } from "./log.ts";
import type { SidecarFinding } from "./panels.ts";
import type { Sim } from "./position.ts";
import type { ClockMode } from "./clock.ts";

/** The badge state machine (m2's badge vocabulary, as codes — the panel
 * resolves the text through i18n, the store never sees a sentence). */
export type BadgeState = "booting" | "waiting" | "live" | "scrub" | "stale" | "error";

export interface ReplayState {
  ready: boolean;
  layout: Layout | null;
  events: EventRecord[];
  sidecar: SidecarFinding[];
  /** The findings route's honest note (why the sidecar is empty). */
  findingsNote: string | null;
  /** /v1/events' truncated flag — a log longer than the limit renders the
   * warning instead of pretending a complete replay. */
  eventsTruncated: boolean;
  /** The boot history seed came up short (a type's fetch failed or
   * truncated): the cumulative rows (WIP/TP/gate) MAY understate — the
   * warnings name it instead of letting a silent zero stand (the
   * fresh-boot fix, MISSION.md finding 2026-12-30). */
  historyTruncated: boolean;
  sim: Sim | null;
  mode: ClockMode;
  badge: BadgeState;
}

export interface ReplayStore {
  get(): Readonly<ReplayState>;
  /** The floor package's write path — boot + poll, nothing else. A
   * mutation notifies listeners: one mailbox, one writer that speaks.
   * Orders/pop-ups never write; they read get()/tMs(). */
  mutate(fn: (s: ReplayState) => void): void;
  /** The shared cursor's wall-ms (null until the sim exists). Panels and
   * folds read THIS — never their own clock. */
  tMs(): number | null;
  /** The panel installs the clock's live cursor here on boot. */
  setCursor(fn: () => number): void;
  onChange(fn: () => void): () => void;
  notify(): void;
}

function createStore(): ReplayStore {
  const state: ReplayState = {
    ready: false,
    layout: null,
    events: [],
    sidecar: [],
    findingsNote: null,
    eventsTruncated: false,
    historyTruncated: false,
    sim: null,
    mode: "live",
    badge: "booting",
  };
  const listeners = new Set<() => void>();
  let cursor: () => number = () => 0;

  return {
    get: () => state,
    mutate(fn: (s: ReplayState) => void): void {
      fn(state);
      for (const listener of listeners) listener();
    },
    tMs(): number | null {
      const sim = state.sim;
      if (sim === null) return null;
      return sim.t0Ms + cursor() * 60_000;
    },
    setCursor(fn: () => number): void {
      cursor = fn;
    },
    onChange(fn: () => void): () => void {
      listeners.add(fn);
      return () => listeners.delete(fn);
    },
    notify(): void {
      for (const fn of listeners) fn();
    },
  };
}

/** The singleton. floor/index.ts writes; orders/* and the pop-ups read. */
export const replay = createStore();
