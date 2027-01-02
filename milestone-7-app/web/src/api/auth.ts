// The auth transport (m8 T3) — the login lane over the edge's auth
// family (/v1/auth/). This is the ONLY module that talks to it:
// client.ts carries the session token for everything else, and the
// shell owns no transport at all (the callbacks in main.ts reach here).
//
// Every refusal renders the edge's own words verbatim — "no roster user
// 'x' — the login gate is the roster…" IS the message. Chrome rewritten
// around it would be a second source of truth that can disagree with
// the edge; the login card shows ApiError.detail as-is instead.
//
// The credential seam (CLOSED — post-review hardening, MISSION.md Open
// decisions #10): login carries the username AND the password; the edge
// verifies the pair against the credential sidecar and the roster. The
// plaintext rides only the request — the audit lane, the responses, and
// this client never see it again.

import { getJson, postJson, ApiError } from "./client.ts";
import { signIn, signOut, type Session } from "../session.ts";

/** The login answer: the binding plus the minted token — the gateway's
 * handler appends the token to the binding (verified against the
 * source; the auth family answers with the edge's own JSON, never the
 * twin's). */
interface LoginResponse {
  username: string;
  subject: string;
  level: string;
  token: string;
}

/** The me() binding — the same shape minus the token. Verification
 * never carries one back; the stored session keeps riding it. */
interface MeResponse {
  username: string;
  subject: string;
  level: string;
}

/** The login POST: username AND password, both demanded by the edge's
 * credential gate. On success the session store holds the new identity
 * (signIn notifies — main.ts's listener ignores non-null; the caller
 * owns the sign-in flow). On refusal the ApiError carries the edge's
 * detail verbatim and NOTHING is stored. The password is used once —
 * it is never stored, logged, or re-sent by this client. */
export async function login(username: string, password: string): Promise<Session> {
  const res = await postJson<LoginResponse>("/v1/auth/login", {
    username,
    password,
  });
  // The transport is a boundary: a malformed answer is a named failure,
  // never a session holding undefined fields (the next /v1/ call would
  // send "Bearer undefined" and the edge would 401 by name anyway).
  for (const field of ["username", "subject", "level", "token"] as const) {
    const value = res[field];
    if (typeof value !== "string" || value === "") {
      throw new Error(
        `login answer is malformed — "${field}" is missing or empty`,
      );
    }
  }
  const session: Session = {
    token: res.token,
    username: res.username,
    subject: res.subject,
    level: res.level,
  };
  signIn(session);
  return session;
}

/** The signup answer: the first user's lane record — the edge lands the
 * record and answers 201 WITH it. The identity fields are checked the
 * same way login()'s are: the transport is a boundary, and a malformed
 * 201 is a named failure, never a success the UI cannot explain. */
interface SignupResponse {
  username: string;
  level: string;
  subject: string;
}

/** The signup POST — THE first user's door (Mike's 2027-01-02 ruling).
 * Fires only while the roster is empty; once the first user exists the
 * edge refuses with a permanent 403 whose detail IS the message (a
 * verdict no retry can change — the card renders it verbatim, the same
 * discipline as every other refusal here). NO session is stored and NO
 * token rides the answer: the new name bounces to the login card and
 * proves its own credential. The password is used once — never stored,
 * logged, or re-sent by this client. */
export async function signUp(username: string, password: string): Promise<void> {
  const res = await postJson<SignupResponse>("/v1/auth/signup", {
    username,
    password,
  });
  for (const field of ["username", "level", "subject"] as const) {
    const value = res[field];
    if (typeof value !== "string" || value === "") {
      throw new Error(
        `signup answer is malformed — "${field}" is missing or empty`,
      );
    }
  }
}

/** The logout POST, with three honest arms:
 *   200 — the edge revoked the token; the local store clears.
 *   401 — already dead at the edge (revoked, or the gateway restarted
 *         and lost its memory — the named seam in session.py). Signing
 *         out locally IS the truth, so this resolves.
 *   anything else — the token may still be live. Propagate: the caller
 *         renders the refusal. Pretending a sign-out the edge did not
 *         confirm is a lie with a button. */
export async function logout(): Promise<void> {
  try {
    await postJson<{ username: string; status: string }>("/v1/auth/logout", {});
  } catch (err) {
    if (!(err instanceof ApiError) || err.status !== 401) throw err;
    // 401: already dead at the edge — fall through to the local clear.
  }
  signOut();
}

/** The boot's verification call: is the stored token still alive, and
 * what does the edge say the binding is? A dead token answers 401 —
 * the auth family is exempt from client.ts's 401 hook, so bootSession
 * owns that arm and signs out by name. */
export async function me(): Promise<MeResponse> {
  const res = await getJson<MeResponse>("/v1/auth/me");
  // The transport is a boundary — the SAME discipline as login(): a
  // malformed answer is a named failure, never a role set from
  // undefined. A well-typed annotation is a promise the wire did not
  // make; the field-by-field check is what keeps a garbage 200 from
  // rendering a shell under a binding the edge never gave. (A refusal
  // here is NOT a dead session — the token is alive; bootSession's
  // catch arm renders the failure with a retry.)
  for (const field of ["username", "subject", "level"] as const) {
    const value = res[field];
    if (typeof value !== "string" || value === "") {
      throw new Error(
        `me answer is malformed — "${field}" is missing or empty`,
      );
    }
  }
  return res;
}
