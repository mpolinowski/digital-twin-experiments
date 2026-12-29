// The chart grammar (DESIGN §5) — the O2 criterion "charts per §5 grammar,
// double-render diff empty" lives here for the PURE half: chartGeometry is
// (spec, width, height) in, scales + path strings out, no DOM. buildChart's
// DOM half is exercised in the live click-through evidence, not here.
//
// Node 26 strips the types; nothing in this file imports DOM code.

import { test } from "node:test";
import assert from "node:assert/strict";

import {
  chartGeometry,
  defaultXTicks,
  shiftHour,
  shiftStart,
  type ChartSpec,
} from "../src/charts/grammar.ts";

const SERIES: ChartSpec["series"] = [
  {
    name: "Temp",
    style: "solid",
    color: "#8fb0d9",
    points: [
      { x: 0, y: 3.5 },
      { x: 4, y: 4.2 },
      { x: 8, y: 2.8 },
    ],
  },
];

// The geometry minus its closures: functions are compared by value below.
function comparable(g: ReturnType<typeof chartGeometry>) {
  const { xScale, yScale, ...rest } = g;
  return { rest, sampleX: [xScale(0), xScale(12), xScale(24)], sampleY: [yScale(0), yScale(5)] };
}

test("double render: same spec in, deep-equal geometry out (twice)", () => {
  // The O2 criterion 2 for charts: charts scrub as honestly as the folds
  // that feed them — a second render at the same inputs draws the same
  // lines, down to the last path character.
  const spec: ChartSpec = {
    series: SERIES,
    limits: { values: [2.0, 6.0], label: "band" },
    zeroLine: false,
    nowX: 6,
  };
  const a = comparable(chartGeometry(spec, 560, 180));
  const b = comparable(chartGeometry(spec, 560, 180));
  assert.deepEqual(a, b);
});

test("paths: M at the first point, L after, spec order preserved", () => {
  const g = chartGeometry({ series: SERIES }, 400, 160);
  assert.equal(g.paths.length, 1);
  assert.match(g.paths[0]!, /^M\d+\.\d\d,\d+\.\d\d L\d+\.\d\d,\d+\.\d\d L\d+\.\d\d,\d+\.\d\d$/);
  // Two series -> two paths, in order.
  const g2 = chartGeometry({ series: [...SERIES, { ...SERIES[0]!, name: "Plan", style: "dashed" }] }, 400, 160);
  assert.equal(g2.paths.length, 2);
  assert.equal(g2.paths[0]!, g2.paths[1]!); // same points -> same path
});

test("empty series: the frame renders (0..24 h, padded 0..1 y), paths empty", () => {
  // An empty chart with axes says "waiting"; a missing chart says nothing.
  // The 8% domain padding applies even here, so the y-frame straddles 0..1.
  const g = chartGeometry({ series: [] }, 400, 160);
  assert.equal(g.xMin, 0);
  assert.equal(g.xMax, 24);
  assert.ok(g.yMin < 0 && g.yMax > 1, "y frame covers 0..1 with padding");
  assert.deepEqual(g.paths, []);
  assert.deepEqual(g.limitLines, []);
  assert.equal(g.zeroY, null);
  assert.equal(g.nowX, null);
});

test("empty points in a named series: path is the empty string, not a crash", () => {
  const g = chartGeometry(
    { series: [{ name: "x", style: "solid", color: "#fff", points: [] }] },
    400, 160,
  );
  assert.deepEqual(g.paths, [""]);
});

test("limits widen the y domain and draw one dashed line per value", () => {
  // Data lives in [2.8, 4.2]; the declared band [2.0, 6.0] must contain
  // it entirely — limits widen the domain, data never invents limits.
  const g = chartGeometry(
    { series: SERIES, limits: { values: [2.0, 6.0], label: "Alarm band" } },
    400, 160,
  );
  assert.ok(g.yMin < 2.0, `yMin ${g.yMin} must sit below the lower limit`);
  assert.ok(g.yMax > 6.0, `yMax ${g.yMax} must sit above the upper limit`);
  assert.equal(g.limitLines.length, 2);
  for (const [i, lim] of g.limitLines.entries()) {
    const v = [2.0, 6.0][i]!;
    assert.equal(lim.y, g.yScale(v));
    assert.equal(lim.label, "Alarm band");
  }
});

test("no limits in the response: no limit lines — the grammar is a vocabulary", () => {
  // The clean-shift /v1/alarms carries no limits; a chart without limits
  // renders none. §5 is not an obligation to invent thresholds.
  const g = chartGeometry({ series: SERIES }, 400, 160);
  assert.deepEqual(g.limitLines, []);
  // Data spans 2.8..4.2; with the grammar's 8% padding the top sits ~4.31.
  // The point: nothing stretches the domain toward a band the response
  // never declared (a fabricated 2..6 band would push yMax past 6).
  assert.ok(g.yMax < 6.0, "domain stays the data's own");
});

test("zero line: only when requested AND zero is inside the domain", () => {
  const signed: ChartSpec["series"] = [
    { name: "delta", style: "solid", color: "#fff", points: [{ x: 0, y: -5 }, { x: 4, y: 5 }] },
  ];
  const asked = chartGeometry({ series: signed, zeroLine: true }, 400, 160);
  assert.notEqual(asked.zeroY, null);
  assert.equal(asked.zeroY, asked.yScale(0));

  const notAsked = chartGeometry({ series: signed }, 400, 160);
  assert.equal(notAsked.zeroY, null);

  const allPositive = chartGeometry({ series: SERIES, zeroLine: true }, 400, 160);
  assert.equal(allPositive.zeroY, null, "zero outside the domain draws no line");
});

test("now marker: scaled when given, absent when null/undefined", () => {
  const g = chartGeometry({ series: SERIES, nowX: 6 }, 400, 160);
  assert.equal(g.nowX, g.xScale(6));
  assert.equal(chartGeometry({ series: SERIES, nowX: null }, 400, 160).nowX, null);
  assert.equal(chartGeometry({ series: SERIES }, 400, 160).nowX, null);
});

test("degenerate series: a flat line is padded so it rides no edge", () => {
  const g = chartGeometry(
    { series: [{ name: "flat", style: "solid", color: "#fff", points: [{ x: 0, y: 3 }, { x: 8, y: 3 }] }] },
    400, 160,
  );
  assert.ok(g.yMax > g.yMin);
  const mid = g.yScale(3);
  assert.ok(mid > 10 && mid < 160 - 22, "the flat line sits inside the plot, not on an edge");
});

test("shift axis: one clock for every chart — 00–24 h ticks by default", () => {
  assert.deepEqual(defaultXTicks(), [0, 4, 8, 12, 16, 20, 24]);
});

test("shiftStart floors to the UTC date's midnight; shiftHour is linear from it", () => {
  // 2026-12-25T09:30:00Z (naive-UTC discipline: the factory clock is UTC).
  const at = Date.UTC(2026, 11, 25, 9, 30, 0);
  const start = shiftStart(at);
  assert.equal(start, Date.UTC(2026, 11, 25, 0, 0, 0));
  assert.equal(shiftHour(at, start), 9.5);
  assert.equal(shiftHour(start, start), 0);
});

test("the domain follows the data: x spans the points, not the tick list", () => {
  // Ticks label the axis; the DOMAIN comes from the series (a chart of
  // 06:00–10:06 does not stretch to 24 h and drown in empty space).
  const g = chartGeometry({ series: SERIES }, 400, 160);
  assert.equal(g.xMin, 0);
  assert.equal(g.xMax, 8);
});

// --- O6: the dots style (the P1 plan curve's unit markers) ----------------

const DOTS_SPEC: ChartSpec = {
  series: [
    {
      name: "Plan",
      style: "dashed",
      color: "#8a94a3",
      points: [
        { x: 0, y: 0 },
        { x: 1, y: 10 },
      ],
    },
    {
      name: "Unit steps",
      style: "dots",
      color: "#e0b458",
      points: [
        { x: 0, y: 5 },
        { x: 1, y: 15 },
      ],
    },
  ],
};

test("dots series carry no path — circles, never an invented trajectory", () => {
  // A line through scattered facts would draw a motion the data doesn't
  // carry. The line series still draws; the dots series draws nothing.
  const g = chartGeometry(DOTS_SPEC, 480, 170);
  assert.equal(g.paths.length, 2);
  assert.notEqual(g.paths[0], ""); // dashed plan still draws its path
  assert.equal(g.paths[1], ""); // dots draw no path at all
});

test("dots double-render: same spec in, deep-equal geometry out (twice)", () => {
  // The O2 criterion, extended to the O6 style: a dots chart scrubs as
  // honestly as any other — same inputs, same geometry, twice.
  const a = comparable(chartGeometry(DOTS_SPEC, 480, 170));
  const b = comparable(chartGeometry(DOTS_SPEC, 480, 170));
  assert.deepEqual(a, b);
});

test("the dots style does not bend the domain — the axes stay the data's", () => {
  // Adding a dots series widens nothing the points don't already span:
  // plan and dots share the same x range here, so the domain is 0..1.
  const g = chartGeometry(DOTS_SPEC, 480, 170);
  assert.equal(g.xMin, 0);
  assert.equal(g.xMax, 1);
});