// O7 — the devices package's pure folds and the pending-placement
// mailbox. No DOM, no fetching: everything here runs under node --test.
// The pop-up surfaces are exercised live in the dev loop (the same
// convention as the rest of the registry).

import { test } from "node:test";
import assert from "node:assert/strict";

import {
  addRecipient,
  buildConfigSkeleton,
  newestFirst,
  parseConfigJson,
  siblingsOf,
  snapToGrid,
  userAddFormValid,
} from "../src/packages/devices/folds.ts";
import {
  getPendingPlacement,
  onPendingPlacementChange,
  setPendingPlacement,
  type PendingPlacement,
} from "../src/devices.ts";
import type {
  DeviceProfile,
  DiscoveredDevice,
  PlacedDevice,
} from "../src/api/client.ts";

// --- fixtures ---------------------------------------------------------------------------

// Deterministic, unique item identities — the folds only COMPARE
// placement_id, never parse it; the UUID shape keeps the fixtures honest
// about what the edge mints. A counter, not a name-derived id, so two
// fixtures of the same device_id still name two items (Mike's ruling:
// identity is the placement, not the device).
let nextItem = 0;

function placed(
  device_id: string,
  room: string | null,
): PlacedDevice {
  nextItem += 1;
  return {
    placement_id: `00000000-0000-4000-8000-${String(nextItem).padStart(12, "0")}`,
    device_id,
    point: { x: 1, y: 1 },
    profile_id: null,
    config: null,
    version: 1,
    room,
    grid_aligned: true,
    inputs_used: [],
    readings: {},
  };
}

function discovered(device_id: string): DiscoveredDevice {
  return {
    device_id,
    discovered_at: "2026-12-29T10:00:00",
    emitter: "m4-emitter",
    metrics: [],
    profile: null,
    unbound: [],
    // T5: no template claimed — the fold's honest default (the seeded
    // devices are born hintless; a claimed template rides the row).
    template_id: null,
    // The fold's honest defaults (m8 T2): no wire has announced this
    // device, so it is unknown, never observed, and holds no readings.
    state: "unknown",
    last_seen: null,
    readings: {},
  };
}

function profile(overrides: Partial<DeviceProfile> = {}): DeviceProfile {
  return {
    id: "cold-store-temp",
    name: "Cold store temperature",
    readouts: [
      { metric: "temp_c", primitive: "float", unit: "degC", min: -20, max: 60 },
    ],
    controls: [],
    ...overrides,
  };
}

// --- newestFirst ------------------------------------------------------------------------

test("newestFirst puts the doc's last discovery on top", () => {
  const doc = [discovered("TMP-01"), discovered("TMP-02"), discovered("TMP-03")];

  const result = newestFirst(doc);

  assert.deepEqual(
    result.map((d) => d.device_id),
    ["TMP-03", "TMP-02", "TMP-01"],
  );
});

test("newestFirst never mutates the shared mailbox doc", () => {
  const doc = [discovered("TMP-01"), discovered("TMP-02")];
  const snapshot = [...doc];

  newestFirst(doc);

  assert.deepEqual(doc, snapshot);
});

// --- siblingsOf ---------------------------------------------------------------------------

test("siblingsOf returns same-room devices without the device itself", () => {
  const all = [
    placed("TMP-01", "cold_store"),
    placed("TMP-02", "cold_store"),
    placed("CAM-01", "dock"),
  ];

  const sibs = siblingsOf(all[0], all);

  assert.deepEqual(
    sibs.map((s) => s.device_id),
    ["TMP-02"],
  );
});

test("siblingsOf sorts by device id, not fold order", () => {
  const all = [
    placed("TMP-09", "cold_store"),
    placed("TMP-02", "cold_store"),
    placed("TMP-05", "cold_store"),
  ];

  const sibs = siblingsOf(all[1], all);

  assert.deepEqual(
    sibs.map((s) => s.device_id),
    ["TMP-05", "TMP-09"],
  );
});

test("siblingsOf of an unplaced-room device is honestly empty", () => {
  const all = [placed("TMP-01", null), placed("TMP-02", null)];

  assert.deepEqual(siblingsOf(all[0], all), []);
});

test("siblingsOf excludes by item UUID — a second item of the same device is a sibling, never itself", () => {
  // Mike's ruling (2026-12-29): a floor item is a placement, not a
  // device. Re-placing a device mints a NEW item with the same
  // device_id — the exclusion must not swallow it as "the same thing".
  const all = [
    placed("TMP-01", "cold_store"),
    placed("TMP-01", "cold_store"),
    placed("TMP-02", "cold_store"),
  ];

  const sibs = siblingsOf(all[0], all);

  // Sorted by device id: the second TMP-01 item, then TMP-02.
  assert.deepEqual(
    sibs.map((s) => s.placement_id),
    [all[1].placement_id, all[2].placement_id],
  );
});

// --- buildConfigSkeleton ------------------------------------------------------------------

test("buildConfigSkeleton pre-fills from the profile's alarm block", () => {
  const p = profile({
    readouts: [
      {
        metric: "temp_c",
        primitive: "float",
        unit: "degC",
        min: -20,
        max: 60,
        alarm: { min: 2, max: 6 },
      },
    ],
  });

  const parsed = JSON.parse(buildConfigSkeleton(p, null)) as {
    conditions: { metric: string; min: number | null; max: number | null }[];
  };

  assert.equal(parsed.conditions.length, 1);
  assert.equal(parsed.conditions[0].metric, "temp_c");
  // The alarm block wins over the readout's wider min/max.
  assert.equal(parsed.conditions[0].min, 2);
  assert.equal(parsed.conditions[0].max, 6);
});

test("buildConfigSkeleton falls back to the readout's min/max when no alarm block", () => {
  const parsed = JSON.parse(
    buildConfigSkeleton(profile(), null),
  ) as {
    conditions: { min: number | null; max: number | null }[];
  };

  assert.equal(parsed.conditions[0].min, -20);
  assert.equal(parsed.conditions[0].max, 60);
});

test("buildConfigSkeleton says null when no range is declared — never invents one", () => {
  const p = profile({
    readouts: [{ metric: "alarm_state", primitive: "str" }],
  });

  const parsed = JSON.parse(buildConfigSkeleton(p, null)) as {
    conditions: { min: number | null; max: number | null }[];
  };

  assert.equal(parsed.conditions[0].min, null);
  assert.equal(parsed.conditions[0].max, null);
});

test("buildConfigSkeleton ships the rule doc's own defaults", () => {
  const parsed = JSON.parse(buildConfigSkeleton(profile(), null)) as {
    conditions: Record<string, unknown>[];
  };

  assert.equal(parsed.conditions[0].severity, "medium");
  assert.equal(parsed.conditions[0].schedule, "always");
  assert.equal(parsed.conditions[0].debounce_seconds, 0);
  assert.deepEqual(parsed.conditions[0].notify, []);
});

test("buildConfigSkeleton of a saved config shows the device's own decisions, not the profile's", () => {
  const existing = { conditions: [{ metric: "temp_c", min: 3, max: 5 }] };

  const result = buildConfigSkeleton(profile(), existing);

  assert.equal(result, JSON.stringify(existing, null, 2));
});

test("buildConfigSkeleton of no profile is an empty conditions list", () => {
  const parsed = JSON.parse(buildConfigSkeleton(null, null)) as {
    conditions: unknown[];
  };

  assert.deepEqual(parsed.conditions, []);
});

// --- parseConfigJson -------------------------------------------------------------------------

test("parseConfigJson accepts an object", () => {
  const result = parseConfigJson('{"conditions": []}');

  assert.equal(result.ok, true);
  if (result.ok) {
    assert.deepEqual(result.value, { conditions: [] });
  }
});

test("parseConfigJson rejects arrays, scalars and null — config is an object, per the edge", () => {
  for (const text of ["[1,2]", "42", '"str"', "null", "true"]) {
    const result = parseConfigJson(text);
    assert.equal(result.ok, false, `should reject: ${text}`);
  }
});

test("parseConfigJson reports malformed JSON in the parse's own words", () => {
  const result = parseConfigJson("{oops");

  assert.equal(result.ok, false);
  if (!result.ok) {
    assert.ok(result.error.length > 0);
  }
});

// --- addRecipient (P11 notify picker, O7 flag #12 tail) --------------------------------------

function twoConditionConfig(): string {
  return JSON.stringify(
    {
      conditions: [
        { metric: "temp_c", min: 2, max: 6, severity: "medium", schedule: "always", debounce_seconds: 0, notify: [] },
        { metric: "psi", min: null, max: null, severity: "medium", schedule: "always", debounce_seconds: 0, notify: [] },
      ],
    },
    null,
    2,
  );
}

test("addRecipient adds the recipient to every condition's notify list, de-duplicated", () => {
  // GIVEN a two-condition config with empty notify lists:
  const result = addRecipient(twoConditionConfig(), "mike");

  // THEN the add lands on both conditions and the textarea re-serializes:
  assert.equal(result.ok, true);
  if (!result.ok) return;
  assert.equal(result.conditions, 2);
  const reparsed = JSON.parse(result.text) as {
    conditions: { metric: string; notify: string[] }[];
  };
  assert.deepEqual(reparsed.conditions.map((c) => c.notify), [
    ["mike"],
    ["mike"],
  ]);
  // AND the conditions' other fields ride through untouched:
  assert.equal(reparsed.conditions[0].metric, "temp_c");
});

test("addRecipient of an already-known recipient is refused in words, not a silent no-op", () => {
  const once = addRecipient(twoConditionConfig(), "mike");
  assert.equal(once.ok, true);
  if (!once.ok) return;

  // GIVEN every condition already lists mike:
  const again = addRecipient(once.text, "mike");

  // THEN the second add is refused with the fold's own words:
  assert.equal(again.ok, false);
  if (again.ok) return;
  assert.match(again.error, /already a recipient/);
});

test("addRecipient touches only the conditions missing the recipient — and reports the count", () => {
  // GIVEN a config where the first condition already hears mike:
  const partial = JSON.stringify({
    conditions: [
      { metric: "temp_c", notify: ["mike"] },
      { metric: "psi", notify: [] },
    ],
  });

  // WHEN mike is added:
  const result = addRecipient(partial, "mike");

  // THEN only the second condition changed, and the count says one:
  assert.equal(result.ok, true);
  if (!result.ok) return;
  assert.equal(result.conditions, 1);
  const reparsed = JSON.parse(result.text) as {
    conditions: { metric: string; notify: string[] }[];
  };
  assert.deepEqual(reparsed.conditions.map((c) => c.notify), [
    ["mike"],
    ["mike"],
  ]);
});

test("addRecipient creates the notify key on a condition that lacks it — the shape carries it", () => {
  const result = addRecipient(
    JSON.stringify({ conditions: [{ metric: "temp_c" }] }),
    "mike",
  );

  assert.equal(result.ok, true);
  if (!result.ok) return;
  const reparsed = JSON.parse(result.text) as {
    conditions: { metric: string; notify: string[] }[];
  };
  assert.deepEqual(reparsed.conditions[0].notify, ["mike"]);
});

test("addRecipient refuses malformed JSON and configs without a conditions list — in words", () => {
  const malformed = addRecipient("{oops", "mike");
  assert.equal(malformed.ok, false);

  const noConditions = addRecipient(JSON.stringify({ other: 1 }), "mike");
  assert.equal(noConditions.ok, false);
  if (noConditions.ok) return;
  assert.match(noConditions.error, /conditions/);
});

// --- snapToGrid ------------------------------------------------------------------------------

test("snapToGrid rounds a point onto the doc's raster", () => {
  assert.deepEqual(snapToGrid(1.13, 2.87, 0.25), { x: 1.25, y: 2.75 });
  assert.deepEqual(snapToGrid(-1.13, -0.11, 0.25), { x: -1.25, y: 0.0 });
});

test("snapToGrid of an on-grid point is the point itself", () => {
  assert.deepEqual(snapToGrid(3.25, -2.5, 0.25), { x: 3.25, y: -2.5 });
});

test("snapToGrid with a non-positive grid lets the point ride through — never divides by it", () => {
  for (const grid of [0, -0.25, Number.NaN]) {
    assert.deepEqual(snapToGrid(1.23, 4.56, grid), { x: 1.23, y: 4.56 });
  }
});

// --- userAddFormValid ------------------------------------------------------------------------

test("userAddFormValid needs a name, a level and a subject", () => {
  assert.equal(userAddFormValid("mira", "engineer", "ops"), true);
  assert.equal(userAddFormValid("  ", "engineer", "ops"), false);
  assert.equal(userAddFormValid("mira", "", "ops"), false);
  assert.equal(userAddFormValid("mira", null, "ops"), false);
  assert.equal(userAddFormValid("mira", "engineer", null), false);
});

// --- pending-placement mailbox --------------------------------------------------------------

test("the pending-placement mailbox starts unarmed and round-trips one arming", () => {
  // Whatever order tests run in, restore the shared module state.
  const before = getPendingPlacement();
  try {
    assert.equal(getPendingPlacement(), null);

    const armed: PendingPlacement = {
      device_id: "TMP-01",
      base_version: 0,
      mode: "place",
    };
    let notified = 0;
    const unsub = onPendingPlacementChange(() => {
      notified += 1;
    });

    setPendingPlacement(armed);
    assert.deepEqual(getPendingPlacement(), armed);
    assert.equal(notified, 1);

    // Arming replaces: one at a time, by design. A move carries the
    // item's UUID (server-minted); a place carries none.
    setPendingPlacement({
      device_id: "TMP-02",
      placement_id: "00000000-0000-4000-8000-000000000001",
      base_version: 2,
      mode: "move",
    });
    assert.equal(getPendingPlacement()?.device_id, "TMP-02");
    assert.equal(notified, 2);

    // The floor's disarm after a pick.
    setPendingPlacement(null);
    assert.equal(getPendingPlacement(), null);
    assert.equal(notified, 3);

    unsub();
    setPendingPlacement(armed);
    assert.equal(notified, 3); // unsubscribed — no more notifications.
    setPendingPlacement(null);
  } finally {
    setPendingPlacement(before);
  }
});