// The quality package (O5) — the fold's surface: one panel that renders
// WHAT THE LOG SAYS about the shift's gates, through fold.ts and nothing
// else. Every number on screen is the fold's number; the panel adds no
// arithmetic of its own.
//
// WHAT THIS PACKAGE OWNS:
//   - the quality panel: scored gates on the 0-10 banded chart (m1's own
//     thresholds as dashed limit lines, labelled per value), pass/fail
//     counts for the boolean gates, and the unbanded remainder for models
//     the contract does not name
//   - the findings strip: cited findings render WITH their resolving
//     citations (click -> the log line); uncited claims never render as
//     findings — their count is the honest remainder
//
// WHAT IT DOES NOT DO: no second fetcher. The replay store is the ONE
// canonical log (floor owns the poll); this package reads through it, the
// way orders and P8 do. The live twin serves the M1 run — the fold is
// honest about what that log carries and nothing more (see MISSION O5).

import { t } from "../../i18n/index.ts";
import type {
  Package,
  PanelCtx,
  PanelHandle,
  PanelMount,
} from "../../registry/registry.ts";
import { replay } from "../floor/state.ts";
import { parseAtMs } from "../floor/position.ts";
import {
  buildChart,
  shiftHour,
  shiftStart,
  type Series,
} from "../../charts/grammar.ts";
import {
  GATE_CONDITIONAL_MIN,
  GATE_PASS_MIN,
  foldQuality,
  splitFindings,
  type InspectionFold,
} from "./fold.ts";

function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className?: string,
  text?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className !== undefined) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

/** One color per banded model, deterministic by first appearance — the
 * chart's series names are the models' own ids (data, never chrome). */
const SERIES_COLORS = ["#8fb0d9", "#7fc8a9", "#c9a86c", "#b08fc9", "#8fc9c0"];

export function qualityPackage(): Package {
  return {
    id: "quality",
    panels: [qualityPanel()],
  };
}

function qualityPanel(): PanelMount {
  return {
    id: "quality",
    mount: (host, ctx) => mountQualityPanel(host, ctx),
  };
}

function mountQualityPanel(host: HTMLElement, ctx: PanelCtx): PanelHandle {
  const panel = el("div", "panel panel-quality");
  panel.appendChild(el("div", "panel-title", t("quality.title")));
  const bodyHost = el("div", "quality-body");
  panel.appendChild(bodyHost);
  host.appendChild(panel);

  let disposed = false;

  const render = (): void => {
    if (disposed) return;
    bodyHost.replaceChildren();
    const st = replay.get();

    if (!st.ready) {
      bodyHost.appendChild(el("p", "panel-note", t("quality.pending")));
      return;
    }

    const fold = foldQuality(st.events);
    if (fold.total === 0) {
      bodyHost.appendChild(el("p", "panel-empty", t("quality.noInspections")));
    } else {
      renderGates(bodyHost, fold, st.sim !== null ? st.sim.t0Ms : null);
    }
    renderFindings(bodyHost, st.ready, st.sidecar, st.events, ctx);
  };

  // The replay store notifies on every poll — the panel re-renders from
  // the fresh state, the way the floor panel owns its DOM.
  const unsub = replay.onChange(render);
  render();

  return {
    update: render, // a shell refresh re-reads the store; same path
    destroy: () => {
      disposed = true;
      unsub();
    },
  };
}

// --- the gate sections ---------------------------------------------------------

function renderGates(
  host: HTMLElement,
  fold: ReturnType<typeof foldQuality>,
  t0Ms: number | null,
): void {
  const scored = fold.families.filter(
    (f) => f.family === "graded" && f.scores.length > 0,
  );
  const boolean = fold.families.filter((f) => f.family === "boolean");
  const unbanded = fold.families.filter((f) => f.family === null);

  if (scored.length > 0) {
    host.appendChild(
      el("div", "popup-section-title", t("quality.scoredTitle")),
    );
    host.appendChild(el("p", "panel-note", t("quality.scoredNote")));
    for (const row of scored) {
      host.appendChild(scoredBlock(row, t0Ms));
    }
  }

  if (boolean.length > 0) {
    host.appendChild(
      el("div", "popup-section-title", t("quality.booleanTitle")),
    );
    for (const row of boolean) {
      host.appendChild(countsBlock(row));
    }
  }

  if (unbanded.length > 0) {
    host.appendChild(
      el("div", "popup-section-title", t("quality.unscoredTitle")),
    );
    host.appendChild(el("p", "panel-note", t("quality.unscoredNote")));
    for (const row of unbanded) {
      host.appendChild(countsBlock(row));
    }
  }
}

/** The banded chart + the count line for ONE graded model. The chart
 * needs the shift clock for its axis (the grammar's 0-24h contract) —
 * no clock, no line, only the counts (the floor's cold-chart rule). */
function scoredBlock(row: InspectionFold, t0Ms: number | null): HTMLElement {
  const block = el("div", "quality-block");
  block.appendChild(el("div", "row-title", row.model));

  if (t0Ms !== null) {
    const startMs = shiftStart(t0Ms);
    const series: Series[] = [
      {
        name: row.model,
        style: "solid",
        color: SERIES_COLORS[0] ?? "#8fb0d9",
        points: row.scores.map((s) => ({
          x: shiftHour(parseAtMs(s.at), startMs),
          y: s.score,
        })),
      },
    ];
    block.appendChild(
      buildChart(
        {
          series,
          // m1's own thresholds, labelled per value: "pass >= 7.0" and
          // "conditional >= 5.0" are the contract's words, not this
          // file's opinion (fold.ts pins the constants).
          limits: {
            values: [GATE_PASS_MIN, GATE_CONDITIONAL_MIN],
            labels: [t("quality.bandPass"), t("quality.bandConditional")],
            label: t("quality.scoredTitle"),
          },
        },
        { width: 480, height: 150, title: row.model },
      ),
    );
  }

  block.appendChild(countsLine(row));
  return block;
}

/** The count line for a boolean or unbanded model — never a chart. */
function countsBlock(row: InspectionFold): HTMLElement {
  const block = el("div", "quality-block");
  block.appendChild(el("div", "row-title", row.model));
  block.appendChild(countsLine(row));
  return block;
}

function countsLine(row: InspectionFold): HTMLElement {
  const line = el(
    "p",
    "panel-note quality-counts",
    t("quality.counts", {
      model: row.model,
      pass: row.pass,
      n: row.n,
      conditional: row.conditional,
      fail: row.fail,
      other: row.other,
    }),
  );
  if (row.mean !== null) {
    line.appendChild(
      document.createTextNode(` · ${t("quality.mean", { mean: row.mean.toFixed(1) })}`),
    );
  }
  return line;
}

// --- the findings strip: cited or blocked --------------------------------------

function renderFindings(
  host: HTMLElement,
  ready: boolean,
  sidecar: ReturnType<typeof replay.get>["sidecar"],
  events: ReturnType<typeof replay.get>["events"],
  ctx: PanelCtx,
): void {
  host.appendChild(
    el("div", "popup-section-title", t("quality.findingsTitle")),
  );

  if (!ready) {
    host.appendChild(el("p", "panel-note", t("quality.findingsPending")));
    return;
  }

  if (sidecar.length === 0) {
    // The route's own reason for the emptiness, when it gave one — the
    // live twin serves the M1 run, which wrote no findings sidecar.
    const st = replay.get();
    host.appendChild(
      el("p", "panel-note", st.findingsNote ?? t("quality.noFindings")),
    );
    return;
  }

  const split = splitFindings(sidecar, events);
  if (split.cited.length > 0) {
    host.appendChild(el("p", "panel-note", t("quality.citedNote")));
  }
  for (const { finding, cites } of split.cited) {
    host.appendChild(findingRow(finding, cites, ctx));
  }
  if (split.blocked.length > 0) {
    // Silent dropping would hide data; rendering them would break the
    // gate. The count IS the honest remainder.
    host.appendChild(
      el("p", "panel-warning", t("quality.blocked", { n: split.blocked.length })),
    );
  }
}

function findingRow(
  finding: { finding_id: string; sentence?: string; source?: string; reported_at?: string },
  cites: string[],
  ctx: PanelCtx,
): HTMLElement {
  const row = el("div", "quality-finding");
  const head = el("div", "row-title");
  head.appendChild(
    el("span", "row-id", finding.sentence ?? finding.source ?? finding.finding_id),
  );
  head.appendChild(
    el("span", "row-badge", finding.finding_id),
  );
  if (finding.reported_at !== undefined) {
    head.appendChild(el("span", "row-sub", finding.reported_at));
  }
  row.appendChild(head);

  const citeRow = el("div", "quality-cites");
  for (const id of cites) {
    const chip = el("button", "citation-chip", id);
    chip.type = "button";
    chip.title = t("quality.citationHint");
    chip.addEventListener("click", () => {
      // The deep link: land on the cited line in the event log.
      ctx.openPopup("P7", { eventId: id });
    });
    citeRow.appendChild(chip);
  }
  row.appendChild(citeRow);
  return row;
}