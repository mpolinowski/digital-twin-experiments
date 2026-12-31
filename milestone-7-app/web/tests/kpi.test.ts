// KPI strip tiles read fields the /v1/ fold already computed. These tests
// pin the reading contract — including the honest empty states: when the
// twin has nothing, a tile says nothing rather than showing a zero.

import { test } from "node:test";
import assert from "node:assert/strict";

import {
  fulfillmentTile,
  oeeTile,
  cycleTile,
  wipAgeTile,
  gatePassTile,
} from "../src/kpi.ts";
import type { KpisResponse } from "../src/api/client.ts";

function kpis(overrides: Partial<KpisResponse> = {}): KpisResponse {
  return {
    as_of: "2026-12-25T09:00:00",
    cycle: {
      per_step: {},
      order: {
        first_material_at: "2026-12-25T07:12:00",
        shipped_at: "2026-12-25T09:50:00",
        cycle_closed_at: "2026-12-25T10:06:00",
        production_minutes: 158,
        order_minutes: 174,
      },
    },
    wip: { as_of: "2026-12-25T09:00:00", count: 0, oldest: null, entities: [] },
    gates: { per_step: {}, overall: { passed: 0, total: 0, rate: 0 } },
    oee: { availability: 1, performance: 1, quality: 1, oee: 1 },
    // Energy stays in the payload (m4 sidecar consumers) but left the
    // strip in m8 T4 — the tile moved on, the fold did not.
    energy: { available: false, reason: "no energy sidecar configured" },
    fulfillment: { available: false, reason: "no boxes received yet" },
    throughput: { as_of: "2026-12-25T09:00:00", windows: [] },
    events: 263,
    ...overrides,
  };
}

test("OEE tile shows the fold's number with its three factors", () => {
  const tile = oeeTile(
    kpis({ oee: { availability: 0.9, performance: 0.8, quality: 1, oee: 0.72 } }),
  );
  assert.equal(tile.value, "72.0%");
  assert.match(tile.note ?? "", /A 90%/);
  assert.match(tile.note ?? "", /P 80%/);
});

test("OEE tile with a null fold shows the fold's own reason, not a guess", () => {
  const tile = oeeTile(
    kpis({
      oee: {
        availability: null,
        performance: null,
        quality: null,
        oee: null,
        reason: "no production window (missing first material event or order_shipped)",
      },
    }),
  );
  assert.equal(tile.value, null);
  assert.match(tile.note ?? "", /no production window/);
});

test("cycle tile shows the order's own minutes, production as context", () => {
  const tile = cycleTile(kpis());
  assert.equal(tile.value, "2 h 54 min");
  assert.equal(tile.note, "2 h 38 min production");
});

test("cycle tile with an unclosed cycle says nothing (no fabricated value)", () => {
  const tile = cycleTile(
    kpis({
      cycle: {
        per_step: {},
        order: {
          first_material_at: "2026-12-25T07:12:00",
          shipped_at: null,
          cycle_closed_at: null,
          production_minutes: null,
          order_minutes: null,
        },
      },
    }),
  );
  assert.equal(tile.value, null);
});

test("WIP age tile uses the fold's oldest entity", () => {
  const tile = wipAgeTile(
    kpis({
      wip: {
        as_of: "2026-12-25T09:00:00",
        count: 2,
        oldest: { entity_id: "BOXIN-01", age_minutes: 48 },
        entities: [],
      },
    }),
  );
  assert.equal(tile.value, "48 min");
  assert.equal(tile.note, "2 in work");
});

test("empty WIP renders no value, not '0 min'", () => {
  const tile = wipAgeTile(kpis());
  assert.equal(tile.value, null);
});

test("gate tile shows rate and the passed/total evidence", () => {
  const tile = gatePassTile(
    kpis({ gates: { per_step: {}, overall: { passed: 80, total: 80, rate: 1 } } }),
  );
  assert.equal(tile.value, "100%");
  assert.equal(tile.note, "80/80 gates");
});

test("zero gates render no value (nothing passed yet is not 0%)", () => {
  const tile = gatePassTile(kpis());
  assert.equal(tile.value, null);
});

// --- material fulfillment: the replaced Energy Today tile (m8 T4) ---------
// Mike's metric: boxes shipped at the gate ÷ boxes received, computed by
// the backend fold. These tests MOVED with the tile (the evidence
// contract says "move, not deleted") — the energy fold's own coverage
// lives in the m4 pytest suite, where the fold lives.

const FULFILLED = {
  available: true as const,
  ratio: 2.0,
  received: 2,
  shipped: 4,
  basis:
    "material fulfillment — box_out entities that passed an inspection gate ÷ box_in entities received; single-order contract; a ratio above 1.0 is possible — finished boxes and raw-material boxes are different units, and emergency stock is not counted as received",
  first_at: "2026-12-25T07:12:00",
  last_at: "2026-12-25T08:39:00",
};

test("fulfillment tile shows the fold's ratio with the shipped/received counts", () => {
  const tile = fulfillmentTile(kpis({ fulfillment: FULFILLED }));
  assert.equal(tile.value, "2.0×");
  assert.equal(tile.note, "4 shipped / 2 received");
});

test("fulfillment tile without a denominator shows the fold's reason, not a zero", () => {
  const tile = fulfillmentTile(
    kpis({
      fulfillment: {
        available: false,
        reason: "no boxes received yet — fulfillment has no denominator",
      },
    }),
  );
  assert.equal(tile.value, null);
  assert.match(tile.note ?? "", /no denominator/);
});

test("fulfillment tile with shipped boxes but no received ones names the situation", () => {
  // The reason is data, not decoration: the operator must be able to
  // tell "nothing happened" from "material shipped without a recorded
  // receipt" — the fold's own words carry that distinction.
  const tile = fulfillmentTile(
    kpis({
      fulfillment: {
        available: false,
        reason: "no boxes received yet — fulfillment has no denominator — 1 box(es) shipped so far",
      },
    }),
  );
  assert.equal(tile.value, null);
  assert.match(tile.note ?? "", /1 box\(es\) shipped/);
});