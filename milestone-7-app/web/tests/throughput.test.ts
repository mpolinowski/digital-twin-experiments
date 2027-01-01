// The windowed throughput chart's PURE half (m8 T4) — spec building and
// tick selection, no DOM. The DOM half (buildChart, the selector's
// change handler) is exercised in the live click-through evidence, the
// same split grammar.ts's tests made. Node 26 strips the types; nothing
// in this file imports DOM code.

import { test } from "node:test";
import assert from "node:assert/strict";

import {
  throughputSpec,
  throughputTicks,
  WINDOWS_FOR_TEST,
} from "../src/charts/throughput.ts";
import { t } from "../src/i18n/index.ts";
import type { ThroughputWindow } from "../src/api/client.ts";

/** A window in the real fold's shape: cumulative ramps over a 06:00
 * start, hand-built from the canonical log's box traffic (received
 * 07:12 = 72 min in; first shipped passes 08:30..08:39 = 150..159 min). */
function rampWindow(minutes: number, step: number): ThroughputWindow {
  const points = [];
  for (let k = 0; k * step <= minutes; k++) {
    const elapsed = k * step;
    const totalMin = 6 * 60 + elapsed; // 06:00 + elapsed, as a stamp
    const hh = String(Math.floor(totalMin / 60)).padStart(2, "0");
    const mm = String(totalMin % 60).padStart(2, "0");
    points.push({
      at: `2026-12-25T${hh}:${mm}:00`,
      minutes: elapsed,
      received: elapsed >= 90 ? 2 : 0,  // 07:12 lands in the first 90-min bucket
      shipped: elapsed >= 150 ? 4 : 0,  // first passes 08:30..08:39
    });
  }
  const endTotal = 6 * 60 + minutes;
  const endStamp = `2026-12-25T${String(Math.floor(endTotal / 60)).padStart(2, "0")}:${String(endTotal % 60).padStart(2, "0")}:00`;
  return { minutes, start: "2026-12-25T06:00:00", end: endStamp, points };
}

const NAMES = { received: "Received", shipped: "Shipped at the gate" };

test("the spec draws both ramps from the fold's own coordinates", () => {
  const win = rampWindow(360, 30);
  const spec = throughputSpec(win, NAMES);

  assert.equal(spec.series.length, 2);
  assert.equal(spec.series[0]!.name, "Received");
  assert.equal(spec.series[1]!.name, "Shipped at the gate");
  // x = the fold's elapsed minutes (no timestamp math in the client),
  // y = the fold's cumulative counts.
  assert.deepEqual(spec.series[0]!.points.map((p) => [p.x, p.y]),
    win.points.map((p) => [p.minutes, p.received]));
  assert.deepEqual(spec.series[1]!.points.map((p) => [p.x, p.y]),
    win.points.map((p) => [p.minutes, p.shipped]));
  // Both series are ACTUALS — solid, never dashed (dashed = plan, §5).
  assert.equal(spec.series[0]!.style, "solid");
  assert.equal(spec.series[1]!.style, "solid");
  // The now-marker sits at the ramp's end — which IS as_of.
  assert.equal(spec.nowX, win.minutes);
  // No limit band: the fold named no honest threshold, and a drawn band
  // would be a fabricated one.
  assert.equal(spec.limits, null);
});

test("the spec is deterministic — same fold in, same spec out", () => {
  // The O2 double-render discipline applied to the pure half: a chart
  // built twice from the same payload is byte-identical, so the shell
  // re-rendering on a feed event never flickers a different picture.
  const win = rampWindow(360, 30);
  assert.deepEqual(throughputSpec(win, NAMES), throughputSpec(win, NAMES));
});

test("ticks name the points' own stamps, end always included", () => {
  const wide = rampWindow(360, 30);       // 13 points -> stride 2
  const ticksWide = throughputTicks(wide);
  assert.equal(ticksWide.labels.length, 7);          // ≤ 8, legible
  assert.equal(ticksWide.x[0], 0);
  assert.equal(ticksWide.x[ticksWide.x.length - 1], wide.minutes); // end named
  // 06:00 start + 360 min = 12:00 — the label reads the stamp's own frame.
  assert.equal(ticksWide.labels[ticksWide.labels.length - 1], "12:00");

  const narrow = rampWindow(30, 5);       // 7 points -> every one labeled
  const ticksNarrow = throughputTicks(narrow);
  assert.equal(ticksNarrow.labels.length, 7);
  assert.equal(ticksNarrow.x[ticksNarrow.x.length - 1], 30);

  const tiny = rampWindow(1, 1);          // 2 points -> both ends
  const ticksTiny = throughputTicks(tiny);
  assert.deepEqual(ticksTiny.x, [0, 1]);
});

test("an empty window's ticks are honestly empty — no fabricated labels", () => {
  // The fold lands buckets+1 points today, so this arm is unreachable
  // in production — but the module's contract is honest-empty, and the
  // crash it used to hit (points[n - 1] on an empty array) was the one
  // lie left in the chart. No points, no labels, nothing invented.
  const empty: ThroughputWindow = {
    minutes: 60,
    start: "2026-12-25T06:00:00",
    end: "2026-12-25T07:00:00",
    points: [],
  };
  assert.deepEqual(throughputTicks(empty), { x: [], labels: [] });
});

test("the selector table pins the backend's declared windows", () => {
  // m4 kpi.THROUGHPUT_WINDOW_MINUTES, pinned here so a contract change
  // on either side fails a suite instead of silently dropping an option.
  assert.deepEqual(WINDOWS_FOR_TEST.map((w) => w.minutes),
    [1440, 360, 60, 30, 10, 1]);
});

test("every selector key resolves — a dynamic family pinned by its own test", () => {
  // The i18n source scan covers static t("literal") calls only; this
  // module's option labels go through a key table. The discipline the
  // scan's comment names: the family is pinned HERE.
  for (const entry of WINDOWS_FOR_TEST) {
    assert.equal(typeof t(entry.key), "string", `key ${entry.key} did not resolve`);
  }
  // The fallback for a window the table doesn't know (a contract
  // change) must render, named by its own number.
  assert.equal(t("throughput.windowMinutes", { minutes: 45 }), "45 min");
});