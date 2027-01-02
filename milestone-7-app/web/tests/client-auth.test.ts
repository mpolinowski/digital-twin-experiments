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
import { login, me, logout, signUp } from "../src/api/auth.ts";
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
  body?: string;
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
    captured.push({
      url: String(input),
      headers,
      body: typeof init?.body === "string" ? init.body : undefined,
    });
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

// --- the login wire: the credential seam (CLOSED — post-review --------
// --- hardening, MISSION.md Open decisions #10) ------------------------

test("login carries the username AND the password — the edge verifies the pair", async () => {
  // GIVEN no session (login is the door — there is no token to carry):
  resetSession();
  stubFetch(200, JSON.stringify({
    username: "mia", subject: "ops", level: "operator",
    token: "m8s_test_token",
  }));

  // WHEN the card submits the pair:
  const session = await login("mia", "pw-mia");

  // THEN the wire carries BOTH — and nothing else:
  assert.equal(captured.length, 1);
  assert.ok(captured[0]!.url.endsWith("/v1/auth/login"));
  assert.deepEqual(JSON.parse(captured[0]!.body ?? ""),
                   { username: "mia", password: "pw-mia" });
  assert.equal(captured[0]!.headers["Authorization"], undefined);

  // AND the answer becomes the stored session — the binding is the
  // edge's, not the form's:
  assert.deepEqual(currentSession(), session);
  assert.equal(session.token, "m8s_test_token");
  assert.equal(session.username, "mia");
});

test("login's refusal is the edge's words, verbatim — and stores nothing", async () => {
  // The credential-era 401s ("wrong password", "no password is set",
  // "no roster user") all ride the same ApiError.detail the card
  // renders — the client never rewrites them into a guess.
  const detail = "wrong password for user 'mia' — the credential did not verify";
  stubFetch(401, JSON.stringify({ detail }));
  await assert.rejects(
    () => login("mia", "not-it"),
    (err: unknown) =>
      err instanceof ApiError && err.status === 401 && err.detail === detail,
  );
  assert.equal(currentSession(), null, "a refused login stores nothing");
});

test("login validates the answer field by field — a malformed 200 is a named failure", async () => {
  // Same boundary discipline as me(): a well-typed annotation is a
  // promise the wire did not make. A missing token must never become a
  // session holding undefined — the next call would send "Bearer
  // undefined".
  stubFetch(200, JSON.stringify({
    username: "mia", subject: "ops", level: "operator",
  }));
  await assert.rejects(() => login("mia", "pw-mia"), /"token" is missing or empty/);
  assert.equal(currentSession(), null);
});

// --- the signup wire: the first user's door (Mike's 2027-01-02 ----------
// --- ruling) -------------------------------------------------------------

test("signUp carries the pair to the edge and stores NO session — the bounce to login is real", async () => {
  // GIVEN no session (the door is pre-auth, like login):
  resetSession();
  stubFetch(201, JSON.stringify({
    at: "2027-01-02T00:00:00Z", actor: "mia", action: "add",
    username: "mia", level: "full", subject: "ops",
    base_version: 1, version: 2, origin: "ui",
  }));

  // WHEN the card submits the first user:
  await signUp("mia", "pw-mia");

  // THEN the wire carries the pair — and nothing else:
  assert.equal(captured.length, 1);
  assert.ok(captured[0]!.url.endsWith("/v1/auth/signup"));
  assert.deepEqual(JSON.parse(captured[0]!.body ?? ""),
                   { username: "mia", password: "pw-mia" });
  assert.equal(captured[0]!.headers["Authorization"], undefined);

  // AND NOTHING is stored — ruling 2: no auto-login, no token rides the
  // answer. The new name bounces to the login card and proves its own
  // credential there.
  assert.equal(currentSession(), null);
});

test("signup against a closed roster is the edge's 403, verbatim — the surface never rewrites it", async () => {
  // The closed-door refusal is PERMANENT (a verdict no retry can
  // change) — the card renders the edge's own words, same discipline
  // as every other refusal here.
  const detail = "signup is closed — the roster already carries a user";
  stubFetch(403, JSON.stringify({ detail }));
  await assert.rejects(
    () => signUp("mia", "pw-mia"),
    (err: unknown) =>
      err instanceof ApiError && err.status === 403 && err.detail === detail,
  );
  assert.equal(currentSession(), null, "a refused signup stores nothing");
});

test("signUp validates the answer field by field — a malformed 201 is a named failure", async () => {
  // Same boundary discipline as login()/me(): the lane record the edge
  // answers with must carry the identity fields, or the success the UI
  // renders is a promise the wire did not make.
  stubFetch(201, JSON.stringify({ username: "mia", subject: "ops" }));
  await assert.rejects(() => signUp("mia", "pw-mia"), /"level" is missing or empty/);
  assert.equal(currentSession(), null);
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
  // The edge's words ride the GET refusal too — ONE envelope
  // extraction for both transport paths. The login card renders
  // ApiError.detail verbatim; a GET that dropped it would leave the
  // card with a bare status where the edge said something.
  assert.equal(caught.detail, detail);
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

// --- the logout's three honest arms ----------------------------------------------------
//
// The sign-out the refusal screen and the shell chip both ride: the
// token must DIE at the edge, not just in this tab's store. (The
// refusal screen's click wiring lives in main.ts — boot code, outside
// this suite's no-DOM convention; these arms pin the transport it
// depends on.)

test("logout 200: the edge revoked, the local store clears — one notification", async () => {
  signIn(SESSION);
  let notifications = 0;
  const unsub = onSessionChange(() => notifications++);
  try {
    stubFetch(200, JSON.stringify({ username: "jo", status: "revoked" }));
    await logout();
    assert.equal(currentSession(), null);
    assert.equal(notifications, 1);
  } finally {
    unsub();
  }
});

test("logout 401: already dead at the edge — signing out locally IS the truth, it resolves", async () => {
  // Revoked, or the gateway restarted and lost its memory: the token
  // is gone either way. Pretending the sign-out failed would strand
  // the user on a login screen they already are on.
  signIn(SESSION);
  stubFetch(401, JSON.stringify({ detail: "bearer m8s_test_token is not active" }));
  await logout(); // must not throw
  assert.equal(currentSession(), null);
});

test("logout anything else: the token may still be LIVE — propagate, the caller renders the refusal", async () => {
  signIn(SESSION);
  stubFetch(503, JSON.stringify({ detail: "no session layer is configured" }));
  await assert.rejects(() => logout(), (err: unknown) =>
    err instanceof ApiError && err.status === 503);
  // A sign-out the edge did not confirm is not a sign-out: the store
  // stays put rather than lie with a button.
  assert.deepEqual(currentSession(), SESSION);
});

// --- the me() boundary ----------------------------------------------------------------

test("me() validates the edge's answer field by field — a malformed 200 is a named failure", async () => {
  signIn(SESSION);

  // A well-formed binding passes through untouched:
  stubFetch(200, JSON.stringify({ username: "mia", subject: "ops", level: "operator" }));
  assert.deepEqual(await me(), {
    username: "mia",
    subject: "ops",
    level: "operator",
  });

  // A missing field is named — never a role set from undefined:
  stubFetch(200, JSON.stringify({ username: "mia", subject: "ops" }));
  await assert.rejects(() => me(), /"level" is missing or empty/);

  // An empty string is as malformed as an absent one:
  stubFetch(200, JSON.stringify({ username: "", subject: "ops", level: "operator" }));
  await assert.rejects(() => me(), /"username" is missing or empty/);

  // And none of it touches the session: the token is ALIVE — a
  // malformed answer is a broken edge, not a dead session (bootSession
  // renders the failure with a retry; it does not sign out).
  assert.deepEqual(currentSession(), SESSION);
});
