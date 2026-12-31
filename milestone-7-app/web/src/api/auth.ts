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
// The credential seam, named for the walkthrough: there is no password.
// The login gate is the roster, and the edge's 401 wording says so.
// Adding a password lane would be a second gate the audit lane does not
// know about; this one it does (every decision lands against a
// username).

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

/** The login POST. On success the session store holds the new identity
 * (signIn notifies — main.ts's listener ignores non-null; the caller
 * owns the sign-in flow). On refusal the ApiError carries the edge's
 * detail verbatim and NOTHING is stored. */
export async function login(username: string): Promise<Session> {
  const res = await postJson<LoginResponse>("/v1/auth/login", { username });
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
  return getJson<MeResponse>("/v1/auth/me");
}
