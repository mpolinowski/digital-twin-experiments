// The P1 plan curve's pure brain (O6) — deviation-report facts in, chart
// data out. No DOM, no fetching, no locale: the opener resolves names
// through t() and draws what comes back.
//
// WHY the x axis names boundaries instead of clock hours (the O6
// decision, flagged in the MISSION row): the served deviation report
// carries ONE cumulative minute per contract boundary and NO per-
// boundary timestamp. A clock axis would force the y axis to be an
// unnamed ordinal and would split the unit's real timestamps onto a
// second clock; a boundary axis (ordered by the PLAN's own minutes —
// the contract schedule, data not invention) lets plan (dashed) and
// actual (solid) be read per stage, and the unit's step_passed dots
// land on the same minute scale. §5's "one clock, one axis" governs the
// timeseries vocabulary; this is a comparison chart over a served
// artifact, and the O6 gate names it by exactly that.
//
// MOTION HONESTY: a boundary the report cannot place (plan or actual
// missing) is NAMED in ``skipped``, never drawn on a guessed axis
// position. Both served folds today place all eight; the rule holds
// for whatever arrives next.

import type { DeviationReport } from "../../api/sim.ts";
import type { EventRecord } from "./log.ts";
import { parseAtMs } from "./position.ts";

export interface CurveData {
  /** Flow order — the plan schedule's own order, stable-sorted by
   * minutes with the boundary key breaking ties. */
  boundaries: string[];
  /** Minutes, index-aligned to ``boundaries``. Plan series. */
  plan: number[];
  /** Minutes, index-aligned to ``boundaries``. Actual series. */
  actuals: number[];
  /** Boundaries the report cannot place (missing plan or actual) —
   * rendered as a named gap, never as a hole in the line. */
  skipped: string[];
}

/** The deviation report -> chart data. Keys come from the PLAN (the
 * contract schedule defines the flow); a boundary present only in the
 * actuals has no planned x and is named, not placed. */
export function deviationCurve(report: DeviationReport): CurveData {
  const placed: Array<{ b: string; p: number; a: number }> = [];
  const skipped: string[] = [];

  for (const key of Object.keys(report.plan)) {
    const p = report.plan[key];
    const a = report.actuals_min[key];
    if (typeof p !== "number" || typeof a !== "number") {
      skipped.push(key);
      continue;
    }
    placed.push({ b: key, p, a });
  }
  // Actuals-only keys: no planned x exists — named, never guessed.
  for (const key of Object.keys(report.actuals_min)) {
    if (!(key in report.plan)) skipped.push(key);
  }

  placed.sort((x, y) => x.p - y.p || x.b.localeCompare(y.b));
  return {
    boundaries: placed.map((e) => e.b),
    plan: placed.map((e) => e.p),
    actuals: placed.map((e) => e.a),
    skipped,
  };
}

/** The clean-world test: the fold's own verdict. No findings AND no
 * deltas = the plan held — the chart still draws both series (they
 * coincide; that IS the evidence), and the surface adds the named note. */
export function isCleanReport(report: DeviationReport): boolean {
  return (
    report.findings.length === 0 &&
    Object.keys(report.deltas_min).length === 0
  );
}

/** This unit's own step_passed markers on the curve's minute scale.
 *
 * ``epochMs`` is the fold's minute zero: the deviation report's minutes
 * are measured from the log's BASE_TIME (the process clock both the m1
 * and m5 logs start on), and the served fold's FIRST event sits exactly
 * there — so the earliest event's timestamp IS the epoch, derived from
 * the data rather than hard-coded. A step that is not a served boundary
 * is skipped (named by absence in the report's own key set — there is
 * nowhere on this curve to put it).
 *
 * Returns nothing when the fold has no events: no epoch, no markers,
 * never a fabricated zero. */
export function unitDotPoints(
  passed: EventRecord[],
  curve: CurveData,
  epochMs: number | null,
): Array<{ x: number; y: number }> {
  if (epochMs === null || curve.boundaries.length === 0) return [];
  const out: Array<{ x: number; y: number }> = [];
  for (const ev of passed) {
    const step = ev.payload["step"];
    if (typeof step !== "string") continue;
    const x = curve.boundaries.indexOf(step);
    if (x < 0) continue; // the step is not a boundary of this fold
    const minutes = (parseAtMs(ev.at) - epochMs) / 60_000;
    out.push({ x, y: minutes });
  }
  return out;
}

/** The fold's minute zero: the earliest event's timestamp, or null for
 * an empty fold (callers render the named gap, never a zero epoch). */
export function foldEpochMs(events: EventRecord[]): number | null {
  let min: number | null = null;
  for (const ev of events) {
    const ms = parseAtMs(ev.at);
    if (min === null || ms < min) min = ms;
  }
  return min;
}