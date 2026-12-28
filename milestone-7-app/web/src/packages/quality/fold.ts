// The quality fold (O5) — PURE over the canonical log. No DOM, no fetch:
// the panel and the tests both read through this, so the numbers on the
// screen are the numbers the suite proves.
//
// THE FAMILY SPLIT (reviewed contract, not inferred from data): m1's
// quality.py declares two gate scales —
//
//   graded   cv_quality, cv_label — 0-10 scores, banded:
//            >= 7.0 pass, 5.0-6.9 conditional, < 5.0 fail (GATE_PASS_MIN /
//            GATE_CONDITIONAL_MIN, the contract's own constants)
//   boolean  cv_cut, cv_box — pass/fail only (score 1.0 = pass). Never
//            plotted on the 0-10 scale: a boolean folded onto a banded
//            axis is a data lie.
//
// A model the contract does not name is COUNTED, never banded and never
// plotted — a novel model is data, and guessing its scale is the kind of
// quiet invention this codebase refuses. The verdict counts come from the
// log's own ``gate`` field (m1's output, as recorded), never recomputed
// from the score.

import type { EventRecord } from "../floor/log.ts";
import type { SidecarFinding } from "../floor/panels.ts";

/** The gate families m1's contract names. Unknown model -> null. */
export type GateFamily = "graded" | "boolean";

export const FAMILY_OF: Record<string, GateFamily> = {
  cv_quality: "graded",
  cv_label: "graded",
  cv_cut: "boolean",
  cv_box: "boolean",
};

// m1 quality.py's own constants — the bands' names, mirrored here so the
// chart's limit lines are the contract's thresholds, not this file's
// opinion. tests/quality.test.ts pins both against the constants above.
export const GATE_PASS_MIN = 7.0;
export const GATE_CONDITIONAL_MIN = 5.0;

/** The log's own verdict vocabulary (m1's gate_band output). Anything
 * else is counted as ``other`` — a novel verdict is data. */
const VERDICTS = ["pass", "conditional", "fail"] as const;

export interface InspectionFold {
  model: string;
  /** null = the contract does not name this family: counted, not banded. */
  family: GateFamily | null;
  n: number;
  /** Graded only: the scores in log order, for the banded chart. */
  scores: Array<{ at: string; score: number }>;
  pass: number;
  conditional: number;
  fail: number;
  other: number;
  /** Graded only; null when no numeric score arrived. */
  mean: number | null;
}

export interface QualityFold {
  /** One row per model family seen, in first-appearance order. */
  families: InspectionFold[];
  total: number;
}

/** The fold — inspection_recorded events in, family rows out. Events that
 * are not inspections are ignored (this fold has one job). */
export function foldQuality(events: readonly EventRecord[]): QualityFold {
  const byModel = new Map<string, InspectionFold>();
  let total = 0;

  for (const ev of events) {
    if (ev.type !== "inspection_recorded") continue;
    const p = ev.payload;
    const model = typeof p["model"] === "string" ? p["model"] : "";
    if (model === "") continue; // an inspection without a model is not data
    total += 1;

    let row = byModel.get(model);
    if (row === undefined) {
      row = {
        model,
        family: FAMILY_OF[model] ?? null,
        n: 0,
        scores: [],
        pass: 0,
        conditional: 0,
        fail: 0,
        other: 0,
        mean: null,
      };
      byModel.set(model, row);
    }
    row.n += 1;

    // The verdict: the log's own word, banded into the contract's
    // vocabulary; anything else lands in `other` (counted, never guessed).
    const verdict = typeof p["gate"] === "string" ? p["gate"] : "";
    if (verdict === "pass") row.pass += 1;
    else if (verdict === "conditional") row.conditional += 1;
    else if (verdict === "fail") row.fail += 1;
    else row.other += 1;

    // The score: graded families carry it onto the chart (numeric only —
    // a missing or non-numeric score is a hole, never a zero).
    if (row.family === "graded" && typeof p["score_total"] === "number") {
      const at = typeof ev.at === "string" ? ev.at : "";
      row.scores.push({ at, score: p["score_total"] });
    }
  }

  const families = [...byModel.values()];
  for (const row of families) {
    if (row.family !== "graded" || row.scores.length === 0) {
      row.mean = null;
      continue;
    }
    const sum = row.scores.reduce((acc, s) => acc + s.score, 0);
    row.mean = sum / row.scores.length;
  }
  return { families, total };
}

// --- findings: citation-first or blocked (O5's erp P4 rule) -----------------

/** The event-id shape the canonical log uses (EV-000091). Loose on
 * purpose: an id that does not RESOLVE is caught by the known-ids check,
 * not by the pattern. */
const EVENT_ID_RE = /^EV-\d{4,}$/;

/** Every string value inside a finding's evidence, one level of
 * dict/list nesting deep — the evidence's own shape, harvested without
 * inventing one. */
function evidenceStrings(value: unknown, depth: number, out: string[]): void {
  if (depth > 2) return;
  if (typeof value === "string") {
    out.push(value);
    return;
  }
  if (Array.isArray(value)) {
    for (const v of value) evidenceStrings(v, depth + 1, out);
    return;
  }
  if (value !== null && typeof value === "object") {
    for (const v of Object.values(value)) evidenceStrings(v, depth + 1, out);
  }
}

/** The finding's evidence ids that RESOLVE against the served log — the
 * citations this finding is allowed to render with. */
export function citedEventIds(
  finding: SidecarFinding,
  knownIds: ReadonlySet<string>,
): string[] {
  const strings: string[] = [];
  evidenceStrings(finding.evidence, 0, strings);
  const hits: string[] = [];
  for (const s of strings) {
    if (EVENT_ID_RE.test(s) && knownIds.has(s) && !hits.includes(s)) {
      hits.push(s);
    }
  }
  return hits;
}

export interface CitedFinding {
  finding: SidecarFinding;
  /** The resolving event ids — the finding's only citation vocabulary. */
  cites: string[];
}

export interface FindingsSplit {
  /** Findings with at least one resolving citation — these render. */
  cited: CitedFinding[];
  /** Claims WITHOUT a resolving citation — blocked. They never render as
   * findings; the panel says how many were blocked (silent dropping would
   * hide data, rendering them would break the gate). */
  blocked: SidecarFinding[];
}

/** The split: cited findings (in sidecar order) vs blocked uncited claims. */
export function splitFindings(
  sidecar: readonly SidecarFinding[],
  events: readonly EventRecord[],
): FindingsSplit {
  const knownIds = new Set<string>();
  for (const ev of events) knownIds.add(ev.event_id);

  const cited: CitedFinding[] = [];
  const blocked: SidecarFinding[] = [];
  for (const f of sidecar) {
    const cites = citedEventIds(f, knownIds);
    if (cites.length > 0) cited.push({ finding: f, cites });
    else blocked.push(f);
  }
  return { cited, blocked };
}
