// The live lane's transport (m8 T2) — the SSE client for /v1/live and
// the ONE writer of the feed mailbox (src/feed.ts). Same split as the
// auth family: the mailbox holds state, this module owns the wire, and
// main.ts is the only place that reaches both (the shell never
// fetches — m8 T3's boundary, the import-graph gate holds it).
//
// The lane's contract (pinned by the gateway's _stream_live and the
// hub's vocabulary):
//
//   - frames are ``event: <type>\ndata: <json>\n\n``; EventSource does
//     the frame parsing, this module does the payload mapping. The
//     FIRST frame is the snapshot (the hub's full state, atomically at
//     subscribe time); then the 7-event vocabulary: transport,
//     device_birth, device_death, reading, gap_opened, gap_closed,
//     malformed. Refusals do NOT ride the lane — they land in the
//     store's lifecycle table (the audit record).
//   - the credential rides ?token= (EventSource cannot set headers —
//     the gateway's ONE allowed query-credential seam; it redacts the
//     token in the access log). The classifier probe below is a
//     fetch, so it carries the real Authorization header instead.
//   - the UI never touches the broker. This module talks to the
//     gateway's lane and nothing else.
//
// Error discipline — the badge's three honest arms, mapped:
//
//   - transport down (the wire says so)        -> feed "down" (named)
//   - gateway answers 503 by name (no hub)     -> feed "unconfigured"
//   - the gateway itself did not answer        -> feed "unreachable"
//   - the stream dropped, browser is retrying  -> feed "reconnecting"
//     (the last known state is NOT re-asserted during the outage)
//
// EventSource's own behaviour, leaned on: a NETWORK failure keeps the
// readyState CONNECTING and the browser retries natively (the
// keep-alive comment every 15s means a dead lane is noticed, not
// silently held open); an HTTP-level failure (non-200, wrong content
// type) is FATAL — readyState CLOSED, no retry. Only the fatal arm
// needs the probe below to say WHICH honest state it is.

import type { LiveSnapshot, LiveTransport } from "./client.ts";
import { setFeedState, setLiveSnapshot } from "../feed.ts";
import { applyLiveDelta } from "../devices.ts";
import { currentSession, signOut } from "../session.ts";

const LIVE_PATH = "/v1/live";

let es: EventSource | null = null;
let sawSnapshot = false;
let probing = false;
/** Fatal-episode guard: the probe's 200 arm reopens the lane once; a
 * pathological gateway that alternates healthy/fatal must not spin.
 * A successful snapshot resets the count. */
let fatalEpisodes = 0;

/** Open the lane — idempotent, and only with a session (no session =
 * the login view owns the screen; there is nothing to authenticate
 * the lane with). Called from load() after the shell renders; the
 * sign-out listener closes it. */
export function openLiveLane(): void {
  if (es !== null) return;
  const session = currentSession();
  if (session === null) return;

  // The lane is opening: the honest default until the hub speaks.
  // (A re-open after a fatal episode re-states "starting" — the
  // probe's verdict is not re-asserted while the new lane is up.)
  setFeedState({ kind: "starting" });

  const url = `${LIVE_PATH}?token=${encodeURIComponent(session.token)}`;
  es = new EventSource(url);

  es.addEventListener("snapshot", (event) => {
    const snap = parseFrame<LiveSnapshot>(event);
    if (snap === null) return; // the parse failure already closed the lane
    sawSnapshot = true;
    fatalEpisodes = 0;
    setLiveSnapshot(snap);
    applyTransport(snap.transport);
  });

  es.addEventListener("transport", (event) => {
    const t = parseFrame<LiveTransport>(event);
    if (t === null) return;
    applyTransport(t);
  });

  // The lifecycle deltas: the mailbox keeps the doc fresh so surfaces
  // move WITHOUT a reload. Birth/death flip the discovered row's
  // state; a reading updates the latest-wins map. Malformed rides the
  // lane for completeness — the store's lifecycle table is the audit
  // record, and no surface renders wire garbage today (named seam).
  es.addEventListener("device_birth", (event) => {
    const e = parseFrame<{ device_id: string; at: string; emitter: string | null; metrics: string[] }>(event);
    if (e !== null) {
      applyLiveDelta({ kind: "birth", ...e });
    }
  });
  es.addEventListener("device_death", (event) => {
    const e = parseFrame<{ device_id: string; at: string; reason: string }>(event);
    if (e !== null) {
      applyLiveDelta({ kind: "death", device_id: e.device_id, at: e.at, reason: e.reason });
    }
  });
  es.addEventListener("reading", (event) => {
    const e = parseFrame<{ device_id: string; metric: string; value: unknown; ts: string }>(event);
    if (e !== null) {
      applyLiveDelta({ kind: "reading", ...e });
    }
  });

  es.onerror = () => {
    // Two arms, told apart by readyState (the spec's own distinction):
    // CONNECTING = network failure, the browser retries natively —
    // show the transient arm, never re-assert the last known state.
    // CLOSED = HTTP-level fatal — the probe classifies WHICH honest
    // state it is (unconfigured / dead session / unreachable).
    if (es === null) return;
    if (es.readyState === EventSource.CONNECTING) {
      if (sawSnapshot) {
        setFeedState({ kind: "reconnecting" });
      }
      return;
    }
    void classifyFatal();
  };
}

/** Close the lane — the sign-out listener and the load-failure arm
 * call this. Idempotent; the feed mailbox re-installs its honest
 * default (a closed lane is not "running", never a confident claim).
 * The fatal-episode counter resets with it: this is an intentional
 * stop, not part of an alternating history. */
export function closeLiveLane(): void {
  teardownEs();
  fatalEpisodes = 0;
  setFeedState({ kind: "starting" });
  setLiveSnapshot(null);
}

/** Tear the EventSource down WITHOUT resetting the fatal-episode
 * counter — the reopen path's business. The counter tracks the lane's
 * alternating history ACROSS reopens (a gateway that answers fatal and
 * then healthy forever must not spin); only a fresh intentional close
 * or a successful snapshot resets it. */
function teardownEs(): void {
  if (es !== null) {
    es.close();
    es = null;
  }
  sawSnapshot = false;
}

/** Test-only: is the lane open? (The tests pin the idempotence and
 * the teardown; production code never needs to know.) */
export function isLiveLaneOpen(): boolean {
  return es !== null;
}

// --- the transport -> feed mapping ------------------------------------------

function applyTransport(t: LiveTransport): void {
  if (t.state === "connected") {
    setFeedState({ kind: "running", at: t.at });
  } else if (t.state === "down") {
    // The named error state: the broker's own words ride the detail.
    setFeedState({ kind: "down", at: t.at, detail: t.detail });
  } else {
    // "connecting" — the link is being established. The badge says
    // so; it never claims running before the bridge has landed.
    setFeedState({ kind: "starting" });
  }
}

/** Parse one frame's payload. The hub's events are JSON-clean by
 * construction; a frame that does not parse is a broken lane —
 * close it and let the probe classify, never render half a frame. */
function parseFrame<T>(event: Event): T | null {
  const data = (event as MessageEvent).data;
  if (typeof data !== "string") return null;
  try {
    return JSON.parse(data) as T;
  } catch {
    // A frame that does not parse is a broken lane: tear it down and
    // let the probe classify. The mailbox re-installs its honest
    // default — half a frame is never rendered. The episode counter is
    // NOT reset here: it tracks this lane's alternating history across
    // reopens, which is the guard's whole point (a gateway serving
    // healthy-then-garbage forever must not spin).
    teardownEs();
    setFeedState({ kind: "starting" });
    setLiveSnapshot(null);
    void classifyFatal();
    return null;
  }
}

// --- the fatal-arm classifier -------------------------------------------------

/** A CLOSED EventSource says only "the HTTP layer failed" — 503
 * (unconfigured), 401 (dead session), 403, or a proxy hiccup all look
 * alike from here. The probe re-asks the gateway ONCE with a real
 * header and maps the answer to the honest arm. Never reinterpreted:
 * the gateway's own detail is what renders. */
async function classifyFatal(): Promise<void> {
  if (probing) return;
  probing = true;
  const session = currentSession();
  try {
    const res = await fetch(LIVE_PATH, {
      headers:
        session === null
          ? {}
          : { Authorization: `Bearer ${session.token}` },
    });
    if (res.status === 401) {
      // A dead session on the lane: client.ts's hook, by name — sign
      // out; main.ts's listener swaps the login view onto the screen.
      closeLiveLane();
      signOut();
      return;
    }
    if (res.status === 503) {
      // The gateway answered BY NAME: no hub is injected on this edge.
      const detail = await readDetail(res);
      closeLiveLane();
      setFeedState({ kind: "unconfigured", detail });
      return;
    }
    if (res.ok) {
      // Configured and healthy — the fatal was transient at the HTTP
      // layer (a dev-proxy hiccup, a gateway restart mid-stream).
      // Reopen once; a lane that alternates healthy/fatal is named
      // unreachable after the guard trips, never spun on.
      await res.body?.cancel().catch(() => undefined);
      teardownEs();
      fatalEpisodes += 1;
      if (fatalEpisodes > 5) {
        setFeedState({
          kind: "unreachable",
          detail: "the lane keeps failing — the gateway is not holding a stream",
        });
        return;
      }
      openLiveLane();
      if (!isLiveLaneOpen()) {
        // The session died between probe and reopen: nothing to open
        // with. The mailbox must not keep the pre-fatal verdict — the
        // honest default until a lane speaks again.
        setFeedState({ kind: "starting" });
      }
      return;
    }
    // 403 (or anything else): the lane refused by name — stated, not
    // reinterpreted as "down" (the bridge may be perfectly healthy).
    const detail = await readDetail(res);
    closeLiveLane();
    setFeedState({
      kind: "unreachable",
      detail: detail ?? `the lane refused: HTTP ${String(res.status)}`,
    });
  } catch {
    // The probe itself could not complete: the gateway is not
    // answering. Named unreachable — never "down", never a retry
    // loop (the shell's own GETs failing is the operator's cue).
    closeLiveLane();
    setFeedState({
      kind: "unreachable",
      detail: "the gateway did not answer the lane",
    });
  } finally {
    probing = false;
  }
}

/** The gateway's own words from a refusal body, or null. A torn body
 * is not a reason to lose the verdict — the status alone names it. */
async function readDetail(res: Response): Promise<string | null> {
  try {
    const doc = (await res.json()) as { detail?: unknown };
    return typeof doc.detail === "string" && doc.detail !== ""
      ? doc.detail
      : null;
  } catch {
    return null;
  }
}