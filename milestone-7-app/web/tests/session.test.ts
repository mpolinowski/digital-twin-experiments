// m8 T3 — the session store: lifecycle, write-through, hydration, and
// the shape check that keeps a torn or hand-edited entry out of the
// bundle. Pure state, tested like the other mailboxes (lane.test.ts's
// category) — no DOM, no fetch, no plant knowledge in the module under
// test, and none here either.

import { test, beforeEach } from "node:test";
import assert from "node:assert/strict";

import {
  currentSession,
  signIn,
  signOut,
  onSessionChange,
  setStorage,
  hydrateSession,
  resetSession,
  type Session,
} from "../src/session.ts";

const STORAGE_KEY = "m8.session"; // the store's own contract — pinned here

const SESSION: Session = {
  token: "m8s_abc123",
  username: "jo",
  subject: "ops",
  level: "engineer",
};

/** A Map-backed fake — the slice of Storage the store uses (getItem /
 * setItem / removeItem), not the whole interface. */
function fakeStorage(
  initial?: Record<string, string>,
): {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
  data: Map<string, string>;
} {
  const data = new Map(Object.entries(initial ?? {}));
  return {
    data,
    getItem: (key: string) => data.get(key) ?? null,
    setItem: (key: string, value: string) => void data.set(key, value),
    removeItem: (key: string) => void data.delete(key),
  };
}

// Every test starts from the empty state and no storage — the module's
// memory is the one thing the previous test must not leak into this one.
beforeEach(() => {
  setStorage(null);
  resetSession();
});

test("signIn stores the session, writes through, and notifies", () => {
  const fake = fakeStorage();
  setStorage(fake);
  const seen: (Session | null)[] = [];
  const unsub = onSessionChange((s) => seen.push(s));
  try {
    signIn(SESSION);
    assert.deepEqual(currentSession(), SESSION);
    assert.deepEqual(JSON.parse(fake.data.get(STORAGE_KEY)!), SESSION);
    assert.deepEqual(seen, [SESSION]);
  } finally {
    unsub();
    setStorage(null);
    resetSession();
  }
});

test("signOut clears the session, the storage, and notifies", () => {
  const fake = fakeStorage();
  setStorage(fake);
  signIn(SESSION);
  assert.ok(fake.data.has(STORAGE_KEY));
  const seen: (Session | null)[] = [];
  const unsub = onSessionChange((s) => seen.push(s));
  try {
    signOut();
    assert.equal(currentSession(), null);
    assert.equal(fake.data.has(STORAGE_KEY), false);
    assert.deepEqual(seen, [null]);
  } finally {
    unsub();
    setStorage(null);
    resetSession();
  }
});

test("signOut with no session is a silent no-op — a 401 storm must not re-notify", () => {
  // The alarms poll 401s while the login screen is up: the hook fires
  // signOut with nothing stored. Re-notifying would re-render the card
  // under the user's cursor — a data loss of what they typed.
  let notifications = 0;
  const unsub = onSessionChange(() => notifications++);
  try {
    signOut();
    signOut();
    assert.equal(notifications, 0);
    assert.equal(currentSession(), null);
  } finally {
    unsub();
  }
});

test("a stored session re-hydrates (the tab-reload path)", () => {
  const fake = fakeStorage({ [STORAGE_KEY]: JSON.stringify(SESSION) });
  setStorage(fake);
  try {
    // Memory is empty, as a fresh page load would be — hydration reads
    // storage back into it, no notification (boot owns the flow).
    hydrateSession();
    assert.deepEqual(currentSession(), SESSION);
  } finally {
    setStorage(null);
    resetSession();
  }
});

test("a malformed stored entry is dropped, never guessed into a session", () => {
  const fake = fakeStorage();
  setStorage(fake);
  try {
    for (const bad of [
      "not json at all",
      JSON.stringify({ token: "m8s_x" }), // missing username/subject/level
      JSON.stringify({ token: "", username: "jo", subject: "ops", level: "viewer" }),
      JSON.stringify({ token: 42, username: "jo", subject: "ops", level: "viewer" }),
      JSON.stringify(null),
      JSON.stringify("a string, not an object"),
    ]) {
      fake.data.set(STORAGE_KEY, bad);
      hydrateSession();
      assert.equal(currentSession(), null, `accepted a bad entry: ${bad}`);
    }
  } finally {
    setStorage(null);
    resetSession();
  }
});

test("no storage available (node, or a privacy context) degrades to memory-only", () => {
  // The honest degradation: the session lives in memory and dies with
  // the page. Never a crash, never a fake persistence claim.
  signIn(SESSION);
  assert.deepEqual(currentSession(), SESSION);
  signOut();
  assert.equal(currentSession(), null);
});

test("onSessionChange returns a working unsubscribe", () => {
  let notifications = 0;
  const unsub = onSessionChange(() => notifications++);
  signIn(SESSION);
  assert.equal(notifications, 1);
  unsub();
  signIn(SESSION);
  assert.equal(notifications, 1); // the second call changed nothing
  signOut();
  assert.equal(notifications, 1);
});
