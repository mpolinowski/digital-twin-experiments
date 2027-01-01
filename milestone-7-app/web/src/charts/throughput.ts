// The windowed throughput chart (m8 T4, roll-in Main 4) — cumulative
// ramps of boxes received and shipped, one selector window at a time.
//
// The fold owns every number: the backend returns all six windows in
// one /v1/kpis payload (24 h / 6 h / 1 h / 30 m / 10 m / 1 m), each
// point carrying its elapsed ``minutes`` from the window's start and
// the stamp's own vocabulary. This module draws what arrived:
//
//   - x = the fold's elapsed minutes (NO timestamp math here — the
//     client computing a clock is the rejected (b) variant of the
//     ruling, and two sources of truth for one fact is how numbers
//     drift);
//   - tick labels = the labeled points' own stamps, read through
//     fmtClock in the plant's naive-UTC frame — never the browser's
//     timezone;
//   - the now-marker sits at the ramp's end, which IS as_of: the last
//     point lands exactly there by construction.
//
// §5's grammar is a vocabulary, not an obligation: no limit band is
// drawn because the data has no honest threshold (the quality panel's
// scoredBlock precedent draws bands the BACKEND named; this fold names
// none). A flat ramp says "the window was quiet" — honest, never a
// fabricated rate.
//
// The pure half (throughputSpec, throughputTicks) is testable without
// a DOM — the same split grammar.ts made for the double-render gate.
// The selector's state is module-level: the shell re-renders on every
// feed event, and a dropped window choice would be chrome lying about
// the operator's last decision.

import { buildChart, type ChartSpec, type Series } from "./grammar.ts";
import { fmtClock } from "../format.ts";
import { t } from "../i18n/index.ts";
import type { KpisResponse, ThroughputWindow } from "../api/client.ts";

/** The quality palette's first two entries — one color per series,
 * drawn from the same vocabulary the rest of the dashboard uses. */
const RECEIVED_COLOR = "#8fb0d9";
const SHIPPED_COLOR = "#7fc8a9";

/** The backend's declared selector contract (m4 kpi.THROUGHPUT_WINDOW_MINUTES),
 * pinned here with its static locale keys so every option label is a
 * build-checked t() literal target — tests/throughput.test.ts asserts
 * each key resolves (the dynamic-family discipline the i18n scan names).
 * Exported as WINDOWS_FOR_TEST: production code reads it through
 * windowLabel(), the test suite pins the contract itself. */
export const WINDOWS_FOR_TEST: ReadonlyArray<{ minutes: number; key: string }> = [
  { minutes: 1440, key: "throughput.window24h" },
  { minutes: 360, key: "throughput.window6h" },
  { minutes: 60, key: "throughput.window1h" },
  { minutes: 30, key: "throughput.window30m" },
  { minutes: 10, key: "throughput.window10m" },
  { minutes: 1, key: "throughput.window1m" },
];

/** The selector's chosen window — module-level so it survives shell
 * re-renders (the default is the widest window: the day's shape first,
 * the zoom a deliberate act). */
let selectedMinutes = 1440;

export interface ThroughputNames {
  received: string;
  shipped: string;
}

/** The chart spec for ONE window — pure, so a double-render gate can
 * assert it twice with no DOM. Names arrive resolved through t() (the
 * grammar's discipline: this module builds geometry, i18n is the
 * caller's business). ``limits`` stays null: the fold named no honest
 * threshold, and a drawn band would be a fabricated one. */
export function throughputSpec(win: ThroughputWindow, names: ThroughputNames): ChartSpec {
  const series: Series[] = [
    {
      name: names.received,
      style: "solid",
      color: RECEIVED_COLOR,
      points: win.points.map((p) => ({ x: p.minutes, y: p.received })),
    },
    {
      name: names.shipped,
      style: "solid",
      color: SHIPPED_COLOR,
      points: win.points.map((p) => ({ x: p.minutes, y: p.shipped })),
    },
  ];
  return { series, limits: null, nowX: win.minutes };
}

/** Tick positions + labels for a window: the labeled points' OWN
 * elapsed minutes and stamps — the fold already did the arithmetic,
 * this only picks which points to name. Stride keeps labels legible
 * (at most 8); a 1-minute window labels both ends. The end is always
 * named: the ramp ends at as_of and the now-marker sits there. */
export function throughputTicks(win: ThroughputWindow): { x: number[]; labels: string[] } {
  const n = win.points.length;
  if (n === 0) {
    // The honest empty: no points, no labels — the chart draws its
    // axes and the fold's basis line, and nothing is fabricated to
    // fill the gap. (The fold lands buckets+1 points today, so this
    // is unreachable in production — the contract is the module's,
    // not the fold's, and a crash on the empty arm would be the one
    // lie left in the chart.)
    return { x: [], labels: [] };
  }
  const stride = n > 8 ? 2 : 1;
  const x: number[] = [];
  const labels: string[] = [];
  for (let i = 0; i < n; i += stride) {
    x.push(win.points[i]!.minutes);
    labels.push(fmtClock(win.points[i]!.at));
  }
  if (x[x.length - 1] !== win.minutes) {
    x.push(win.minutes);
    labels.push(fmtClock(win.points[n - 1]!.at));
  }
  return { x, labels };
}

function windowLabel(minutes: number): string {
  const entry = WINDOWS_FOR_TEST.find((w) => w.minutes === minutes);
  // Known windows carry their static key; a window the fold returned
  // that this module doesn't know (a contract change) still renders —
  // named by its own number, never silently dropped.
  return entry !== undefined ? t(entry.key) : t("throughput.windowMinutes", { minutes });
}

function el(tag: string, className: string, text?: string): HTMLElement {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

/** The chart body: window selector, the ramps, and the fold's own
 * basis line — NO title and no panel chrome. The caller owns the
 * frame: the floor's right rail mounts it as a section beside the
 * temperature readout (Mike's call, 2027-01-01), and the rail's h3
 * names it. Rendered from the SAME /v1/kpis payload the KPI strip is
 * built from (m8 T4 ruling (a): the chart rides WITH the fold) — tile
 * and chart can never disagree about what the twin said, and the
 * floor never fetches a second time. */
export function throughputChart(kpis: KpisResponse): HTMLElement {
  const body = el("div", "throughput-body");

  const fold = kpis.throughput;
  // The chosen window is resolved from the FOLD on every draw — a
  // selector change must never redraw a stale window the payload no
  // longer carries (the fold, not this module, decides what exists).
  let currentMinutes = selectedMinutes;

  const controls = el("div", "throughput-controls");
  const select = document.createElement("select");
  select.className = "throughput-window";
  select.id = "throughput-window";
  for (const w of fold.windows) {
    const opt = document.createElement("option");
    opt.value = String(w.minutes);
    opt.textContent = windowLabel(w.minutes);
    if (w.minutes === currentMinutes) opt.selected = true;
    select.appendChild(opt);
  }
  controls.appendChild(select);
  body.appendChild(controls);

  const chartHost = el("div", "throughput-chart");
  body.appendChild(chartHost);

  const draw = (): void => {
    const win = fold.windows.find((w) => w.minutes === currentMinutes);
    if (win === undefined) {
      // No such window in the payload: an empty chart with axes says
      // "waiting", a missing chart says nothing — so the frame stays
      // and the detail line names the absence.
      chartHost.replaceChildren(
        el("p", "panel-detail", t("throughput.empty")),
      );
      return;
    }
    const ticks = throughputTicks(win);
    chartHost.replaceChildren(
      buildChart(throughputSpec(win, {
        received: t("throughput.seriesReceived"),
        shipped: t("throughput.seriesShipped"),
      }), {
        // Drawn for the rail it lives in: 17.5rem wide (280px), so a
        // 260-wide viewBox renders near 1:1 and the 9px labels stay
        // legible — the old 560-wide frame scaled to half size in the
        // rail and the labels shrank with it.
        width: 260,
        height: 180,
        xTicks: ticks.x,
        xLabels: ticks.labels,
        title: t("throughput.title"),
      }),
    );
  };

  select.addEventListener("change", () => {
    const chosen = Number(select.value);
    if (!fold.windows.some((w) => w.minutes === chosen)) return; // fold said no — stay put
    currentMinutes = chosen;
    selectedMinutes = chosen; // module-level: survives the next shell re-render
    draw();
  });

  draw();

  // The basis line: what the ramps count, where the numbers come from,
  // and what a flat stretch means. Data provenance, visible.
  body.appendChild(
    el("p", "panel-detail",
      `${t("throughput.detail")} ${t("throughput.asOf", { at: fmtClock(fold.as_of) })}`),
  );
  return body;
}