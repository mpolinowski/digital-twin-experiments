// The session store (m8 T3) — pure state, the same category as lane.ts
// and roles.ts: no DOM, no fetching, no plant knowledge. It holds WHO is
// at this screen: the edge-minted token plus the identity binding it
// carries (username / subject / level — the roster's own vocabulary).
//
// Storage: sessionStorage, deliberately. The token is an accountability
// handle, not a long-lived credential (no password infrastructure exists
// — the login gate IS the roster, and the edge says so in its 401
// wording): it rides the TAB. A reload keeps the session (boot
// re-verifies it against the edge before the shell loads); closing the
// tab ends it. localStorage was rejected: a shared machine that keeps
// the token after the tab closes muddies "who is at this screen" — the
// exact question the audit lane exists to answer.
//
// The store never reads the wire: api/auth.ts writes through signIn()
// once the edge has answered, api/client.ts reads the token for every
// /v1/ call, and the header's identity chip reads the username/level.
// This module's whole job is the state and the notification.

export interface Session {
  token: string;
  username: string;
  subject: string;
  level: string;
}

/** The slice of Storage this module uses — a test fake implements this,
 * not the whole Storage interface. */
interface KeyValueStore {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
}

const STORAGE_KEY = "m8.session";

function defaultStorage(): KeyValueStore | null {
  try {
    // undefined in node (the test env) and in a privacy context that
    // blocks storage; the getter itself can throw in the latter.
    return globalThis.sessionStorage ?? null;
  } catch {
    return null;
  }
}

let store: KeyValueStore | null = defaultStorage();

// --- hydration: a stored session IS the boot's starting point ----------

/** A stored entry that does not carry all four fields as non-empty
 * strings is not a session — it is noise (a hand edit, a torn write, a
 * pre-T3 leftover). Dropped by shape, never guessed into a session. */
function parseStored(raw: string | null): Session | null {
  if (raw === null) return null;
  try {
    const parsed: unknown = JSON.parse(raw);
    if (typeof parsed !== "object" || parsed === null) return null;
    const s = parsed as Record<string, unknown>;
    if (typeof s.token !== "string" || s.token === "") return null;
    if (typeof s.username !== "string" || s.username === "") return null;
    if (typeof s.subject !== "string" || s.subject === "") return null;
    if (typeof s.level !== "string" || s.level === "") return null;
    return { token: s.token, username: s.username, subject: s.subject, level: s.level };
  } catch {
    // Torn JSON — the tab's story restarts at login.
    return null;
  }
}

function readStored(): Session | null {
  if (store === null) return null;
  try {
    return parseStored(store.getItem(STORAGE_KEY));
  } catch {
    return null;
  }
}

function writeStored(session: Session): void {
  if (store === null) return;
  try {
    store.setItem(STORAGE_KEY, JSON.stringify(session));
  } catch {
    // Storage full or blocked — the session lives in memory only. The
    // tab's reload will not find it: honest degradation, never a crash.
  }
}

function clearStored(): void {
  if (store === null) return;
  try {
    store.removeItem(STORAGE_KEY);
  } catch {
    // Memory is the truth; storage lagging behind dies with the tab.
  }
}

let session: Session | null = readStored();

// --- the state ------------------------------------------------------------

export function currentSession(): Session | null {
  return session;
}

export function signIn(next: Session): void {
  session = next;
  writeStored(next);
  notify();
}

export function signOut(): void {
  if (session === null) return; // idempotent — a 401 storm must not re-notify
  session = null;
  clearStored();
  notify();
}

// --- notification --------------------------------------------------------------

type Listener = (session: Session | null) => void;
const listeners = new Set<Listener>();

/** Subscribe to session changes — main.ts swaps the login view onto the
 * screen when the answer is null. Returns the unsubscribe. */
export function onSessionChange(fn: Listener): () => void {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

function notify(): void {
  // Snapshot: a listener may unsubscribe while being notified.
  for (const fn of [...listeners]) fn(session);
}

// --- test seams -----------------------------------------------------------------

/** Test-only: swap the storage seam (null = memory-only, which is the
 * honest degradation node gets anyway). Does NOT re-hydrate — the
 * caller owns what it sets up. */
export function setStorage(next: KeyValueStore | null): void {
  store = next;
}

/** Test-only: re-read storage into memory, no notification (tests own
 * their listeners — same discipline as resetRole). The boot hydration
 * path: module init reads once, this lets a test prove the read. */
export function hydrateSession(): void {
  session = readStored();
}

/** Test-only: restore the empty state WITHOUT notifying (tests own
 * their listeners — same discipline as resetRole). */
export function resetSession(): void {
  session = null;
  clearStored();
}
