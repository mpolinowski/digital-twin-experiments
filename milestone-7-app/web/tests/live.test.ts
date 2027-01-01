// m8 T2 — the live lane's transport: the SSE client's honest mapping.
// The contract this pins is the badge's error discipline and the
// mailbox's delta path:
//
//   - the lane opens ONLY with a session, and the token rides ?token=
//     (EventSource cannot set headers — the gateway's one allowed
//     query-credential seam).
//   - the badge says "running" ONLY after the hub has spoken (flag
//     #8b): a lane that opened but never streamed is "starting".
//   - the transport's own detail rides the named error state; a fatal
//     HTTP arm is classified by ONE probe (503 unconfigured / 401 dead
//     session / healthy reopen / everything else unreachable — never
//     reinterpreted as "down", because the bridge may be perfectly
//     healthy behind a gateway that is not).
//   - lifecycle deltas move the devices mailbox without a reload:
//     birth flips state, reading updates latest-wins, death keeps the
//     LAST OBSERVATION (a death is an announcement, not a reading).
//
// The seams: EventSource and fetch are stubbed at globalThis (the same
// discipline client-auth.test.ts uses for fetch). The mailbox and the
// session store are real modules — the test asserts the WIRING between
// them, not a re-implementation.

import { test, beforeEach, afterEach } from "node:test";
import assert from "node:assert/strict";

import {
  openLiveLane,
  closeLiveLane,
  isLiveLaneOpen,
} from "../src/api/live.ts";
import {
  getFeedState,
  getLiveSnapshot,
  resetFeed,
} from "../src/feed.ts";
import {
  getDevices,
  setDevices,
  applyLiveDelta,
} from "../src/devices.ts";
import {
  currentSession,
  signIn,
  resetSession,
  type Session,
} from "../src/session.ts";
import type { DevicesDoc } from "../src/devices.ts";
import type { LiveSnapshot } from "../src/api/client.ts";

const SESSION: Session = {
  token: "m8s_live_test_token",
  username: "jo",
  subject: "ops",
  level: "engineer",
};

// --- the EventSource stub -----------------------------------------------------

class FakeEventSource {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSED = 2;
  static instances: FakeEventSource[] = [];

  url: string;
  readyState = FakeEventSource.CONNECTING;
  closed = false;
  onerror: ((ev: unknown) => void) | null = null;
  private listeners = new Map<string, Array<(ev: unknown) => void>>();

  constructor(url: string) {
    this.url = url;
    FakeEventSource.instances.push(this);
  }

  addEventListener(type: string, fn: (ev: unknown) => void): void {
    const list = this.listeners.get(type) ?? [];
    list.push(fn);
    this.listeners.set(type, list);
  }

  close(): void {
    this.closed = true;
    this.readyState = FakeEventSource.CLOSED;
  }

  /** Deliver one frame's payload (the hub's events are JSON-clean). */
  emit(type: string, data: unknown): void {
    for (const fn of this.listeners.get(type) ?? []) {
      fn({ data: typeof data === "string" ? data : JSON.stringify(data) });
    }
  }

  /** The CONNECTING arm: the network dropped, the browser retries. */
  drop(): void {
    this.readyState = FakeEventSource.CONNECTING;
    this.onerror?.(null);
  }

  /** The CLOSED arm: HTTP-level fatal — the probe classifies it. */
  fatal(): void {
    this.readyState = FakeEventSource.CLOSED;
    this.onerror?.(null);
  }
}

const RealEventSource = globalThis.EventSource;

// --- the fetch stub (the fatal-arm classifier's probe) -------------------------

const realFetch = globalThis.fetch;
let fetchHandler: ((url: string, init?: RequestInit) => Promise<Response>) | null = null;

function stubFetch(handler: typeof fetchHandler): void {
  fetchHandler = handler;
  globalThis.fetch = (async (url: string | URL | Request, init?: RequestInit) => {
    if (fetchHandler === null) throw new Error("fetch called without a stub");
    return fetchHandler(String(url), init);
  }) as typeof fetch;
}

function fakeResponse(status: number, body: unknown): Response {
  return {
    status,
    ok: status >= 200 && status < 300,
    body: { cancel: async () => undefined },
    json: async () => body,
  } as unknown as Response;
}

/** Let the classifier's await chain drain (fetch stub + json read). */
function flush(): Promise<void> {
  return new Promise((resolve) => setImmediate(() => setImmediate(resolve)));
}

// --- the devices doc fixture ----------------------------------------------------

function docWithDevice(deviceId: string): DevicesDoc {
  return {
    discovered: [
      {
        device_id: deviceId,
        discovered_at: "2026-12-30T08:00:00",
        emitter: "m8-sim",
        metrics: [],
        profile: null,
        unbound: [],
        template_id: null,
        state: "unknown",
        last_seen: null,
        readings: {},
      },
    ],
    placed: [],
    profiles: [],
    users: [],
    notifications: null,
    levels: ["viewer", "operator", "engineer"],
    bindable_subjects: null,
    users_version: 1,
    names: { rooms: {}, devices: {} },
    names_version: 1,
    snap_grid_m: 0.5,
    notes: { writes: "", discovered: "" },
  };
}

const SNAP: LiveSnapshot = {
  transport: { state: "connected", at: "2026-12-31T09:00:00", detail: null },
  devices: [],
  gaps: [],
};

// --- lifecycle -------------------------------------------------------------------

beforeEach(() => {
  FakeEventSource.instances = [];
  resetFeed();
  resetSession();
  setDevices(null);
  globalThis.EventSource = FakeEventSource as unknown as typeof EventSource;
  stubFetch(null);
});

afterEach(() => {
  closeLiveLane();
  globalThis.EventSource = RealEventSource;
  globalThis.fetch = realFetch;
});

// --- opening the lane --------------------------------------------------------------

test("no session — the lane never opens: there is nothing to authenticate it with", () => {
  resetSession();
  openLiveLane();
  assert.equal(FakeEventSource.instances.length, 0);
  assert.equal(isLiveLaneOpen(), false);
  assert.deepEqual(getFeedState(), { kind: "starting" });
});

test("open with a session — the token rides ?token=, and opening is idempotent", () => {
  signIn(SESSION);
  openLiveLane();
  openLiveLane(); // idempotent: a refresh re-runs the path, the lane stays open
  assert.equal(FakeEventSource.instances.length, 1);
  const es = FakeEventSource.instances[0]!;
  assert.ok(es.url.startsWith("/v1/live?token="), `url: ${es.url}`);
  assert.ok(
    es.url.includes(encodeURIComponent(SESSION.token)),
    "the session's token rides the query",
  );
  assert.equal(isLiveLaneOpen(), true);
  // The badge has NOT spoken yet — "starting" is the honest default.
  assert.deepEqual(getFeedState(), { kind: "starting" });
});

// --- the badge's honesty (flag #8b) --------------------------------------------------

test("the badge says running ONLY after the hub has spoken", () => {
  signIn(SESSION);
  openLiveLane();
  const es = FakeEventSource.instances[0]!;

  // Opened, never streamed: not running.
  assert.deepEqual(getFeedState(), { kind: "starting" });

  // A CONNECTING drop BEFORE any snapshot: still starting — the lane
  // has no history to re-assert, and "reconnecting" would claim there
  // was a stream.
  es.drop();
  assert.deepEqual(getFeedState(), { kind: "starting" });

  // The snapshot lands (transport connected): NOW the badge runs.
  es.emit("snapshot", SNAP);
  assert.deepEqual(getFeedState(), {
    kind: "running",
    at: "2026-12-31T09:00:00",
  });
  assert.deepEqual(getLiveSnapshot(), SNAP);
});

test("transport down — the named error state carries the broker's own words", () => {
  signIn(SESSION);
  openLiveLane();
  const es = FakeEventSource.instances[0]!;
  es.emit("snapshot", SNAP);

  es.emit("transport", {
    state: "down",
    at: "2026-12-31T09:05:00",
    detail: "connection refused: broker unreachable",
  });
  assert.deepEqual(getFeedState(), {
    kind: "down",
    at: "2026-12-31T09:05:00",
    detail: "connection refused: broker unreachable",
  });
});

test("CONNECTING drop after a snapshot — reconnecting, and the last state is NOT re-asserted", () => {
  signIn(SESSION);
  openLiveLane();
  const es = FakeEventSource.instances[0]!;
  es.emit("snapshot", SNAP);
  es.drop();
  assert.deepEqual(getFeedState(), { kind: "reconnecting" });
});

// --- the lifecycle deltas ----------------------------------------------------------------

test("birth, reading, death — the mailbox moves without a reload", () => {
  signIn(SESSION);
  setDevices(docWithDevice("SIM-01"));
  openLiveLane();
  const es = FakeEventSource.instances[0]!;

  es.emit("device_birth", {
    device_id: "SIM-01",
    at: "2026-12-31T09:00:05",
    emitter: "m8-sim",
    metrics: ["temp_c"],
  });
  let row = getDevices()!.discovered[0]!;
  assert.equal(row.state, "online");
  assert.equal(row.last_seen, "2026-12-31T09:00:05");

  es.emit("reading", {
    device_id: "SIM-01",
    metric: "temp_c",
    value: 21.5,
    ts: "2026-12-31T09:00:06",
  });
  row = getDevices()!.discovered[0]!;
  assert.deepEqual(row.readings["temp_c"], {
    value: 21.5,
    ts: "2026-12-31T09:00:06",
  });
  assert.equal(row.last_seen, "2026-12-31T09:00:06");

  // A late-arriving OLDER reading never rewinds the readout (the
  // store's latest-wins rule, mirrored).
  es.emit("reading", {
    device_id: "SIM-01",
    metric: "temp_c",
    value: 99.0,
    ts: "2026-12-31T09:00:04",
  });
  row = getDevices()!.discovered[0]!;
  assert.equal(row.readings["temp_c"]!.value, 21.5);

  // NDEATH: offline — but last_seen keeps the LAST OBSERVATION, never
  // the death's timestamp. A death is an announcement, not a reading.
  es.emit("device_death", {
    device_id: "SIM-01",
    at: "2026-12-31T09:01:00",
    reason: "transport loss",
  });
  row = getDevices()!.discovered[0]!;
  assert.equal(row.state, "offline");
  assert.equal(row.last_seen, "2026-12-31T09:00:06");
});

test("a delta for a device the doc does not carry is a no-op — the refetch converges", () => {
  setDevices(docWithDevice("SIM-01"));
  applyLiveDelta({
    kind: "birth",
    device_id: "SIM-99",
    at: "2026-12-31T09:00:00",
    emitter: "m8-sim",
    metrics: [],
  });
  // The projection never guesses a row into existence: the store is the
  // durable truth, the doc is its projection, and the next refetch
  // carries whatever the store learned.
  assert.equal(getDevices()!.discovered.length, 1);
  assert.equal(getDevices()!.discovered[0]!.device_id, "SIM-01");
});

test("no doc yet — deltas are a no-op (the load's fold carries it)", () => {
  setDevices(null);
  applyLiveDelta({
    kind: "reading",
    device_id: "SIM-01",
    metric: "temp_c",
    value: 21.5,
    ts: "2026-12-31T09:00:00",
  });
  assert.equal(getDevices(), null);
});

test("a reading whose ts ties the stored one is ignored — latest-wins is strict", () => {
  setDevices(docWithDevice("SIM-01"));
  applyLiveDelta({
    kind: "reading",
    device_id: "SIM-01",
    metric: "temp_c",
    value: 21.5,
    ts: "2026-12-31T09:00:06",
  });
  applyLiveDelta({
    kind: "reading",
    device_id: "SIM-01",
    metric: "temp_c",
    value: 99.0,
    ts: "2026-12-31T09:00:06",
  });
  assert.equal(getDevices()!.discovered[0]!.readings["temp_c"]!.value, 21.5);
});

// --- the fatal arm's classifier ----------------------------------------------------------

test("CLOSED + gateway 503 — unconfigured, with the gateway's own words", async () => {
  signIn(SESSION);
  stubFetch(async () =>
    fakeResponse(503, {
      detail:
        "the live lane is not configured on this edge — no hub is injected",
    }),
  );
  openLiveLane();
  FakeEventSource.instances[0]!.fatal();
  await flush();
  assert.deepEqual(getFeedState(), {
    kind: "unconfigured",
    detail:
      "the live lane is not configured on this edge — no hub is injected",
  });
  assert.equal(isLiveLaneOpen(), false);
});

test("CLOSED + gateway 401 — a dead session signs out by name", async () => {
  signIn(SESSION);
  stubFetch(async () => fakeResponse(401, { detail: "bearer is not active" }));
  openLiveLane();
  FakeEventSource.instances[0]!.fatal();
  await flush();
  assert.equal(currentSession(), null, "the dead session must be gone");
  assert.equal(isLiveLaneOpen(), false);
});

test("CLOSED + the gateway did not answer — unreachable, NEVER reinterpreted as down", async () => {
  signIn(SESSION);
  stubFetch(async () => {
    throw new TypeError("fetch failed");
  });
  openLiveLane();
  FakeEventSource.instances[0]!.fatal();
  await flush();
  assert.deepEqual(getFeedState(), {
    kind: "unreachable",
    detail: "the gateway did not answer the lane",
  });
  // The bridge may be perfectly healthy behind a gateway that is not —
  // "down" would be a claim about the broker this module never saw.
  assert.notEqual(getFeedState().kind, "down");
});

test("CLOSED + the probe answers healthy — the lane reopens, and the episode counter survives across reopens", async () => {
  signIn(SESSION);
  let probeHits = 0;
  stubFetch(async () => {
    probeHits += 1;
    return fakeResponse(200, {});
  });
  openLiveLane();
  FakeEventSource.instances[0]!.fatal();
  await flush();
  assert.equal(probeHits, 1);
  assert.equal(FakeEventSource.instances.length, 2, "the lane reopened");
  assert.equal(isLiveLaneOpen(), true);
  assert.deepEqual(
    getFeedState(),
    { kind: "starting" },
    "the re-opened lane re-states the honest default",
  );

  // The counter must survive the reopen: a gateway that alternates
  // fatal/healthy forever must not spin. Five more fatal cycles drive
  // episodes 2..6; the guard trips at 6 (fatalEpisodes > 5), the lane
  // closes and the state is named unreachable — no seventh reopen.
  for (let i = 0; i < 5; i++) {
    FakeEventSource.instances[FakeEventSource.instances.length - 1]!.fatal();
    await flush();
  }
  assert.equal(probeHits, 6, "every fatal got exactly one probe");
  assert.equal(
    FakeEventSource.instances.length,
    6,
    "five reopens happened, the sixth fatal did NOT reopen",
  );
  assert.equal(isLiveLaneOpen(), false, "the guarded lane stays closed");
  assert.deepEqual(getFeedState(), {
    kind: "unreachable",
    detail: "the lane keeps failing — the gateway is not holding a stream",
  });
});

test("a malformed frame — the lane closes, the snapshot is never half-rendered", async () => {
  signIn(SESSION);
  stubFetch(async () => {
    throw new TypeError("fetch failed");
  });
  openLiveLane();
  const es = FakeEventSource.instances[0]!;
  es.emit("snapshot", "{not json");
  await flush();
  assert.equal(getLiveSnapshot(), null, "half a frame is never rendered");
  assert.equal(isLiveLaneOpen(), false);
  assert.equal(getFeedState().kind, "unreachable");
});

// --- teardown -----------------------------------------------------------------------------

test("closeLiveLane resets the whole story — a closed lane is not running", () => {
  signIn(SESSION);
  openLiveLane();
  const es = FakeEventSource.instances[0]!;
  es.emit("snapshot", SNAP);
  closeLiveLane();
  assert.equal(es.closed, true);
  assert.equal(isLiveLaneOpen(), false);
  assert.deepEqual(getFeedState(), { kind: "starting" });
  assert.equal(getLiveSnapshot(), null);

  // Idempotent — and with no lane open, the mailbox still must not
  // keep a stale verdict.
  closeLiveLane();
  assert.deepEqual(getFeedState(), { kind: "starting" });
});
