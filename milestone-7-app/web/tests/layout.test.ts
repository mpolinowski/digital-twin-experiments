// Layout boundary tests: validateLayout() is the gate between layout.json
// and the render loop. A bad hand-edit must fail HERE, loudly, not as a
// NaN anchor or an unknown-zone throw inside the frame loop (REVIEW.md).

import { test } from "node:test";
import assert from "node:assert/strict";

import { validateLayout } from "../src/packages/floor/layout.ts";

function validLayout(): Record<string, unknown> {
  return {
    zones: [
      { id: "cut", x: -9, y: 0, color: "#aaa" },
      { id: "pack", x: 3, y: 0, color: "#aaa" },
    ],
    kindColors: { can: "#c8a000" },
    stepZone: { cut: "cut", packing: "pack" },
    jitterExtent: 0.3,
    floor: {
      rooms: [
        { id: "r1", x0: 0, y0: 0, x1: 10, y1: 10, color: "#eee", label: "R1", steps: "cut" },
      ],
      doors: [{ a: "r1", b: "r1", x: 5, y: 0 }],
      doorWidth: 1,
      conveyor: [{ x: 0, y: 0 }],
    },
  };
}

test("a well-formed layout passes validation untouched", () => {
  const raw = validLayout();
  const layout = validateLayout(raw);
  assert.equal(layout.zones.length, 2);
  assert.equal(layout.stepZone.packing, "pack");
});

test("a zone with a non-finite anchor fails at the boundary, not in the render loop", () => {
  const raw = validLayout();
  (raw.zones as Record<string, unknown>[])[1].x = Number.NaN;
  assert.throws(() => validateLayout(raw), /non-finite anchor/);
});

test("a zone without an id fails loudly", () => {
  const raw = validLayout();
  delete (raw.zones as Record<string, unknown>[])[0].id;
  assert.throws(() => validateLayout(raw), /zone without id/);
});

test("a step routed to an unknown zone fails instead of throwing per-frame", () => {
  const raw = validLayout();
  (raw.stepZone as Record<string, unknown>).packing = "warehous";
  assert.throws(() => validateLayout(raw), /unknown zone warehous/);
});
