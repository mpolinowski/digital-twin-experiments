// m8 T2 — the feed mailbox: the badge's state store. The contract this
// pins is the badge's whole honesty: the default is "starting" (a lane
// that opened but never streamed is NOT running — O6 flag #8b), every
// state round-trips, and the notification walk survives a listener that
// unsubscribes mid-notify (the same discipline lane.ts and session.ts
// pin for their mailboxes).
//
// The transport that WRITES this mailbox is api/live.ts — tested in
// live.test.ts. This file is the mailbox alone: no EventSource, no
// fetch, no DOM.

import { test, beforeEach } from "node:test";
import assert from "node:assert/strict";

import {
  getFeedState,
  getLiveSnapshot,
  setFeedState,
  setLiveSnapshot,
  onFeedChange,
  resetFeed,
  type FeedState,
} from "../src/feed.ts";
import type { LiveSnapshot } from "../src/api/client.ts";

beforeEach(() => {
  resetFeed();
});

const SNAP: LiveSnapshot = {
  transport: { state: "connected", at: "2026-12-31T09:00:00", detail: null },
  devices: [
    {
      device_id: "SIM-01",
      state: "online",
      last_seen: "2026-12-31T09:00:01",
      emitter: "m8-sim",
      metrics: ["temp_c"],
      readings: { temp_c: { value: 21.5, ts: "2026-12-31T09:00:01" } },
    },
  ],
  gaps: [],
};

test("the default is honest: starting, no snapshot — never a confident state", () => {
  assert.deepEqual(getFeedState(), { kind: "starting" });
  assert.equal(getLiveSnapshot(), null);
});

test("setFeedState installs the state and notifies subscribers", () => {
  let notifications = 0;
  const unsub = onFeedChange(() => notifications++);
  try {
    const next: FeedState = { kind: "down", at: "2026-12-31T09:00:00", detail: "broker refused" };
    setFeedState(next);
    assert.deepEqual(getFeedState(), next);
    assert.equal(notifications, 1);
  } finally {
    unsub();
  }
  setFeedState({ kind: "running", at: "2026-12-31T09:00:00" });
  assert.equal(notifications, 1, "an unsubscribed listener stays silent");
});

test("a listener that unsubscribes mid-notification does not break the walk", () => {
  const seen: string[] = [];
  const unsubA = onFeedChange(() => {
    seen.push("a");
    unsubA();
  });
  const unsubB = onFeedChange(() => seen.push("b"));
  try {
    setFeedState({ kind: "running", at: "2026-12-31T09:00:00" });
  } finally {
    unsubB();
  }
  assert.deepEqual(seen, ["a", "b"], "both listeners fired once, in order");
});

test("setLiveSnapshot holds the hub's snapshot; null re-installs the empty", () => {
  let notifications = 0;
  const unsub = onFeedChange(() => notifications++);
  try {
    setLiveSnapshot(SNAP);
    assert.deepEqual(getLiveSnapshot(), SNAP);
    setLiveSnapshot(null);
    assert.equal(getLiveSnapshot(), null);
    assert.equal(notifications, 2, "the snapshot install notifies like any write");
  } finally {
    unsub();
  }
});

test("the badge's whole vocabulary round-trips through the mailbox", () => {
  const states: FeedState[] = [
    { kind: "starting" },
    { kind: "running", at: "2026-12-31T09:00:00" },
    { kind: "down", at: "2026-12-31T09:00:00", detail: "connection refused" },
    { kind: "down", at: "2026-12-31T09:00:00", detail: null },
    { kind: "reconnecting" },
    { kind: "unconfigured", detail: "no hub is injected on this edge" },
    { kind: "unconfigured", detail: null },
    { kind: "unreachable", detail: "the gateway did not answer the lane" },
  ];
  for (const s of states) {
    setFeedState(s);
    assert.deepEqual(getFeedState(), s);
  }
});
