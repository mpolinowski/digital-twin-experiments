// KPI strip tiles read fields the /v1/ fold already computed. These tests
// pin the reading contract — including the honest empty states: when the
// twin has nothing, a tile says nothing rather than showing a zero.

import { test } from "node:test";
import assert from "node:assert/strict";

import {
  energyTile,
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
    energy: { available: false, reason: "no energy sidecar configured" },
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

// --- energy: the virtual meter's fold (O1 scope change) -------------------

const METERED = {
  available: true as const,
  kwh: 97.57,
  power_kw_now: 22.0,
  peak_kw: 28.0,
  cost_eur: 23.42,
  tariff_eur_per_kwh: 0.24,
  readings: 17,
  first_at: "2026-12-25T06:15:00",
  last_at: "2026-12-25T10:06:00",
  basis: "modeled — rated power × observed machine state; virtual meter, not measured",
};

test("energy tile shows the meter's kWh with cost, peak, and the modeled label", () => {
  const tile = energyTile(kpis({ energy: METERED }));
  assert.equal(tile.value, "97.6 kWh");
  assert.match(tile.note ?? "", /23\.42 €/);
  assert.match(tile.note ?? "", /peak 28\.0 kW/);
  // The numbers are a virtual meter's estimate — the tile must say so:
  assert.match(tile.note ?? "", /modeled/);
});

test("energy tile without a configured stream shows the fold's reason, not a zero", () => {
  const tile = energyTile(
    kpis({ energy: { available: false, reason: "no energy sidecar configured — start the twin with --energy-log" } }),
  );
  assert.equal(tile.value, null);
  assert.match(tile.note ?? "", /no energy sidecar/);
});

test("energy tile with an early as_of says the readings had not started", () => {
  const tile = energyTile(
    kpis({ energy: { available: false, reason: "no energy readings at or before 2026-12-25T06:05:00" } }),
  );
  assert.equal(tile.value, null);
  assert.match(tile.note ?? "", /at or before/);
});