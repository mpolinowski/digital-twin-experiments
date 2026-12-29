// The chart language (DESIGN §5) — one grammar, every chart in this app:
//
//   solid line      = actual
//   dashed line     = plan/target (only when a plan exists — never invented)
//   horizontal dashed = limit bands (thresholds the BACKEND declares; a
//                       chart without limits renders none, §5 is a
//                       vocabulary, not an obligation)
//   zero line       = when signed quantities exist
//   vertical red    = now — elapsed vs future is never ambiguous
//   shift axis 00–24 h — one clock, one axis, every chart
//   legend always visible, series named in plain language
//
// Split for testability: chartGeometry() is PURE (series + options in,
// path strings and scales out — no DOM, asserted by tests/grammar.test.ts);
// buildChart() turns that geometry into an <svg>. Every value the charts
// draw is a fold over (events, t) or a limit the backend named — nothing
// here fabricates a number (motion-honest).

export type Point = { x: number; y: number };

export interface Series {
  /** Plain-language legend name — already resolved through t() by the
   * caller; this module never touches i18n. */
  name: string;
  points: Point[];
  /** solid = actual, dashed = plan (§5), dots = scattered facts (the P1
   * plan curve's per-unit step markers, O6). Dots draw circles, never a
   * line: a path through them would invent a trajectory the data
   * doesn't carry. Additive — charts without dots render as before. */
  style: "solid" | "dashed" | "dots";
  color: string;
}

export interface ChartLimits {
  values: number[];
  /** Plain-language label for the band (legend + title attr). */
  label: string;
  /** Optional per-value labels — same length as ``values``, one per line.
   * For contracts that name their thresholds differently (m1's gate bands:
   * "pass ≥ 7.0" vs "conditional ≥ 5.0"); falls back to ``label`` per
   * line. Additive: charts without it render exactly as before (O5). */
  labels?: string[];
}

export interface ChartSpec {
  series: Series[];
  limits?: ChartLimits | null;
  zeroLine?: boolean;
  /** The now-marker's x (shift-axis units). null = no marker. */
  nowX?: number | null;
  /** Shift-axis tick positions (hours, 0..24). */
  xTicks?: number[];
}

export interface ChartGeometry {
  width: number;
  height: number;
  xMin: number;
  xMax: number;
  yMin: number;
  yMax: number;
  /** SVG path per series, in spec order. Empty series -> "". */
  paths: string[];
  /** Horizontal dashed limit lines (y px + label), only when limits given. */
  limitLines: Array<{ y: number; label: string }>;
  /** Zero line y px, or null when not requested / zero not in domain. */
  zeroY: number | null;
  /** Now marker x px, or null. */
  nowX: number | null;
  xScale: (v: number) => number;
  yScale: (v: number) => number;
}

const PAD = { left: 34, right: 10, top: 10, bottom: 22 };

/** The shift-axis ticks: 00–24 h, every 4 h (one label per third of the
 * day — dense enough to read elapsed, sparse enough to stay legible). */
export function defaultXTicks(): number[] {
  return [0, 4, 8, 12, 16, 20, 24];
}

/**
 * PURE geometry — the whole grammar minus the DOM. The double-render gate
 * (O2 criterion 2) asserts this twice at the same inputs and deep-equals
 * the results: charts scrub as honestly as the folds that feed them.
 */
export function chartGeometry(spec: ChartSpec, width: number, height: number): ChartGeometry {
  // --- domain: data first, limits widen it, never the reverse ---------------
  let xMin = Number.POSITIVE_INFINITY;
  let xMax = Number.NEGATIVE_INFINITY;
  let yMin = Number.POSITIVE_INFINITY;
  let yMax = Number.NEGATIVE_INFINITY;
  for (const s of spec.series) {
    for (const p of s.points) {
      if (p.x < xMin) xMin = p.x;
      if (p.x > xMax) xMax = p.x;
      if (p.y < yMin) yMin = p.y;
      if (p.y > yMax) yMax = p.y;
    }
  }
  if (spec.limits !== undefined && spec.limits !== null) {
    for (const v of spec.limits.values) {
      if (v < yMin) yMin = v;
      if (v > yMax) yMax = v;
    }
  }
  // No data at all: the grammar still renders its frame (0..24 h, 0..1 y)
  // — an empty chart with axes says "waiting", a missing chart says
  // nothing. x domain is ALWAYS the shift axis (§5): elapsed vs future
  // comes from the same clock every chart shares.
  if (!Number.isFinite(xMin)) {
    xMin = 0;
    xMax = 24;
  }
  if (!Number.isFinite(yMin)) {
    yMin = 0;
    yMax = 1;
  }
  // Degenerate series (one point / flat line): pad so the line is visible
  // instead of riding an edge.
  if (yMax === yMin) {
    yMin -= 0.5;
    yMax += 0.5;
  }
  const yPad = (yMax - yMin) * 0.08;
  yMin -= yPad;
  yMax += yPad;

  const plotW = width - PAD.left - PAD.right;
  const plotH = height - PAD.top - PAD.bottom;
  const xScale = (v: number): number => PAD.left + ((v - xMin) / (xMax - xMin)) * plotW;
  const yScale = (v: number): number => PAD.top + (1 - (v - yMin) / (yMax - yMin)) * plotH;

  const paths = spec.series.map((s) =>
    // Dots series carry no path — buildChart draws circles instead (a
    // line through scattered facts would invent a trajectory).
    s.style === "dots"
      ? ""
      : s.points
          .map((p, i) => `${i === 0 ? "M" : "L"}${xScale(p.x).toFixed(2)},${yScale(p.y).toFixed(2)}`)
          .join(" "),
  );

  const limitLines =
    spec.limits !== undefined && spec.limits !== null
      ? spec.limits.values.map((v, i) => ({
          y: yScale(v),
          label: spec.limits!.labels?.[i] ?? spec.limits!.label,
        }))
      : [];

  const zeroY = spec.zeroLine === true && yMin < 0 && yMax > 0 ? yScale(0) : null;
  const nowX = spec.nowX !== undefined && spec.nowX !== null ? xScale(spec.nowX) : null;

  return {
    width,
    height,
    xMin,
    xMax,
    yMin,
    yMax,
    paths,
    limitLines,
    zeroY,
    nowX,
    xScale,
    yScale,
  };
}

const SVG_NS = "http://www.w3.org/2000/svg";

function svgEl(tag: string, attrs: Record<string, string | number>, text?: string): SVGElement {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, String(v));
  if (text !== undefined) el.textContent = text;
  return el;
}

/** Hour label for the shift axis: 4 -> "04", 0 -> "00". */
function hourLabel(h: number): string {
  return `${String(Math.round(h)).padStart(2, "0")}`;
}

/**
 * DOM instantiation: the pure geometry above, drawn. The dashboard behind
 * stays visible — charts are panels' bodies, never overlays.
 */
export function buildChart(
  spec: ChartSpec,
  opts: {
    width?: number;
    height?: number;
    xTicks?: number[];
    /** Per-tick labels, index-aligned to ``xTicks`` (O6): for charts
     * whose x axis names ORDERED CATEGORIES instead of clock hours —
     * the P1 plan-vs-actual curve's flow boundaries. Absent = hour
     * labels, byte-identical to before (the ChartLimits.labels
     * precedent: additive, never a rewrite). */
    xLabels?: string[];
    title?: string;
  } = {},
): SVGSVGElement {
  const width = opts.width ?? 560;
  const height = opts.height ?? 180;
  const xTicks = opts.xTicks ?? defaultXTicks();
  const g = chartGeometry(spec, width, height);

  const svg = svgEl("svg", {
    viewBox: `0 0 ${width} ${height}`,
    width: "100%",
    height: String(height),
    class: "chart",
    role: "img",
  }) as SVGSVGElement;
  if (opts.title !== undefined) {
    svg.setAttribute("aria-label", opts.title);
  }

  // Frame: baseline + left axis.
  const plotBottom = height - PAD.bottom;
  svg.appendChild(
    svgEl("line", {
      x1: PAD.left, y1: plotBottom, x2: width - PAD.right, y2: plotBottom,
      stroke: "#3a4150", "stroke-width": 1,
    }),
  );

  // Shift axis 00–24 h (§5): one clock, one axis. A chart whose x axis
  // names ORDERED CATEGORIES instead of clock hours (O6's plan curve)
  // passes xLabels — same ticks, same geometry, named differently; the
  // labels are data (boundary keys), resolved by the caller, never here.
  xTicks.forEach((h, i) => {
    const x = g.xScale(h);
    svg.appendChild(
      svgEl("line", {
        x1: x, y1: plotBottom, x2: x, y2: plotBottom + 4,
        stroke: "#3a4150", "stroke-width": 1,
      }),
    );
    svg.appendChild(
      svgEl("text", {
        x, y: plotBottom + 15, "text-anchor": "middle",
        fill: "#8a94a3", "font-size": 9,
      }, opts.xLabels?.[i] ?? hourLabel(h)),
    );
  });

  // Zero line (signed quantities only).
  if (g.zeroY !== null) {
    svg.appendChild(
      svgEl("line", {
        x1: PAD.left, y1: g.zeroY, x2: width - PAD.right, y2: g.zeroY,
        stroke: "#4a5260", "stroke-width": 1, "stroke-dasharray": "1 3",
      }),
    );
  }

  // Horizontal dashed limit lines — only when the backend named limits.
  for (const lim of g.limitLines) {
    const line = svgEl("line", {
      x1: PAD.left, y1: lim.y, x2: width - PAD.right, y2: lim.y,
      stroke: "#d97f7f", "stroke-width": 1, "stroke-dasharray": "5 3",
    });
    line.appendChild(svgEl("title", {}, lim.label));
    svg.appendChild(line);
    svg.appendChild(
      svgEl("text", {
        x: width - PAD.right - 2, y: lim.y - 3, "text-anchor": "end",
        fill: "#d97f7f", "font-size": 9,
      }, lim.label),
    );
  }

  // Series: solid = actual, dashed = plan, dots = scattered facts (O6).
  spec.series.forEach((s, i) => {
    if (s.style === "dots") {
      for (const p of s.points) {
        const dot = svgEl("circle", {
          cx: g.xScale(p.x),
          cy: g.yScale(p.y),
          r: 2.5,
          fill: s.color,
        });
        // The tooltip names the category, not the index — the index is
        // geometry, the label is data.
        dot.appendChild(
          svgEl("title", {}, `${s.name} · ${opts.xLabels?.[p.x] ?? p.x}`),
        );
        svg.appendChild(dot);
      }
      return;
    }
    if (g.paths[i] === "") return;
    const path = svgEl("path", {
      d: g.paths[i],
      fill: "none",
      stroke: s.color,
      "stroke-width": 1.5,
    });
    if (s.style === "dashed") path.setAttribute("stroke-dasharray", "6 4");
    svg.appendChild(path);
  });

  // Vertical red line = now.
  if (g.nowX !== null) {
    svg.appendChild(
      svgEl("line", {
        x1: g.nowX, y1: PAD.top, x2: g.nowX, y2: plotBottom,
        stroke: "#d95f5f", "stroke-width": 1.5,
      }),
    );
  }

  // Legend — always visible (§5), plain-language names.
  let lx = PAD.left;
  for (const s of spec.series) {
    let swatch: SVGElement;
    if (s.style === "dots") {
      swatch = svgEl("circle", { cx: lx + 8, cy: 6, r: 2.5, fill: s.color });
    } else {
      swatch = svgEl("line", {
        x1: lx, y1: 6, x2: lx + 16, y2: 6,
        stroke: s.color, "stroke-width": 2,
      });
      if (s.style === "dashed") swatch.setAttribute("stroke-dasharray", "6 4");
    }
    svg.appendChild(swatch);
    const label = svgEl("text", {
      x: lx + 20, y: 9, fill: "#d7dde6", "font-size": 9,
    }, s.name);
    svg.appendChild(label);
    lx += 20 + s.name.length * 5.5 + 14;
  }

  return svg;
}

/**
 * Shift-axis x for an absolute timestamp: hours since the shift's 00:00.
 * The factory clock is naive-UTC (parseAtMs), so the shift's midnight is
 * the UTC date of the FIRST event at 00:00 — one epoch, every chart.
 */
export function shiftHour(atMs: number, shiftStartMs: number): number {
  return (atMs - shiftStartMs) / 3_600_000;
}

/** The shift's 00:00 (naive-UTC ms): floor to the UTC date, at midnight. */
export function shiftStart(atMs: number): number {
  const d = new Date(atMs);
  return Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate());
}