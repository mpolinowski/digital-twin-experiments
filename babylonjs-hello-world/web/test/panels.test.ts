// Headless panel tests (B3): the order table, throughput scalars and
// cold-store series must match the log at any minute — forward, backward,
// and scrubbed-back. All derivations are pure functions of (events, t),
// which is what makes the scrub-safety guarantee structural, not aspirational.

import { test } from "node:test";
import assert from "node:assert/strict";

import { ordersState, throughput, coldStore } from "../src/panels.ts";
import type { EventRecord } from "../src/log.ts";

const T0 = Date.UTC(2026, 11, 25, 6, 0, 0); // shift minute 0, naive UTC

function ev(minute: number, type: string, payload: Record<string, unknown> = {}): EventRecord {
  return {
    at: new Date(T0 + minute * 60_000).toISOString().replace("Z", ""),
    event_id: `EV-${String(minute).padStart(6, "0")}-${type}`,
    type,
    payload,
  };
}

// One tote, one order, two zones, telemetry at 0/10/20 — the whole toy
// in miniature, so every expectation below is countable by hand.
const FIXTURE: EventRecord[] = [
  ev(0, "order_placed", { order_id: "SO-1", tote_id: "T1", sku: "SKU-1", qty: 4 }),
  ev(0, "tote_arrived", { tote_id: "T1", zone: "receiving", qty: 4 }),
  ev(15, "tote_departed", { tote_id: "T1", from_zone: "receiving", to_zone: "pack" }),
  ev(20, "tote_arrived", { tote_id: "T1", zone: "pack" }),
  ev(35, "order_shipped", { order_id: "SO-1", tote_id: "T1" }),
  ev(0, "telemetry_read", { sensor: "cold_store", temp_c: 3.2 }),
  ev(10, "telemetry_read", { sensor: "cold_store", temp_c: 4.1 }),
  ev(20, "telemetry_read", { sensor: "cold_store", temp_c: 2.9 }),
  ev(99, "telemetry_read", { sensor: "cold_store", temp_c: 5.5 }), // after every t we test
];

// --- orders -------------------------------------------------------------------

test("orders: absent before placement, in flow after, shipped at the end", () => {
  assert.deepEqual(ordersState(FIXTURE, -1, T0), []);

  const mid = ordersState(FIXTURE, 10, T0);
  assert.equal(mid.length, 1);
  assert.equal(mid[0].status, "in flow");
  assert.equal(mid[0].currentZone, "receiving");

  const late = ordersState(FIXTURE, 18, T0); // departed, not yet arrived at pack
  assert.equal(late[0].currentZone, "receiving"); // last arrival still receives

  const end = ordersState(FIXTURE, 40, T0);
  assert.equal(end[0].status, "shipped");
});

test("orders: current zone tracks the latest arrival, table stays sorted", () => {
  const two = [
    ...FIXTURE,
    ev(1, "order_placed", { order_id: "SO-0", tote_id: "T0", sku: "SKU-0", qty: 1 }),
    ev(1, "tote_arrived", { tote_id: "T0", zone: "receiving" }),
  ];
  const state = ordersState(two, 5, T0);
  assert.deepEqual(
    state.map((o) => o.orderId),
    ["SO-0", "SO-1"], // sorted by id, not by insertion order
  );
});

// --- throughput -----------------------------------------------------------------

test("throughput: counts arrivals, WIP and shipped at any minute", () => {
  assert.deepEqual(throughput(FIXTURE, -1, T0), { shipped: 0, wip: 0, arrivals: 0 });

  const mid = throughput(FIXTURE, 25, T0);
  assert.deepEqual(mid, { shipped: 0, wip: 1, arrivals: 2 });

  const end = throughput(FIXTURE, 40, T0);
  assert.deepEqual(end, { shipped: 1, wip: 0, arrivals: 2 });
});

// --- cold store -------------------------------------------------------------------

test("cold store: series, latest, min and max only include readings at or before t", () => {
  const empty = coldStore(FIXTURE, -1, T0);
  assert.equal(empty.latest, null);
  assert.equal(empty.series.length, 0);

  const at10 = coldStore(FIXTURE, 10, T0);
  assert.deepEqual(at10.series, [3.2, 4.1]);
  assert.equal(at10.latest, 4.1);
  assert.equal(at10.min, 3.2);
  assert.equal(at10.max, 4.1);

  const end = coldStore(FIXTURE, 40, T0);
  assert.deepEqual(end.series, [3.2, 4.1, 2.9]); // the minute-99 read is excluded
  assert.equal(end.min, 2.9);
});

// --- scrub safety -------------------------------------------------------------------

test("panels are scrub-safe: recompute at any t matches the first computation", () => {
  const forward = ordersState(FIXTURE, 25, T0);
  const jumped = ordersState(FIXTURE, 5, T0); // scrub back
  const back = ordersState(FIXTURE, 25, T0); // and forward again
  assert.deepEqual(back, forward);
  assert.notDeepEqual(jumped, forward); // the two minutes really differ
});