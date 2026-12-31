// The feed mailbox (m8 T2) — the shell's answer to "is the ingestion
// lane alive, and what does the hub say RIGHT NOW?". One writer
// (api/live.ts, the SSE transport — the same split as session.ts and
// api/auth.ts: the mailbox holds state, the transport owns the wire),
// many honest readers (the header's feed badge today; the devices
// mailbox's lifecycle deltas ride the same lane).
//
// Why a mailbox and not a module in the shell: the shell never fetches
// (m8 T3's boundary — the transport lives OUTSIDE src/shell/ and is
// reached only from main.ts). The badge is chrome; the feed state is
// chrome by the same test as lane.ts and session.ts: no DOM, no
// fetching, no plant knowledge. It is a pure state mailbox with one
// notification path.
//
// Honesty rules the state carries:
//
//   - "starting" is the default and stays until the FIRST snapshot
//     lands. The badge never says "running" before the hub has spoken
//     — a lane that opened but never streamed is not running.
//   - "down" carries the transport's OWN detail (the broker's words
//     where the wire has them) — the named error state, never a
//     generic failure.
//   - "unconfigured" is the gateway's own 503 by name: no hub is
//     injected on this edge. Distinct from "unreachable" (the gateway
//     itself did not answer) — a configured lane that is down is not
//     the same fact as a lane that was never wired.
//   - "reconnecting" is the transient arm: the stream dropped, the
//     browser is retrying. The last known state is NOT re-asserted
//     while the wire is down — that would be a confident claim during
//     an outage.

import type { LiveSnapshot } from "./api/client.ts";

/** The feed's rendered state — the badge's whole vocabulary. Every
 * arm states what is known and when; none of them guesses. */
export type FeedState =
  /** The lane is opening; no snapshot has landed yet. */
  | { kind: "starting" }
  /** The bridge's link is up — devices arrive over the broker. */
  | { kind: "running"; at: string }
  /** The bridge's link is DOWN — named with its detail, never silent. */
  | { kind: "down"; at: string; detail: string | null }
  /** The stream dropped; the browser is retrying. The last known
   * state is not re-asserted while the wire is down. */
  | { kind: "reconnecting" }
  /** The gateway answered 503 by name: no hub is injected on this
   * edge (the stack wires the bridge's hub here; without it there is
   * nothing to stream). The detail is the gateway's own words. */
  | { kind: "unconfigured"; detail: string | null }
  /** The lane could not be classified: the gateway did not answer a
   * fatal lane error. Named as unreachable, never as "down" — the
   * bridge may be perfectly healthy behind a gateway that is not. */
  | { kind: "unreachable"; detail: string };

let state: FeedState = { kind: "starting" };
let snapshot: LiveSnapshot | null = null;
const listeners = new Set<() => void>();

/** The current feed state — "starting" before the lane has ever
 * spoken. Readers that open before the first snapshot render the
 * honest empty, never a guess. */
export function getFeedState(): FeedState {
  return state;
}

/** The latest hub snapshot — the hub's full state as of the last
 * frame (the first snapshot, or the state a reconnect re-delivered).
 * Null until the lane has spoken; deltas do NOT rewrite it (the hub
 * owns the deltas; this is the subscribe-time truth). */
export function getLiveSnapshot(): LiveSnapshot | null {
  return snapshot;
}

/** Subscribe to feed changes. Snapshot: a listener may unsubscribe
 * while being notified. Returns the unsubscribe. */
export function onFeedChange(fn: () => void): () => void {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

// --- the writer side (api/live.ts is the ONE writer) ------------------------

/** Install a new feed state and notify. The transport owns the
 * mapping (snapshot / transport events / lane errors -> state); this
 * mailbox only holds and publishes. */
export function setFeedState(next: FeedState): void {
  state = next;
  notify();
}

/** Install a new snapshot and notify. Null re-installs the empty —
 * the lane closing is a fact the readers may need to see. */
export function setLiveSnapshot(next: LiveSnapshot | null): void {
  snapshot = next;
  notify();
}

function notify(): void {
  // Snapshot: a listener may unsubscribe while being notified.
  for (const fn of [...listeners]) {
    fn();
  }
}

/** Test-only: restore the fail-closed default WITHOUT notifying (tests
 * own their listeners — same discipline as resetLane/resetSession). */
export function resetFeed(): void {
  state = { kind: "starting" };
  snapshot = null;
}