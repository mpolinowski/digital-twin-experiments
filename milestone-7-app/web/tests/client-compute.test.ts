// The client-compute probe (m8 T4) — "computed from the fold, never the
// client."
//
// The probe LOOKS for a client-side counting path in the fulfillment tile
// and the throughput chart, and it must FAIL: no path exists. The only way
// to count boxes client-side is to touch the raw event vocabulary
// (box_in / box_out / inspection_recorded / entity_created) — the T4
// surface carries none of it, and pulls no data of its own (no fetch, no
// XHR): the numbers arrive pre-computed in the /v1/kpis payload, and the
// modules only pick fields and draw geometry. Two sources of truth for one
// fact is how numbers drift — rejected in m7 (the windowed-count option
// (b)), stays rejected here.
//
// The scan is proven against a fixture FIRST: a probe that passes
// vacuously is worse than no probe, so the positive control runs before
// the surface is trusted.
//
// Scope: the floor package (src/packages/floor/) folds its OWN event
// stream for the 3D twin's gate rows — m2/m3 sign-off, and its rising
// counter is flagged for Mike (TP-row-stays). The KPI strip's contract is
// fold-only; the floor's is a separate, signed surface. The probe pins the
// strip, not the floor.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const SRC = join(dirname(fileURLToPath(import.meta.url)), "..", "src");

/** The raw box-event vocabulary a client-side count would have to touch. */
const RAW_BOX_VOCABULARY = [
  "box_in",
  "box_out",
  "inspection_recorded",
  "entity_created",
] as const;

/** The data-pulling surface: a module that fetches is a module that could
 * compute for itself. (Route strings in comments are not pulls — the
 * import-graph gate already restricts what these modules may import;
 * this probe pins the logic.) */
const DATA_PULL = ["fetch(", "XMLHttpRequest"] as const;

/** The scanner: which needles a source text carries. Pure, so the
 * fixture control below exercises the SAME function the surface scan
 * uses — a broken scanner cannot hide behind a clean surface. */
function scanSource(src: string, needles: readonly string[]): string[] {
  return needles.filter((needle) => src.includes(needle));
}

const T4_SURFACES = ["kpi.ts", "charts/throughput.ts"] as const;

test("the probe's scan finds what it looks for — the fixture control", () => {
  // Positive control: a source carrying the vocabulary MUST produce hits,
  // or every empty result below would be meaningless.
  const dirty = [
    "const boxes = events.filter((e) => e.kind === 'box_in');",
    "inspection_recorded entity_created",
    "const r = await fetch('/v1/events');",
  ].join("\n");
  assert.deepEqual(
    scanSource(dirty, RAW_BOX_VOCABULARY),
    ["box_in", "inspection_recorded", "entity_created"],
    "the scanner must name every needle it finds",
  );
  assert.deepEqual(
    scanSource(dirty, DATA_PULL),
    ["fetch("],
    "the scanner must see the pull surface",
  );
  // Negative control: clean text produces nothing.
  assert.deepEqual(scanSource("ratio.toFixed(1)", RAW_BOX_VOCABULARY), []);
});

test("client-compute probe: the T4 surface touches no raw box vocabulary", () => {
  // The finding, stated as the contract requires: a client-side counting
  // path does NOT exist in the fulfillment tile or the throughput chart.
  const findings: string[] = [];
  for (const rel of T4_SURFACES) {
    const hits = scanSource(readFileSync(join(SRC, rel), "utf8"), RAW_BOX_VOCABULARY);
    if (hits.length > 0) {
      findings.push(`${rel} -> ${hits.join(", ")}`);
    }
  }
  assert.deepEqual(
    findings,
    [],
    "client-side box counting reappeared — the fold computes, the client " +
      "renders (m8 T4). Move the math back into the backend fold.",
  );
});

test("client-compute probe: the T4 surface pulls no data of its own", () => {
  // The modules receive payloads (the shell hands them the /v1/kpis
  // response); a fetch inside them would be a second source of truth.
  const findings: string[] = [];
  for (const rel of T4_SURFACES) {
    const hits = scanSource(readFileSync(join(SRC, rel), "utf8"), DATA_PULL);
    if (hits.length > 0) {
      findings.push(`${rel} -> ${hits.join(", ")}`);
    }
  }
  assert.deepEqual(findings, []);
});