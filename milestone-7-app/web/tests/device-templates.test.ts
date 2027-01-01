// The device template vocabulary (m9 T4) — the SURFACE's reads of the
// registry. The Python loader (milestone-9-app's template_registry.py)
// is the validator at the stack's doors; this test pins what the
// surface does with the SAME seed files: hint resolution (all four
// hints, undefined = the profile path renders), the zone coding
// ([from, to) — a boundary rides the UPPER band; below the first band
// or no zones: undefined, never clamped), the unit lookup (template-
// first, the caller's fallback answers), and the lookups (unknown id
// or profile: undefined, never a guess).
//
// The parity side (template vs profile facts, the pinned wire
// divergences) lives in the Python suite; the wire oracle is the m8
// suite, which rides unmodified.

import { test } from "node:test";
import assert from "node:assert/strict";

import {
  allTemplates,
  readoutHint,
  templateForId,
  templateForProfile,
  unitFor,
  zoneFor,
} from "../src/device-templates.ts";

const SEED_IDS = [
  "temperature", "vibration", "humidity", "pressure",
  "energy", "camera", "generic",
];

test("the registry carries all seven seeds, ids unique", () => {
  const ids = allTemplates().map((t) => t.template_id);
  assert.equal(ids.length, 7);
  assert.equal(new Set(ids).size, 7);
  for (const expected of SEED_IDS) {
    assert.ok(ids.includes(expected), `seed ${expected} missing`);
  }
});

test("every readout hint resolves — all four are carried", () => {
  const hints = new Set(allTemplates().map((t) => t.readout));
  assert.deepEqual(
    [...hints].sort(),
    ["gauge", "jpeg", "sparkline", "table"],
  );
  // No template: no hint — the profile-driven render path runs
  // exactly as it did before the registry existed.
  assert.equal(readoutHint(undefined), undefined);
  assert.equal(readoutHint(templateForId("temperature")), "sparkline");
  assert.equal(readoutHint(templateForId("humidity")), "gauge");
  assert.equal(readoutHint(templateForId("camera")), "jpeg");
  assert.equal(readoutHint(templateForId("generic")), "table");
});

test("zone coding: [from, to) — a boundary rides the UPPER band", () => {
  const vib = templateForId("vibration");
  assert.ok(vib !== undefined);
  const metric = vib.metrics.find((m) => m.id === "vibration");
  assert.ok(metric !== undefined && metric.zones !== undefined);
  const zones = metric.zones;
  // The ISO 20816 boundaries the template carries (borrowed schema,
  // not certification — the standard_ref names the absence).
  assert.equal(zoneFor(zones, 0.5)?.id, "A");
  assert.equal(zoneFor(zones, 1.39)?.id, "A");
  assert.equal(zoneFor(zones, 1.4)?.id, "B"); // ON the boundary: the stricter band
  assert.equal(zoneFor(zones, 2.79)?.id, "B");
  assert.equal(zoneFor(zones, 2.8)?.id, "C");
  assert.equal(zoneFor(zones, 4.49)?.id, "C");
  assert.equal(zoneFor(zones, 4.5)?.id, "D");
  assert.equal(zoneFor(zones, 999)?.id, "D"); // the open zone says "beyond"
  // The last band is open-ended — it cannot say "beyond" any other way.
  assert.equal(zones.at(-1)?.to, null);
});

test("zone coding: no zones, or below the first band — undefined, never clamped", () => {
  assert.equal(zoneFor(undefined, 5), undefined);
  const synthetic = [{ id: "hi", from: 10, to: null, label: "hi" }];
  // Below the first band: an honest absence — a reading is never
  // clamped into a band it doesn't belong to.
  assert.equal(zoneFor(synthetic, 5), undefined);
  assert.equal(zoneFor(synthetic, 10)?.id, "hi");
});

test("unit lookup: template-first, the caller's fallback answers", () => {
  const temp = templateForId("temperature");
  assert.ok(temp !== undefined);
  assert.equal(unitFor(temp, "temp_c", ""), "degC");
  // Unknown metric: the fallback answers (the profile's own vocabulary).
  assert.equal(unitFor(temp, "no-such-metric", "bar"), "bar");
  // No template: the fallback answers — byte-identical to the pre-
  // registry path.
  assert.equal(unitFor(undefined, "temp_c", "degC"), "degC");
  // The camera's metrics carry NO unit on the wire — the key is
  // OMITTED (not empty), so the fallback (the profile's "") answers.
  const cam = templateForId("camera");
  assert.ok(cam !== undefined);
  assert.equal(unitFor(cam, "snapshot", ""), "");
});

test("lookups: known ids and profiles resolve; unknown is undefined, never a guess", () => {
  assert.equal(templateForId("camera")?.template_id, "camera");
  assert.equal(templateForId("no-such-template"), undefined);
  assert.equal(
    templateForProfile("cold-store-temp")?.template_id, "temperature");
  assert.equal(
    templateForProfile("work-center-vibration")?.template_id, "vibration");
  assert.equal(
    templateForProfile("vision-cam")?.template_id, "camera");
  assert.equal(templateForProfile("no-such-profile"), undefined);
  // The placement-less templates answer for no profile — the honest
  // absence (no floor tile, no P10 row through a template).
  for (const bare of ["humidity", "pressure", "energy", "generic"]) {
    assert.equal(templateForId(bare)?.placement_profile, null);
  }
});

test("every placed template covers its profile's metrics", () => {
  // The P10 row list is profile-driven — a template that misses a
  // profile metric renders that row through the fallback alone. The
  // seed facts, pinned (the Python suite pins the same coverage against
  // the live profiles).
  const expected: Record<string, string[]> = {
    "cold-store-temp": ["temp_c"],
    "work-center-vibration": ["vibration", "status"],
    "vision-cam": ["snapshot", "alarm_state", "trigger_count"],
  };
  for (const [profileId, metrics] of Object.entries(expected)) {
    const tpl = templateForProfile(profileId);
    assert.ok(tpl !== undefined, `${profileId} has no template`);
    const declared = tpl.metrics.map((m) => m.id);
    for (const metric of metrics) {
      assert.ok(declared.includes(metric),
        `${tpl.template_id} misses profile metric ${metric}`);
    }
  }
});