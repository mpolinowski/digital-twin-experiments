// m8 T3 — the client's session seams: the bearer it attaches to every
// /v1/ call, and the 401 hook that names a dead session. These are the
// wire-side half of the login story (the store's half is session.test.ts,
// the mapping is roles.test.ts); together they pin WHY the login view
// takes the screen when a token dies: the hook signs out by name, and
// the auth family is exempt so the login card can render refusals
// without nuking itself mid-typing.
//
// The fetch stub is the only seam — client.ts keeps its real shape
// (headers built here, ApiError thrown there), so a drift in the wire
// contract fails here, not in the dev loop.

import { test, beforeEach, afterEach } from "node:test";
import assert from "node:assert/strict";

import { getJson, postJson, ApiError } from "../src/api/client.ts";
import {
  currentSession,
  signIn,
  signOut,
  resetSession,
  onSessionChange,
  type Session,
} from "../src/session.ts";

const SESSION: Session = {
  token: "m8s_test_token",
  username: "jo",
  subject: "ops",
  level: "engineer",
};

// --- the fetch stub ------------------------------------------------------------

interface CapturedCall {
  url: string;
  headers: Record<string, string>;
}

const realFetch = globalThis.fetch;
let captured: CapturedCall[] = [];

/** Replace fetch with a recorder that answers `status`/`body` for every
 * call. client.ts passes a plain-object header record — the recorder
 * reads it the same way. */
function stubFetch(status: number, body: string): void {
  globalThis.fetch = (async (
    input: RequestInfo | URL,
    init?: RequestInit,
  ): Promise<Response> => {
    const headers: Record<string, string> = {};
    const passed = init?.headers as Record<string, string> | undefined;
    if (passed !== undefined) {
      for (const [k, v] of Object.entries(passed)) headers[k] = String(v);
    }
    captured.push({ url: String(input), headers });
    return new Response(body, {
      status,
      headers: { "Content-Type": "application/json" },
    });
  }) as typeof fetch;
}

beforeEach(() => {
  resetSession();
  captured = [];
});

afterEach(() => {
  globalThis.fetch = realFetch;
  resetSession();
});

// --- the bearer -----------------------------------------------------------------

test("getJson carries the signed-in user's bearer — the edge sees WHO asks", () => {
  signIn(SESSION);
  stubFetch(200, '{"status":"ok"}');
  return getJson("/v1/health").then(() => {
    assert.equal(captured.length, 1);
    assert.equal(captured[0]!.headers["Authorization"], "Bearer m8s_test_token");
  });
});

test("postJson carries the bearer too — writes land against a username", () => {
  signIn(SESSION);
  stubFetch(200, '{"status":"revoked"}');
  return postJson("/v1/auth/logout", {}).then(() => {
    assert.equal(captured.length, 1);
    assert.equal(captured[0]!.headers["Authorization"], "Bearer m8s_test_token");
  });
});

test("no session — no Authorization header: the edge names the absence, the client does not guess one", () => {
  resetSession();
  stubFetch(200, '{"status":"ok"}');
  return getJson("/v1/health").then(() => {
    assert.equal(captured[0]!.headers["Authorization"], undefined);
  });
});

// --- the 401 hook ----------------------------------------------------------------

test("a 401 OUTSIDE the auth family kills the session — named, notified once", async () => {
  signIn(SESSION);
  let notifications = 0;
  const unsub = onSessionChange(() => notifications++);
  try {
    stubFetch(
      401,
      JSON.stringify({ detail: "bearer m8s_x is not active — revoked or the gateway restarted" }),
    );
    await assert.rejects(
      () => getJson("/v1/health"),
      (err: unknown) => err instanceof ApiError && err.status === 401,
    );
    assert.equal(currentSession(), null, "the dead session must be gone");
    assert.equal(notifications, 1, "the login view swaps in exactly once");
  } finally {
    unsub();
  }
});

test("a 401 INSIDE the auth family is the login card's business — the session survives", async () => {
  // "no roster user 'x'" is an answer to a login attempt, not a dead
  // session. Signing out here would nuke the card mid-typing — the
  // refusal belongs in the card's error slot, verbatim.
  signIn(SESSION);
  const detail = "no roster user 'ghost' — the login gate is the roster";
  stubFetch(401, JSON.stringify({ detail }));
  let caught: unknown = null;
  try {
    await getJson("/v1/auth/me");
    assert.fail("the edge's refusal must reach the caller");
  } catch (err) {
    caught = err;
  }
  assert.ok(caught instanceof ApiError);
  assert.equal(caught.status, 401);
  // NOTE: getJson does not parse the envelope's detail — that is the
  // O4 write contract, postJson's lane. A GET refusal arrives as the
  // typed status (the signed m7 behavior); the login card's verbatim
  // rendering rides on POST refusals, where the edge's words matter.
  assert.deepEqual(currentSession(), SESSION, "the session rides through");
});

test("postJson's 401 fires the same hook, and the edge's detail rides the error", async () => {
  signIn(SESSION);
  stubFetch(401, JSON.stringify({ detail: "token revoked at 2026-12-31T00:00:00Z" }));
  await assert.rejects(
    () => postJson("/v1/names", { device_id: "P-01", display_name: "x" }),
    (err: unknown) =>
      err instanceof ApiError &&
      err.status === 401 &&
      err.detail === "token revoked at 2026-12-31T00:00:00Z",
  );
  assert.equal(currentSession(), null);
});

test("a non-401 failure leaves the session alone — a 503 is a broken edge, not a dead user", async () => {
  signIn(SESSION);
  stubFetch(
    503,
    JSON.stringify({ detail: "no session layer is configured on this edge" }),
  );
  await assert.rejects(
    () => getJson("/v1/auth/login"),
    (err: unknown) => err instanceof ApiError && err.status === 503,
  );
  assert.deepEqual(currentSession(), SESSION);
});

test("postJson renders the edge's envelope detail verbatim (the O4 contract, pinned)", async () => {
  signIn(SESSION);
  stubFetch(409, JSON.stringify({ detail: "base_version 3 is stale — current is 4" }));
  await assert.rejects(
    () => postJson("/v1/names", { device_id: "P-01", display_name: "x" }),
    (err: unknown) =>
      err instanceof ApiError &&
      err.status === 409 &&
      err.detail === "base_version 3 is stale — current is 4",
  );
  // A refusal is not a dead session: the store rides through, the row
  // stays in edit mode, the fix is one keystroke away.
  assert.deepEqual(currentSession(), SESSION);
});
