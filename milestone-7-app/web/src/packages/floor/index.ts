// The floor package — O2's landing: the plan view lifted from m2, the
// N4 panels, the shared clock, the replay-store writer, and the P1/P2
// pop-ups the floor's clicks open.
//
// WHAT THIS PACKAGE OWNS (and nothing else in the app does):
//   - the ONLY writer of the replay store (boot + poll — state.ts's
//     mutate); every other surface reads through the singleton,
//   - the ONLY place Babylon mounts (via renderer.ts),
//   - the poll hygiene m2 earned the hard way: in-flight guard,
//     whole-log comparison, STALE_AFTER=3 -> stale badge, never a
//     silently frozen board,
//   - the P1 unit pop-up and P2 line pop-up (P3/P4 register as
//     instances of the same opener pattern — DESIGN §4).
//
// MOTION HONESTY: every readout is a pure fold over (events, t) or a
// layout fact. A chart slot with no backing series renders an honest
// empty state — the §5 grammar is a vocabulary, not an obligation, and
// nothing here invents a line to fill space.

import { getJson, postJson, ApiError } from "../../api/client.ts";
import type { AlarmsResponse } from "../../api/client.ts";
import { t } from "../../i18n/index.ts";
import { fmtClock, fmtHhmm, fmtMinutes } from "../../format.ts";
import type { Package, PanelCtx, PanelHandle, PanelMount, PopupCtx, PopupOpener } from "../../registry/registry.ts";
import { buildChart, shiftHour, shiftStart, type Series } from "../../charts/grammar.ts";
import { throughputChart } from "../../charts/throughput.ts";
import { getLane, getScenario, isSim, onLaneChange } from "../../lane.ts";
import {
  fetchSimIndex,
  deviationKeyForLane,
  type SimIndex,
} from "../../api/sim.ts";
import {
  deviationCurve,
  isCleanReport,
  unitDotPoints,
  foldEpochMs,
} from "./curve.ts";

import { fetchLayout, type Layout } from "./layout.ts";
import {
  fetchEvents,
  fetchFindings,
  fetchHistorySeed,
  mergeEventRows,
  type EventRecord,
  type EventsEnvelope,
  type HistorySeed,
} from "./log.ts";
import { buildPaths, zoneAt, wipAt, TRAVEL_MIN, type Sim } from "./position.ts";
import {
  escalationsAt,
  findingsAt,
  gatesAt,
  ordersAt,
  stationTemps,
  telemetryAt,
  throughputAt,
  type SidecarFinding,
} from "./panels.ts";
import { mountClock, type ClockHandle } from "./clock.ts";
import { violationWindow } from "./violations.ts";
import {
  mountFloor,
  FloorChunkLoadError,
  type FloorPick,
  type MountedFloor,
} from "./renderer.ts";
import { replay, type BadgeState, type ReplayState } from "./state.ts";
import { setScope } from "../../scope.ts";
import {
  docPlacesProfile,
  fmtReadingValue,
  getDevices,
  getPendingPlacement,
  onDevicesChange,
  onPendingPlacementChange,
  placedDeviceForProfile,
  resolvePlacedReading,
  setPendingPlacement,
  templateForDevice,
  type DevicesDoc,
  type PendingPlacement,
} from "../../devices.ts";
import {
  unitFor,
  zoneFor,
  type TemplateZone,
} from "../../device-templates.ts";
import { SensorHistory } from "./sensor-history.ts";
import { snapToGrid } from "../devices/folds.ts";

// --- badge vocabulary ------------------------------------------------------------
// The store carries CODES; the panel resolves the sentence. m2's badge
// vocabulary, minus the "N4" era prefix (m7 has no N-numbering).

const BADGE_KEY: Record<BadgeState, string> = {
  booting: "floor.badge.booting",
  waiting: "floor.badge.waiting",
  live: "floor.badge.live",
  scrub: "floor.badge.scrub",
  stale: "floor.badge.stale",
  error: "floor.badge.error",
};

/** The cold-chain band — m2's sparkline contract, lifted. The values are
 * quality.py's COLD_CHAIN_MIN_C / COLD_CHAIN_MAX_C carried as display
 * constants (the twin enforces them server-side; the chart only draws
 * what the backend's quality fold already means). */
const COLD_BAND_MIN = 2.0;
const COLD_BAND_MAX = 6.0;

/** The zone paint vocabulary (m9 T4) — the vibration template carries
 * the THRESHOLDS (data); these colors are the renderer's
 * (presentation). The palette stays inside the floor's existing one:
 * the band wash's own green, through amber and orange, to the
 * out-of-band red. An id outside the vocabulary washes and dots
 * green — a missing color is a data absence, never a crash. */
const ZONE_WASH: Record<string, string> = {
  A: "rgba(127, 191, 127, 0.12)",
  B: "rgba(217, 196, 127, 0.12)",
  C: "rgba(217, 154, 102, 0.12)",
  D: "rgba(217, 127, 127, 0.12)",
};
const ZONE_DOT: Record<string, string> = {
  A: "#7fbf7f",
  B: "#d9c47f",
  C: "#d99a66",
  D: "#d97f7f",
};

/** The profile the cold-store tile is ABOUT (profiles.json declares it:
 * id "cold-store-temp", readout temp_c). The tile's readout rides the
 * telemetry lane, but its EXISTENCE rides the placement fold — the sim
 * streams temp_c whether or not a sensor sits on the floor, and a
 * reading with no sensor placed is a phantom (Mike, 2027-01-01). */
const COLD_PROFILE_ID = "cold-store-temp";

/** The sensor tiles generalized (Mike, 2027-01-01): every profile the
 * dev loop declares gets its own rail tile, and the tile exists only
 * when that profile is actually PLACED. The vibration and camera tiles
 * read the sensor's OWN readings off the mailbox (the hub's deltas
 * keep them fresh); the cold tile keeps its zone-folded series — the
 * two vocabularies, each honest about what it shows. */
const VIB_PROFILE_ID = "work-center-vibration";
const VIB_METRIC = "vibration";
const CAM_PROFILE_ID = "vision-cam";
const CAM_METRIC = "snapshot";

/** How long a sensor tile's series remembers — points at the sim's
 * 2s cycle, three minutes. The tile is a readout, not an archive. */
const SENSOR_HISTORY_CAPACITY = 90;

const POLL_MS = 2000;
const STALE_AFTER = 3; // consecutive failed polls before "stale" (m2)

/** The steady-state poll's placeholder seed: no rows, no gaps. A real
 * seed is a fresh object — the reference check on ``historyTruncated``
 * tells "the seed ran and found gaps" apart from "no seed ran". */
const EMPTY_SEED: HistorySeed = { rows: [], gaps: [] };

// --- the package ------------------------------------------------------------------

export function floorPackage(): Package {
  return {
    id: "floor",
    popups: [
      {
        id: "P1",
        titleKey: "popup.p1.title",
        icon: "▣",
        tabs: ["popup.p1.tabStatus", "popup.p1.tabModel", "popup.p1.tabMap"],
      },
      { id: "P2", titleKey: "popup.p2.title", icon: "⌂" },
      // P3/P4: registry INSTANCES of P2's pattern (O2 gate) — same
      // opener, their own titles. No doorway points at them yet; they
      // exist so the catalog's pattern is proven twice, not once.
      { id: "P3", titleKey: "popup.p3.title", icon: "⌂" },
      { id: "P4", titleKey: "popup.p4.title", icon: "⌂" },
    ],
    openers: {
      P1: unitOpener,
      P2: zoneOpener,
      P3: zoneOpener,
      P4: zoneOpener,
    },
    panels: [floorPanel()],
  };
}

function floorPanel(): PanelMount {
  return {
    id: "floor",
    mount: (host, ctx) => mountFloorPanel(host, ctx),
  };
}

// --- DOM helpers (m2 lifts) --------------------------------------------------------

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

function hhmm(ms: number | null): string {
  return fmtHhmm(ms);
}

type WipRow = { zone: string; fill: HTMLElement; count: HTMLElement };
type TpRow = { step: string; fill: HTMLElement; count: HTMLElement };

/** Which zones get WIP bars: every zone the step->zone map can route an
 * entity to, plus "ship" (order_shipped's parking anchor — motion.py's
 * convention). cold_store is ambient: no entity event references it, so
 * it gets no bar (its telemetry lives in the cold panel). m2 lift. */
function wipZoneOrder(layout: Layout): string[] {
  const wipZones = new Set([...Object.values(layout.stepZone), "ship"]);
  return layout.zones.map((z) => z.id).filter((id) => wipZones.has(id));
}

function makeRow(title: string, badge: string | null, sub: string, detail: string | null): HTMLElement {
  const row = el("div", "panel-row");
  const head = el("div", "row-title");
  head.appendChild(el("span", "row-id", title));
  if (badge !== null) {
    head.appendChild(el("span", `status-badge ${badge.toLowerCase()}`, badge));
  }
  row.appendChild(head);
  if (sub !== "") row.appendChild(el("div", "row-sub", sub));
  if (detail !== null) row.appendChild(el("div", "row-detail", detail));
  return row;
}

/** Signature-gated list rebuild (m2): the derivation runs every 0.1 min,
 * the DOM is only touched when the derived rows actually changed. */
const listSigs = new WeakMap<HTMLElement, string>();

function rebuildList(host: HTMLElement, note: string | null, build: () => HTMLElement[]): void {
  const built = build();
  const sig = JSON.stringify(built.map((n) => n.outerHTML));
  if (listSigs.get(host) === sig) return;
  listSigs.set(host, sig);
  host.replaceChildren();
  if (built.length === 0 && note !== null) {
    host.appendChild(el("p", "panel-note", note));
  }
  for (const node of built) host.appendChild(node);
}

/** Cold-store sparkline — m2's pure canvas, lifted byte-faithful: the
 * band wash, the limit strokes, the series, the red/green last dot.
 *
 * m9 T4 adds the zones vocabulary (the vibration template's ISO 20816
 * A/B/C/D): the template carries the THRESHOLDS (data), this renderer
 * owns the colors (presentation). The band path is UNCHANGED byte for
 * byte — zones ride alongside, never through: cold keeps its band,
 * vibration keeps its zones, and the last dot takes the zone's solid
 * color when zones are declared. */
function drawSparkline(
  canvas: HTMLCanvasElement,
  series: { at: number; value: number }[],
  /** The declared alarm band, when the profile has one: drawn as the
   * shaded window, included in the auto-scale, and the last dot turns
   * red outside it. Null (no band declared) = the line scales to its
   * own data and no dot can be "out of band" — an honest empty, never
   * a fabricated threshold. */
  band: { lo: number; hi: number } | null = null,
  /** The coded zones, when the template declares them (T4): each band
   * washes in its own color, the boundaries between bands stroke, and
   * the last dot takes the zone's solid color. The OPEN zone runs to
   * the canvas top — it says "beyond", and the scale follows the
   * data. Null = no zones declared: the honest empty, never
   * fabricated. */
  zones: TemplateZone[] | null = null,
): void {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const W = canvas.width;
  const H = canvas.height;
  ctx.clearRect(0, 0, W, H);
  if (series.length === 0 && band === null && zones === null) return;
  const values = series.map((p) => p.value);
  // The zone boundaries join the scale — all four bands always
  // visible (the open zone contributes no top: the scale follows the
  // data, and the band paints to the canvas top).
  const zoneFroms = zones !== null ? zones.map((z) => z.from) : [];
  const zoneTos = zones !== null
    ? zones.flatMap((z) => (z.to !== null ? [z.to] : []))
    : [];
  const lo = Math.min(
    band !== null ? band.lo : Infinity,
    ...values,
    ...zoneFroms,
  ) - 0.5;
  const hi = Math.max(
    band !== null ? band.hi : -Infinity,
    ...values,
    ...zoneTos,
  ) + 0.5;
  const y = (v: number) => H - ((v - lo) / (hi - lo)) * H;
  if (band !== null) {
    ctx.fillStyle = "rgba(127, 191, 127, 0.12)";
    ctx.fillRect(0, y(band.hi), W, y(band.lo) - y(band.hi));
    ctx.strokeStyle = "#3a4150";
    ctx.beginPath();
    ctx.moveTo(0, y(band.lo));
    ctx.lineTo(W, y(band.lo));
    ctx.moveTo(0, y(band.hi));
    ctx.lineTo(W, y(band.hi));
    ctx.stroke();
  }
  if (zones !== null) {
    for (const z of zones) {
      // The open zone paints to the canvas top — "beyond" has no line.
      const top = z.to !== null ? y(z.to) : 0;
      ctx.fillStyle = ZONE_WASH[z.id] ?? "rgba(127, 191, 127, 0.12)";
      ctx.fillRect(0, top, W, y(z.from) - top);
    }
    ctx.strokeStyle = "#3a4150";
    ctx.beginPath();
    for (const z of zones) {
      if (z.to === null) continue; // the open end has no boundary line
      ctx.moveTo(0, y(z.to));
      ctx.lineTo(W, y(z.to));
    }
    ctx.stroke();
  }
  if (series.length === 0) return;
  const t0 = series[0].at;
  const span = Math.max(1, series.at(-1)!.at - t0);
  const x = (at: number) => ((at - t0) / span) * (W - 8) + 4;
  ctx.strokeStyle = "#8fb0d9";
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  series.forEach((p, i) => {
    const px = x(p.at);
    const py = y(p.value);
    if (i === 0) ctx.moveTo(px, py);
    else ctx.lineTo(px, py);
  });
  ctx.stroke();
  const last = series.at(-1)!;
  // The zone's solid color when zones are declared (T4); the band's
  // red/green check otherwise — byte-identical for the cold tile.
  const lastZone = zones !== null ? zoneFor(zones, last.value) : undefined;
  ctx.fillStyle =
    lastZone !== undefined ? ZONE_DOT[lastZone.id] ?? "#7fbf7f"
      : band !== null && (last.value < band.lo || last.value > band.hi)
        ? "#d97f7f"
        : "#7fbf7f";
  ctx.beginPath();
  ctx.arc(x(last.at), y(last.value), 2.5, 0, Math.PI * 2);
  ctx.fill();
}

// --- the sim-lane deviation index (O6) ----------------------------------------
//
// /v1/sim serves STATIC artifacts — both deviation folds and the scenario
// menu, folded read-only at the edge. Nothing on the sim lane changes
// underneath it, so ONE fetch per app lifetime feeds the P1 plan curve
// (the simulator pop-up fetches its own copy: it needs the scenario
// reports and renders its own named error state — two readers, one
// route, no drift possible between them).
//
// A failure is a STATE, not a silence: the P1 curve renders the edge's
// own detail (403 = read:sim denied, 503 = --sim-root unconfigured),
// never a blank chart slot dressed as data.

let simIndex: SimIndex | null = null;
let simIndexError: string | null = null;

async function loadSimIndex(): Promise<void> {
  if (simIndex !== null) return; // static artifacts: one fetch per lifetime
  try {
    simIndex = await fetchSimIndex();
    simIndexError = null;
  } catch (err) {
    simIndexError = err instanceof ApiError ? err.message : String(err);
  }
}

// --- the panel --------------------------------------------------------------------

function mountFloorPanel(host: HTMLElement, ctx: PanelCtx): PanelHandle {
  // --- skeleton ------------------------------------------------------------------
  const section = el("section", "panel panel-floor");
  const head = el("div", "floor-head");
  head.appendChild(el("h2", "panel-title", t("floor.title")));
  const badgeEl = el("span", "status-badge", t("floor.badge.booting"));
  head.appendChild(badgeEl);
  section.appendChild(head);

  const warnings = el("div", "floor-warnings");
  section.appendChild(warnings);

  // Placement banner (O7): the honest surface for the pending-placement
  // mailbox — armed state, and the edge's own words when a write is
  // refused. Hidden when there is nothing to say.
  const placementBanner = el("div", "floor-placement");
  placementBanner.hidden = true;
  section.appendChild(placementBanner);

  const layoutGrid = el("div", "floor-layout");
  const mainCol = el("div", "floor-main");
  const stage = el("div", "floor-stage");
  const controls = el("div", "floor-controls");
  mainCol.append(stage, controls);
  layoutGrid.appendChild(mainCol);

  const side = el("aside", "floor-side");
  const sections: Record<string, HTMLElement> = {};
  function sideSection(key: string, titleKey: string): HTMLElement {
    const box = el("div", "floor-section");
    box.appendChild(el("h3", undefined, t(titleKey)));
    sections[key] = box;
    side.appendChild(box);
    return box;
  }

  // WIP by zone.
  const wipBox = sideSection("wip", "floor.wipTitle");
  const wipRowsHost = el("div");
  const wipTotal = el("div", "floor-total");
  wipBox.append(wipRowsHost, wipTotal);
  const wipRows: WipRow[] = [];

  // Throughput (cumulative per step).
  const tpBox = sideSection("tp", "floor.tpTitle");
  const tpRowsHost = el("div");
  tpBox.appendChild(tpRowsHost);
  const tpRows: TpRow[] = [];

  // Quality gates.
  const gateBox = sideSection("gates", "floor.gatesTitle");
  const chipHost = el("div", "gate-chips");
  const gateNonPassHost = el("div");
  gateBox.append(chipHost, gateNonPassHost);
  const gateChips: Record<string, HTMLElement> = {};

  // Cold store.
  const coldBox = sideSection("cold", "floor.coldTitle");
  const coldTemp = el("div", "cold-temp", "--");
  const coldSpark = document.createElement("canvas");
  coldSpark.className = "floor-spark";
  coldSpark.width = 240;
  coldSpark.height = 48;
  coldBox.append(
    coldTemp,
    coldSpark,
    el("p", "panel-note", t("floor.coldNote")),
  );

  // Vibration — the placed work-center sensor's OWN reading. The
  // store keeps latest-wins, so there is no historical series to fold
  // (unlike the cold tile's event-log fold): this tile accumulates the
  // hub's reading deltas while it is on screen — SensorHistory is the
  // honest fold of what the lane actually carried. Unit is the
  // profile's own data (profiles doc), never hardcoded here.
  const vibBox = sideSection("vib", "floor.vibTitle");
  const vibValue = el("div", "sensor-value", "--");
  const vibSpark = document.createElement("canvas");
  vibSpark.className = "floor-spark";
  vibSpark.width = 240;
  vibSpark.height = 48;
  vibBox.append(
    vibValue,
    vibSpark,
    el("p", "panel-note", t("floor.vibNote")),
  );

  // Camera — the placed vision sensor's latest frame. The snapshot
  // metric rides as bare base64 JPEG (the camera's own wire vocabulary,
  // same as the devices panel's P10 rendering); no frame is the honest
  // empty state — a named note, never a broken image box.
  const camBox = sideSection("cam", "floor.camTitle");
  const camImg = document.createElement("img");
  camImg.className = "floor-snapshot";
  camImg.hidden = true;
  const camMissing = el("p", "panel-note", t("floor.camNoFrame"));
  camBox.append(
    camImg,
    camMissing,
    el("p", "panel-note", t("floor.camNote")),
  );

  // Windowed throughput (m8 T4 ruling (a) — relocated into this rail by
  // Mike, 2027-01-01): the chart rides WITH the fold. PanelCtx carries
  // the KPI strip's own /v1/kpis payload, so tile and chart can never
  // disagree, and this panel never fetches a second time. The rail's h3
  // names the section ("Windowed throughput" — the m2 per-step block
  // above keeps the plain "Throughput" title; two charts, two names);
  // the chart module owns the geometry.
  const throughputBox = sideSection("throughput", "floor.throughputTitle");
  throughputBox.appendChild(throughputChart(ctx.kpis));

  // Orders / escalations / findings — the N4 lists (m2's sections).
  const orderHost = el("div");
  sideSection("orders", "floor.ordersTitle").appendChild(orderHost);
  const escHost = el("div");
  sideSection("esc", "floor.escTitle").appendChild(escHost);
  const findHost = el("div");
  sideSection("find", "floor.findingsTitle").appendChild(findHost);

  layoutGrid.appendChild(side);
  section.appendChild(layoutGrid);
  host.appendChild(section);

  // --- lifecycle state -------------------------------------------------------------
  let disposed = false;
  let pollTimer: number | null = null;
  let pollInFlight = false;
  let pollFailures = 0;
  // The fresh-boot fix (MISSION.md finding, 2026-12-30): boot and every
  // lane switch seed the FULL fold history before the window merges on
  // top (the tail cap would otherwise fold a headless window). Steady-
  // state polls skip the seed and just merge. A remount onto a store
  // that already holds facts needs no seed — the singleton remembers.
  let needSeed = replay.get().events.length === 0;
  let clock: ClockHandle | null = null;
  let mounted: MountedFloor | null = null;
  let lastPanelMin = Number.NaN;
  let lastColdSig = "";

  // Lane mailbox (O6): a lane switch is NEW FACTS. Clear the fold being
  // left — events, sidecar, paths — so no lane's data ever renders
  // against another's, then refetch on the new lane. The layout and the
  // health stream are lane-agnostic (the gateway serves both without a
  // lane param): they stay. The badge says "booting" until the new
  // fold lands — the old lane's data is gone, not frozen.
  const onLaneSwitch = (): void => {
    if (disposed) return;
    replay.mutate((s) => {
      s.events = [];
      s.sim = null;
      s.sidecar = [];
      s.findingsNote = null;
      s.eventsTruncated = false;
      s.historyTruncated = false; // the new lane's seed speaks for itself
      s.badge = "booting";
      s.mode = "live"; // scrubbing a lane just left is not a thing
    });
    clock?.setTail(0);
    lastPanelMin = Number.NaN;
    lastColdSig = "";
    needSeed = true; // the new lane's history seeds itself like a boot's
    void loadSimIndex(); // retry only if the first attempt failed
    void poll();
  };
  const unsubLane = onLaneChange(onLaneSwitch);

  const syncBadge = (): void => {
    badgeEl.textContent = t(BADGE_KEY[replay.get().badge]);
  };
  const syncWarnings = (): void => {
    const st = replay.get();
    warnings.replaceChildren();
    if (st.badge === "error") {
      warnings.appendChild(el("p", "panel-warning", t("floor.bootFailed")));
      return;
    }
    if (st.eventsTruncated) {
      // The /v1/events cap keeps the NEWEST window (tail retention) —
      // a >limit log truncates its OLDER head. The flag renders as a
      // warning instead of pretending a complete replay (flagged to
      // Mike at O2).
      warnings.appendChild(el("p", "panel-warning", t("floor.truncatedWarn")));
    }
    if (st.historyTruncated) {
      // The boot seed itself came up short (a type failed or truncated):
      // the cumulative rows may understate. Named, never silent — the
      // console carries the exact types.
      warnings.appendChild(
        el("p", "panel-warning", t("floor.historyIncomplete")),
      );
    }
    if (st.findingsNote !== null) {
      warnings.appendChild(el("p", "panel-note", st.findingsNote));
    }
  };
  const unsubBadge = replay.onChange(() => {
    if (disposed) return;
    syncBadge();
    syncWarnings();
  });

  // --- placement mode (O7) --------------------------------------------------------
  //
  // The pending-placement mailbox is the seam between P12's dialogue
  // and the floor's pick: P12 arms ("place TMP-01 at the next spot I
  // click"), the next zone/ground pick consumes it — snap, POST,
  // refetch. One arming at a time (the mailbox enforces it); the arming
  // is consumed BEFORE the write, so one click is one write, never two.
  //
  // The banner is the honest surface for the whole lane: armed state
  // while a placement waits, and the edge's own words when a write is
  // refused (a stale base_version 409 names the current version; a 403
  // names the missing grant). Nothing timers, nothing auto-dismisses —
  // the next action clears it, because a refusal that evaporates is a
  // refusal that never happened.

  let placementError: string | null = null;

  function syncPlacementBanner(): void {
    const pending = getPendingPlacement();
    if (pending !== null) {
      const key =
        pending.mode === "move"
          ? "floor.placementArmedMove"
          : "floor.placementArmed";
      placementBanner.textContent = t(key, { device: pending.device_id });
      placementBanner.hidden = false;
      return;
    }
    if (placementError !== null) {
      placementBanner.textContent = placementError;
      placementBanner.hidden = false;
      return;
    }
    placementBanner.textContent = "";
    placementBanner.hidden = true;
  }

  /** The edge's own words, verbatim — a refusal is a refusal. */
  function edgeWords(err: unknown): string {
    if (err instanceof ApiError && err.detail !== null) return err.detail;
    return err instanceof Error ? err.message : String(err);
  }

  /** Consume a pick: snap to the doc's raster, POST the write with the
   * armed base_version, refetch. On success the shell re-renders and
   * THIS panel remounts carrying the new doc — do not touch this
   * closure's DOM after a resolved reloadDevices. A failed refetch is
   * the one case the banner survives: render it honestly. */
  async function placeAtPick(
    point: { x: number; z: number },
    pending: PendingPlacement,
  ): Promise<void> {
    const doc = getDevices();
    // The doc's own raster is the source; the fallback is the seed's
    // value, reachable only if the doc vanished mid-arm (P12 arms FROM
    // the doc, so this is defense, not a second source of truth).
    const grid = doc?.snap_grid_m ?? 0.25;
    const snapped = snapToGrid(point.x, point.z, grid);
    setPendingPlacement(null);
    try {
      // The edge's OWN write lane (gateway WRITE_PATHS): the twin stays
      // read-only by construction, so this path terminates at the
      // gateway and is never forwarded upstream.
      const body: Record<string, unknown> = {
        action: pending.mode,
        device_id: pending.device_id,
        base_version: pending.base_version,
        point: { x: snapped.x, y: snapped.y },
      };
      // A move NAMES the item it moves (Mike's ruling, 2026-12-29:
      // every floor item is a UUID). A place never carries one — the
      // edge mints the new item's identity itself.
      if (pending.placement_id !== undefined) {
        body.placement_id = pending.placement_id;
      }
      // A place write carries the profile the arm selected — the twin's
      // readings fold joins telemetry through it (devices.py:
      // profile_metrics). Without it the placed record has no profile,
      // no readings, and the read-out panel has nothing to draw.
      if (pending.mode === "place" && pending.profile_id !== undefined) {
        body.profile_id = pending.profile_id;
      }
      await postJson("/v1/devices/placements", body);
    } catch (err) {
      placementError = edgeWords(err);
      syncPlacementBanner();
      // A stale-base 409 (the race, the UI arm): the doc moved on since
      // the arm. Refetch WITHOUT re-render — the edge's words must stay
      // on screen, and a re-render would remount this panel (the
      // refusal lives in mount-local state and would die with the old
      // DOM). The mailbox refresh IS the recovery: the next arm reads
      // the CURRENT version, so the operator's next pick lands instead
      // of 409ing again.
      if (err instanceof ApiError && err.status === 409) {
        void ctx.reloadDevicesMailbox().catch(() => {
          // The recovery itself failed — say so beside the refusal, or
          // the operator 409s again on the next pick with no way out
          // but ↻.
          placementError =
            `${edgeWords(err)} ${t("floor.placementStaleRefreshFailed")}`;
          syncPlacementBanner();
        });
      }
      return;
    }
    placementError = null;
    try {
      await ctx.reloadDevices();
    } catch {
      placementError = t("floor.placementSavedRefreshFailed");
      syncPlacementBanner();
    }
  }

  const unsubPending = onPendingPlacementChange(() => {
    if (disposed) return;
    // A fresh arming supersedes a stale refusal — the error belonged to
    // the write that just left, not to the next one.
    placementError = null;
    syncPlacementBanner();
  });

  // --- device markers (O7) ------------------------------------------------------------
  //
  // The mailbox is the doc's home; the markers are its floor face. One
  // fold, two faces: setDevices notifies, the markers rebuild. The
  // renderer keeps knowing no device domain — {id, x, y} is the whole
  // seam.

  function syncDeviceMarkers(): void {
    const doc = getDevices();
    mounted?.renderer.syncDevices(
      doc === null
        ? []
        : doc.placed.map((p) => ({
            id: p.device_id,
            x: p.point.x,
            y: p.point.y,
          })),
    );
  }
  const unsubDeviceDoc = onDevicesChange(() => {
    if (disposed) return;
    syncDeviceMarkers();
    syncSensorTiles();
  });

  // The rail's sensor tiles exist only when the floor actually carries
  // that sensor: the telemetry lane streams whether or not a sensor is
  // placed, so a readout with no sensor behind it is a phantom (Mike,
  // 2027-01-01). ONE gate for all three tiles, riding the subscription
  // that already rebuilds the markers — no second poller. .floor-section
  // carries no `display` rule, so the hidden ATTRIBUTE folds it (the
  // styles.css [hidden] note).
  const vibHistory = new SensorHistory(SENSOR_HISTORY_CAPACITY);
  let lastCamSrc = "";
  let vibWasHidden = true;

  /** The unit a profile declares for one metric — the profiles doc's
   * own vocabulary, never hardcoded here. Empty string when the doc
   * carries no such profile: an honest absence, not a guessed unit. */
  function profileUnit(
    doc: DevicesDoc,
    profileId: string,
    metric: string,
  ): string {
    const profile = doc.profiles.find((p) => p.id === profileId);
    return profile?.readouts.find((r) => r.metric === metric)?.unit ?? "";
  }

  function syncSensorTiles(): void {
    const doc = getDevices();

    // Cold store — existence only; its series folds the event log in
    // updatePanels (timeline-aware, as it has always been).
    coldBox.hidden = !docPlacesProfile(doc, COLD_PROFILE_ID);

    // Vibration — existence + the accumulated series. The template
    // (m9 T4) describes the SAME facts the profile declares: the unit
    // rides template-first (the profile answers as the fallback —
    // byte-identical for every seeded device), and the zones come
    // from the template's own thresholds — the first readout that
    // paints them (ISO 20816 A/B/C/D; the profile never knew).
    const vib = placedDeviceForProfile(doc, VIB_PROFILE_ID);
    // T5's identity-first rule (templateForDevice — ONE rule, every
    // surface): a placement whose device claimed a template renders
    // through it; the seeded hintless devices fall through to the
    // profile's template exactly as before (byte-identical).
    const vibTemplate = templateForDevice(doc,
                                          vib?.device_id ?? null,
                                          VIB_PROFILE_ID);
    const vibZones =
      vibTemplate?.metrics.find((m) => m.id === VIB_METRIC)?.zones ?? null;
    vibBox.hidden = vib === null;
    if (vib !== null && doc !== null) {
      if (vibWasHidden) {
        // A fresh appearance starts fresh: the previous window's line
        // belongs to the placement that is gone, never to this one.
        vibHistory.clear();
        vibValue.textContent = "--";
        drawSparkline(vibSpark, [], null);
      }
      vibWasHidden = false;
      const reading = resolvePlacedReading(doc, vib, VIB_METRIC);
      if (reading !== undefined && typeof reading.value === "number") {
        const unit = unitFor(vibTemplate, VIB_METRIC,
                             profileUnit(doc, VIB_PROFILE_ID, VIB_METRIC));
        if (vibHistory.push(Date.parse(reading.ts), reading.value)) {
          vibValue.textContent =
            `${fmtReadingValue(reading.value)}${unit === "" ? "" : ` ${unit}`}`;
          drawSparkline(vibSpark, vibHistory.snapshot(), null, vibZones);
        }
      }
    } else {
      vibWasHidden = true;
    }

    // Camera — existence + the latest frame. Signature-gated: the same
    // frame must not reassign src on every notify (a data URI re-set
    // reloads the image for nothing).
    const cam = placedDeviceForProfile(doc, CAM_PROFILE_ID);
    camBox.hidden = cam === null;
    if (cam !== null && doc !== null) {
      const reading = resolvePlacedReading(doc, cam, CAM_METRIC);
      const src =
        typeof reading?.value === "string" && reading.value !== ""
          ? `data:image/jpeg;base64,${reading.value}`
          : "";
      if (src !== lastCamSrc) {
        lastCamSrc = src;
        if (src === "") {
          camImg.hidden = true;
          camImg.removeAttribute("src");
          camMissing.hidden = false;
        } else {
          camImg.src = src;
          camImg.hidden = false;
          camMissing.hidden = true;
        }
      }
    }
  }
  // Mount onto a doc that already folded (remount): no notify will
  // come, so decide now instead of waiting for the next write.
  syncSensorTiles();

  // --- side-panel builders (post-layout) ------------------------------------------

  function buildWipRows(layout: Layout): void {
    const zoneColor = new Map(layout.zones.map((z) => [z.id, z.color]));
    for (const zone of wipZoneOrder(layout)) {
      const row = el("div", "wip-row");
      row.appendChild(el("span", "wip-name", zone.toUpperCase()));
      const track = el("div", "wip-track");
      const fill = el("div", "wip-fill");
      fill.style.background = zoneColor.get(zone) ?? "#888";
      track.appendChild(fill);
      const count = el("span", "wip-n", "0");
      row.append(track, count);
      wipRowsHost.appendChild(row);
      wipRows.push({ zone, fill, count });
    }
  }

  function addTpRow(step: string): TpRow | null {
    const existing = tpRows.find((r) => r.step === step);
    if (existing) return existing;
    const row = el("div", "wip-row");
    row.appendChild(el("span", "wip-name", step.toUpperCase()));
    const track = el("div", "wip-track");
    const fill = el("div", "wip-fill");
    fill.style.background = "#6f8fbf";
    track.appendChild(fill);
    const count = el("span", "wip-n", "0");
    row.append(track, count);
    tpRowsHost.appendChild(row);
    const tpRow: TpRow = { step, fill, count };
    tpRows.push(tpRow);
    return tpRow;
  }

  function buildGateChips(): void {
    for (const gate of ["pass", "conditional", "fail"]) {
      const chip = el("span", `gate-chip ${gate}`);
      const b = document.createElement("b");
      b.textContent = "0";
      chip.append(document.createTextNode(`${gate} `), b);
      chipHost.appendChild(chip);
      gateChips[gate] = b;
    }
  }

  // --- per-minute updates ------------------------------------------------------------

  function updateWip(tMs: number): void {
    const st = replay.get();
    const sim = st.sim;
    if (!sim) return;
    const w = wipAt(sim.paths, tMs, sim.ctx);
    let max = 4; // scale floor: short bars for small counts, never /0 (m2)
    let total = 0;
    for (const n of Object.values(w)) {
      total += n;
      if (n > max) max = n;
    }
    for (const row of wipRows) {
      const n = w[row.zone] ?? 0;
      row.fill.style.width = `${(n / max) * 100}%`;
      row.count.textContent = String(n);
    }
    wipTotal.textContent = `${t("floor.onFloor")}: ${total}`;
  }

  function updatePanels(tMs: number): void {
    const st = replay.get();
    const events = st.events;

    // Throughput — cumulative per step, bars scale to the largest count.
    const tp = throughputAt(events, tMs);
    let tpMax = 4;
    for (const n of Object.values(tp)) if (n > tpMax) tpMax = n;
    for (const row of tpRows) {
      const n = tp[row.step] ?? 0;
      row.fill.style.width = `${(n / tpMax) * 100}%`;
      row.count.textContent = String(n);
    }
    for (const step of Object.keys(tp)) {
      if (!tpRows.some((r) => r.step === step)) addTpRow(step);
    }

    // Quality gates — counts + the non-pass list.
    const g = gatesAt(events, tMs);
    for (const gate of Object.keys(gateChips)) {
      gateChips[gate]!.textContent = String(g.counts[gate as keyof typeof g.counts]);
    }
    rebuildList(gateNonPassHost, t("floor.allGatesPassed"), () =>
      g.non_pass.map((np) =>
        makeRow(
          np.entity_id,
          np.gate.toUpperCase(),
          `${t("floor.stepLabel")} ${np.step} · ${t("floor.scoreLabel")} ${String(np.score_total)}`,
          np.reasons.length > 0
            ? `${t("floor.reasonsLabel")}: ${np.reasons.join(", ")}`
            : null,
        ),
      ),
    );

    // Cold store — latest °C + band check + sparkline (signature-gated).
    const cold = telemetryAt(events, tMs, "cold_store", "temp_c");
    const coldSig = JSON.stringify(cold);
    if (coldSig !== lastColdSig) {
      lastColdSig = coldSig;
      const latest = cold[0]?.latest ?? null;
      coldTemp.textContent = latest === null ? "--" : `${latest.toFixed(1)} °C`;
      coldTemp.classList.toggle(
        "out-of-band",
        latest !== null && (latest < COLD_BAND_MIN || latest > COLD_BAND_MAX),
      );
      drawSparkline(coldSpark, cold[0]?.points ?? [], {
        lo: COLD_BAND_MIN,
        hi: COLD_BAND_MAX,
      });
    }

    // Orders — lifecycle rows; a click opens the P8 trace (same doorway
    // the Orders tab uses — one pattern, learned once).
    rebuildList(orderHost, t("floor.noOrders"), () =>
      ordersAt(events, tMs).map((o) => {
        const row = makeRow(
          o.order_id,
          o.status,
          `${o.customer} · ${o.product} · ${o.qty_cans} ${t("orders.unitCans")} / ${o.qty_boxes} ${t("orders.unitBoxes")}`,
          `${t("orders.placed")} ${hhmm(o.placed_at)} · ${t("orders.shipped")} ${hhmm(o.shipped_at)} · ${t("orders.closed")} ${hhmm(o.closed_at)}`,
        );
        row.style.cursor = "pointer";
        row.title = t("floor.orderTraceHint");
        row.addEventListener("click", () => ctx.openPopup("P8", { orderId: o.order_id }));
        return row;
      }),
    );

    // Escalations — opened/resolved rows.
    rebuildList(escHost, t("floor.noEscalations"), () =>
      escalationsAt(events, tMs).map((e) =>
        makeRow(
          e.escalation_id,
          e.resolved_at !== null ? "RESOLVED" : "OPEN",
          `${e.severity} · ${e.entity_id ?? "-"} · ${e.step ?? "-"}`,
          e.resolution ?? e.detail,
        ),
      ),
    );

    // Findings — the log outranks the sidecar, at every cursor.
    rebuildList(findHost, t("floor.noFindings"), () =>
      findingsAt(events, st.sidecar, tMs).map((f) =>
        makeRow(
          f.finding_id,
          f.status.toUpperCase(),
          `${f.source} · ${f.check}`,
          f.status === "resolved"
            ? `${t("floor.resolvedBy")} ${f.resolved_by ?? "?"}: ${f.resolution ?? "-"}`
            : f.sentence,
        ),
      ),
    );
  }

  function renderMinute(tMin: number): void {
    const st = replay.get();
    const sim = st.sim;
    if (sim === null) return;
    const tMs = sim.t0Ms + tMin * 60_000;
    if (mounted !== null) {
      mounted.renderer.renderPositions(sim, tMs);
    }
    // WIP + panels refresh at 0.1-min granularity — same clock, not
    // every frame (m2's gate). Doorway badges ride the same gate: they
    // count as of the CURSOR, and the cursor moves without touching the
    // store, so store-mutation watchers alone would leave them frozen
    // wherever boot last left them. These run WITHOUT a renderer too
    // (named-failure mode): panels are data, not pixels.
    if (Number.isNaN(lastPanelMin) || Math.abs(tMin - lastPanelMin) >= 0.1) {
      lastPanelMin = tMin;
      updateWip(tMs);
      updatePanels(tMs);
      ctx.refresh();
    }
  }

  // --- poll loop (m2 hygiene, lifted) ------------------------------------------------

  async function poll(): Promise<void> {
    if (pollInFlight || disposed) return; // a slow server must not stack polls
    pollInFlight = true;
    try {
      // The lane threads through the wire param (O6): the gateway folds
      // the m5 log at the edge in the twin's exact envelope, so the
      // adapter below cannot tell the lanes apart — and neither can the
      // fold. Physical lane: no param at all, byte-identical to before.
      const simLane = isSim();
      const laneParams = simLane
        ? { lane: "sim" as const, scenario: getScenario() }
        : undefined;
      // The seed rides the same Promise.all as the window: boot and lane
      // switches seed the full fold history (needSeed), steady-state
      // polls merge the window onto what the store already holds. If the
      // fetches reject, needSeed stays armed — the next poll retries.
      const [env, findingsEnv, seed] = await Promise.all([
        fetchEvents(laneParams),
        // Findings are PHYSICAL-ONLY (O6): the gateway refuses
        // /v1/findings on the sim lane by name, and a 400 storm would
        // stamp the badge stale on a lane that is working as designed.
        // The named state replaces the sidecar — never an empty list
        // dressed up as "clean".
        simLane ? Promise.resolve(null) : fetchFindings(),
        needSeed ? fetchHistorySeed(laneParams) : Promise.resolve(EMPTY_SEED),
      ]);
      needSeed = false;
      if (disposed) return;
      if (seed.gaps.length > 0) {
        console.warn(
          "history seed incomplete — types:",
          seed.gaps.join(", "),
        );
      }
      const st = replay.get();
      const sidecarChanged =
        findingsEnv !== null &&
        JSON.stringify(findingsEnv.findings) !== JSON.stringify(st.sidecar);
      // Union by line: the seed's head, whatever the store already
      // holds, then the window's tail. Reference equality is the change
      // signal — mergeEventRows returns the same array when nothing is
      // new, so a steady-state poll costs no stringify and no rebuild.
      const merged = mergeEventRows(mergeEventRows(st.events, seed.rows), env.events);
      const eventsChanged = merged !== st.events;

      if (eventsChanged && st.layout !== null) {
        const sim =
          merged.length === 0 ? null : await buildPaths(merged, st.layout);
        replay.mutate((s) => {
          s.events = merged;
          s.sim = sim;
          if (findingsEnv !== null) {
            s.sidecar = findingsEnv.findings;
            s.findingsNote = findingsEnv.note;
          } else {
            s.sidecar = [];
            s.findingsNote = t("floor.findingsSimLane");
          }
          s.eventsTruncated = env.truncated;
          // Only a real seed speaks for the flag — EMPTY_SEED (a
          // steady-state poll) must not erase a named gap.
          if (seed !== EMPTY_SEED) {
            s.historyTruncated = seed.gaps.length > 0;
          }
          if (s.badge === "booting" || s.badge === "stale") {
            s.badge = merged.length === 0 ? "waiting" : "live";
          }
        });
        if (sim !== null) {
          mounted?.renderer.syncEntities(sim);
          clock?.setTail(sim.tailMin);
          lastPanelMin = Number.NaN; // new facts: re-derive the panels now
          // The shared cursor, not a second clock read (one-clock rule).
          const tMs = replay.tMs() ?? sim.t0Ms;
          updatePanels(tMs);
          updateWip(tMs);
        }
      } else if (findingsEnv !== null && sidecarChanged) {
        // The sidecar can change without a new event (the agent's
        // report_finding write path) — the findings list follows both.
        replay.mutate((s) => {
          s.sidecar = findingsEnv.findings;
          s.findingsNote = findingsEnv.note;
        });
        updatePanels(replay.tMs() ?? 0);
      }

      if (pollFailures > 0) {
        // Readable again — take the stale badge down.
        pollFailures = 0;
        replay.mutate((s) => {
          if (s.badge === "stale") {
            s.badge = clock?.mode() === "scrub" ? "scrub" : "live";
          }
        });
      }
    } catch (err) {
      console.warn("floor poll failed:", err);
      pollFailures += 1;
      if (pollFailures === STALE_AFTER) {
        // The parse layer is deliberately loud; the UI must not hide the
        // smoke alarm. After STALE_AFTER failures the data on screen is
        // frozen, so the badge says so (m2 REVIEW.md).
        replay.mutate((s) => {
          if (s.badge !== "error") s.badge = "stale";
        });
      }
    } finally {
      pollInFlight = false;
    }
  }

  // --- boot ---------------------------------------------------------------------------

  const onPick = (pick: FloorPick): void => {
    // Placement mode (O7): an armed placement consumes the next zone or
    // ground pick — the click MEANS "here", whatever surface it landed
    // on. A device pick is never a placement target: markers are
    // devices, and clicking one opens its read-out.
    const pending = getPendingPlacement();
    if (
      pending !== null &&
      pick.point !== undefined &&
      (pick.kind === "zone" || pick.kind === "ground")
    ) {
      void placeAtPick(pick.point, pending);
      return;
    }
    if (pick.kind === "entity") {
      // The scope mailbox (O5): the AI panel scopes to the picked
      // object. The pick is the surface's "current object" fact — one
      // writer here, readers downstream, no coupling between packages.
      setScope(pick.id);
      ctx.openPopup("P1", { entityId: pick.id });
    } else if (pick.kind === "device") {
      ctx.openPopup("P10", { deviceId: pick.id });
    } else if (pick.kind === "zone") {
      ctx.openPopup("P2", { zoneId: pick.id });
    }
    // kind "ground" with nothing armed: nothing to open — honest silence.
  };

  // The renderer's named failure (the design language applied to
  // itself): when Babylon cannot start — no WebGL on this device, a
  // driver that died, or (m8 T5) a renderer chunk the browser could
  // not fetch — the stage gets a NAMED note instead of a silent black
  // void, and the data path (clock, panels, pop-ups) keeps working
  // without the 3D view. The failed canvas goes with the
  // replaceChildren; every later `mounted` touch is null-safe.
  //
  // Two failures, two names: a chunk that never arrived is not a
  // device that cannot do WebGL. Both keys stay STATIC literals so
  // the i18n source scan sees them; the signed-off WebGL string
  // (7c25577) keeps its bytes.
  async function tryMountFloor(layout: Layout): Promise<MountedFloor | null> {
    try {
      return await mountFloor(stage, layout, onPick);
    } catch (err) {
      console.warn("floor renderer unavailable:", err);
      const note = el("div", "floor-unavailable");
      note.appendChild(
        el(
          "p",
          "panel-note",
          err instanceof FloorChunkLoadError
            ? t("floor.renderUnavailableChunk")
            : t("floor.renderUnavailable"),
        ),
      );
      stage.replaceChildren(note);
      return null;
    }
  }

  async function boot(): Promise<void> {
    let layout: Layout;
    let env: EventsEnvelope;
    let seed: HistorySeed;
    // Boot respects the lane mailbox like the poll does (O6): the app
    // boots on the physical lane by default, but the fold asks the same
    // question either way — no special case for "first load".
    const simLane = isSim();
    const laneParams = simLane
      ? { lane: "sim" as const, scenario: getScenario() }
      : undefined;
    try {
      // The history seed rides the boot fetches (the fresh-boot fix):
      // the store's first write is the FULL fold history unioned with
      // the window — never a headless window the cumulative rows then
      // fold into silence.
      [layout, env, seed] = await Promise.all([
        fetchLayout(),
        fetchEvents(laneParams),
        fetchHistorySeed(laneParams),
      ]);
    } catch (err) {
      // The shell stays alive: a floor that cannot boot renders its
      // error state, not a dead dashboard (the perception-panel rule).
      console.warn("floor boot failed:", err);
      replay.mutate((s) => {
        s.badge = "error";
      });
      return;
    }
    if (disposed) return;

    // Findings is a sidecar, not a lifeline: its route failing leaves
    // the replay intact and says so honestly. On the sim lane the route
    // is refused by name (O6) — the named state replaces the fetch.
    let findings: SidecarFinding[] = [];
    let findingsNote: string | null = null;
    if (simLane) {
      findingsNote = t("floor.findingsSimLane");
    } else {
      try {
        const fe = await fetchFindings();
        findings = fe.findings;
        findingsNote = fe.note;
      } catch (err) {
        console.warn("findings route failed:", err);
        findingsNote = t("floor.findingsUnavailable");
      }
    }
    if (disposed) return;

    // Seed first, window on top — one set of events, complete history.
    const seededEvents = mergeEventRows(seed.rows, env.events);
    needSeed = false; // boot seeded; the poll loop merges from here
    if (seed.gaps.length > 0) {
      console.warn("history seed incomplete — types:", seed.gaps.join(", "));
    }

    replay.mutate((s) => {
      s.ready = true;
      s.layout = layout;
      s.events = seededEvents;
      s.sidecar = findings;
      s.findingsNote = findingsNote;
      s.eventsTruncated = env.truncated;
      s.historyTruncated = seed.gaps.length > 0;
      s.badge = seededEvents.length === 0 ? "waiting" : "live";
    });

    mounted = await tryMountFloor(layout);
    // The await opened a dispose window the sync mount never had (the
    // chunk loads while the panel can still be torn down): if the
    // panel died mid-load, the engine that just started goes straight
    // back out — the same guard the buildPaths await below uses.
    if (disposed) {
      mounted?.renderer.dispose();
      return;
    }
    mounted?.renderer.onFrame(() => {
      if (!disposed && clock !== null) renderMinute(clock.minute());
    });
    syncDeviceMarkers();

    const sim =
      seededEvents.length === 0 ? null : await buildPaths(seededEvents, layout);
    if (disposed) {
      mounted?.renderer.dispose();
      return;
    }
    replay.mutate((s) => {
      s.sim = sim;
    });
    if (sim !== null) {
      mounted?.renderer.syncEntities(sim);
    }

    clock = mountClock(controls, {
      t0Ms: () => replay.get().sim?.t0Ms ?? Date.now(),
      getTail: () => replay.get().sim?.tailMin ?? 0,
      onModeChange: (mode) => {
        replay.mutate((s) => {
          s.mode = mode;
          if (s.badge !== "stale" && s.badge !== "error") {
            s.badge = mode === "live" ? "live" : "scrub";
          }
        });
        // Named-failure mode has no frame loop — the mode change IS the
        // cursor change, so it renders the panels here (one-clock rule:
        // the clock's minute, never a second read).
        if (mounted === null && clock !== null) renderMinute(clock.minute());
      },
    });
    if (sim !== null) clock.setTail(sim.tailMin);
    replay.setCursor(() => clock?.minute() ?? 0);

    // Initial panel pass (boot data, not a poll).
    lastPanelMin = Number.NaN;
    updatePanels(replay.tMs() ?? 0);
    updateWip(replay.tMs() ?? 0);

    pollTimer = window.setInterval(() => void poll(), POLL_MS);
  }

  // The sim-lane deviation index (O6): one fetch per app lifetime, fed
  // to the P1 plan curve. Failed fetches retry on the next mount (the
  // loader is idempotent — a good index is never refetched).
  void loadSimIndex();

  if (replay.get().layout !== null) {
    // A shell re-render remounts the panel; the store already holds the
    // facts — rebuild the scene from them instead of refetching.
    void resumeFromStore();
  } else {
    void boot();
  }

  async function resumeFromStore(): Promise<void> {
    const st = replay.get();
    const layout = st.layout!;
    buildWipRows(layout);
    for (const step of Object.keys(layout.stepZone)) addTpRow(step);
    buildGateChips();
    mounted = await tryMountFloor(layout);
    if (disposed) {
      // Panel torn down while the chunk was in flight — same guard as
      // boot(): the engine that just started never gets a stage.
      mounted?.renderer.dispose();
      return;
    }
    mounted?.renderer.onFrame(() => {
      if (!disposed && clock !== null) renderMinute(clock.minute());
    });
    if (st.sim !== null) mounted?.renderer.syncEntities(st.sim);
    syncDeviceMarkers();
    clock = mountClock(controls, {
      t0Ms: () => replay.get().sim?.t0Ms ?? Date.now(),
      getTail: () => replay.get().sim?.tailMin ?? 0,
      onModeChange: (mode) => {
        replay.mutate((s) => {
          s.mode = mode;
          if (s.badge !== "stale" && s.badge !== "error") {
            s.badge = mode === "live" ? "live" : "scrub";
          }
        });
        // Named-failure mode has no frame loop — see boot()'s handler.
        if (mounted === null && clock !== null) renderMinute(clock.minute());
      },
    });
    if (st.sim !== null) clock.setTail(st.sim.tailMin);
    replay.setCursor(() => clock?.minute() ?? 0);
    lastPanelMin = Number.NaN;
    updatePanels(replay.tMs() ?? 0);
    updateWip(replay.tMs() ?? 0);
    pollTimer = window.setInterval(() => void poll(), POLL_MS);
  }

  return {
    update(): void {
      // Self-polling: the shell's refresh is a no-op here — this panel's
      // own loop owns its DOM (PanelHandle contract).
    },
    destroy(): void {
      disposed = true;
      unsubBadge();
      unsubLane();
      unsubPending();
      unsubDeviceDoc();
      if (pollTimer !== null) window.clearInterval(pollTimer);
      clock?.dispose();
      mounted?.renderer.dispose();
      section.remove();
    },
  };
}

// --- P1: the unit pop-up ----------------------------------------------------------------

function argString(args: Record<string, unknown>, key: string): string | null {
  const v = args[key];
  return typeof v === "string" && v !== "" ? v : null;
}

function kv(label: string, value: string): HTMLElement {
  const box = el("div", "kv");
  box.appendChild(el("div", "kv-label", label));
  box.appendChild(el("div", "kv-value", value));
  return box;
}

function kvGrid(entries: Array<[string, string]>): HTMLElement {
  const grid = el("div", "kv-grid");
  for (const [label, value] of entries) grid.appendChild(kv(label, value));
  return grid;
}

/** The last payload of `type` mentioning `entityId` (any of the payload
 * id keys the log uses) — the P1 fact finder. Pure over events. */
function lastMentioned(events: EventRecord[], entityId: string, type: string): Record<string, unknown> | null {
  let found: Record<string, unknown> | null = null;
  for (const ev of events) {
    if (ev.type !== type) continue;
    const p = ev.payload;
    const mentions =
      p["entity_id"] === entityId ||
      p["box_out_id"] === entityId ||
      p["can_id"] === entityId;
    if (mentions) found = p;
  }
  return found;
}

/** The mini plan — layout-as-data drawn as SVG: rooms, labels, and the
 * highlighted zone. The P1 Map tab and P2's plan share it. No Babylon:
 * a pop-up map is a read, not a viewport.
 *
 * Orientation: plan +y is north (up), same as the 3D floor. SVG y grows
 * downward, so every plan y is drawn negated — the first version drew the
 * plan mirrored (Mike: "the layout is rotated").
 *
 * Labels: the font stays 0.55. A pop-up that is small and not zoomable gets
 * a BIGGER pop-up, not smaller text (Mike's rule) — so a name wider than its
 * room wraps to two lines at the balanced space instead of bleeding into its
 * neighbour or clipping the plan edge. */
function planSvg(layout: Layout, highlightZone: string | null): SVGSVGElement {
  const NS = "http://www.w3.org/2000/svg";
  const rooms = layout.floor.rooms;
  const xs = rooms.flatMap((r) => [r.x0, r.x1]);
  const ys = rooms.flatMap((r) => [r.y0, r.y1]);
  const PAD = 0.8; // margin for wrapped labels and the zone marker
  const minX = Math.min(...xs) - PAD;
  const w = Math.max(...xs) - Math.min(...xs) + 2 * PAD;
  const h = Math.max(...ys) - Math.min(...ys) + 2 * PAD;

  const svg = document.createElementNS(NS, "svg") as SVGSVGElement;
  // viewBox y negated: plan north lands at the top of the SVG.
  svg.setAttribute("viewBox", `${minX} ${-(Math.max(...ys) + PAD)} ${w} ${h}`);
  svg.setAttribute("class", "plan-svg");
  svg.setAttribute("role", "img");

  const add = (tag: string, attrs: Record<string, string | number>, text?: string): SVGElement => {
    const node = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
    if (text !== undefined) node.textContent = text;
    svg.appendChild(node);
    return node;
  };

  // Estimate a label's rendered width. Measured against bold system-sans
  // uppercase: ≈ 0.78em per char (the old 0.58 under-measured by ~25%,
  // which let 7-char names overflow narrow rooms unflagged).
  const estWidth = (label: string, fontSize: number): number =>
    label.length * fontSize * 0.78;
  // A name too wide for its room wraps at the space that balances the lines.
  // An unsplittable single word (CANNING in a 2.5-unit room) is hyphen-split
  // near the middle instead. If a wrapped line STILL overflows a narrow room
  // (QUALITY alone is wider than the ~2.3-unit Quality Lab), the font shrinks
  // to fit — text that collides with the neighbour's label is worse than text
  // that gives a little (the halos that couldn't separate overlapping words
  // proved that the hard way).
  const labelLines = (label: string, roomW: number, fontSize: number): string[] => {
    if (estWidth(label, fontSize) <= roomW * 0.92) return [label];
    if (label.includes(" ")) {
      const words = label.split(" ");
      let best = 1;
      let bestCost = Infinity;
      for (let i = 1; i < words.length; i++) {
        const cost = Math.max(
          words.slice(0, i).join(" ").length,
          words.slice(i).join(" ").length,
        );
        if (cost < bestCost) { bestCost = cost; best = i; }
      }
      return [words.slice(0, best).join(" "), words.slice(best).join(" ")];
    }
    const mid = Math.ceil(label.length / 2);
    return [label.slice(0, mid) + "-", label.slice(mid)];
  };

  for (const room of rooms) {
    add("rect", {
      x: room.x0, y: -room.y1, // north edge on top — SVG y grows downward
      width: room.x1 - room.x0, height: room.y1 - room.y0,
      fill: room.color, "fill-opacity": 0.18,
      stroke: "#3a4150", "stroke-width": 0.06,
    });
    const cx = (room.x0 + room.x1) / 2;
    const roomW = room.x1 - room.x0;
    // Wrap first, then shrink the font only as much as the room demands, so a
    // narrow room's over-wide word fits instead of colliding (see labelLines).
    const BASE = 0.55;
    let fontSize = BASE;
    let lines = labelLines(room.label, roomW, fontSize);
    const widest = () => Math.max(...lines.map((l) => estWidth(l, fontSize)));
    for (let guard = 0; widest() > roomW * 0.92 && fontSize > 0.3 && guard < 12; guard++) {
      fontSize *= (roomW * 0.92) / widest();
      lines = labelLines(room.label, roomW, fontSize);
    }
    const text = add("text", {
      x: cx, y: -(room.y0 + room.y1) / 2,
      "text-anchor": "middle", fill: "#aab2c0", "font-size": fontSize,
      "dominant-baseline": "central",
    });
    if (lines.length === 1) {
      text.textContent = lines[0];
    } else {
      lines.forEach((line, i) => {
        const tspan = document.createElementNS(NS, "tspan");
        tspan.setAttribute("x", String(cx));
        tspan.setAttribute("dy", i === 0 ? "-0.31" : "0.62");
        tspan.textContent = line;
        text.appendChild(tspan);
      });
    }
  }

  if (highlightZone !== null) {
    const zone = layout.zones.find((z) => z.id === highlightZone);
    if (zone !== undefined) {
      add("circle", { cx: zone.x, cy: -zone.y, r: 0.45, fill: zone.color, stroke: "#e6e9f0", "stroke-width": 0.08 });
      add("text", {
        x: zone.x, y: -zone.y - 0.75, // above the marker on screen = north of it
        "text-anchor": "middle", fill: "#e6e9f0", "font-size": 0.6, "font-weight": "bold",
      }, zone.id.toUpperCase());
    }
  }
  return svg;
}

// --- the P1 plan curve (O6) ---------------------------------------------------
//
// The deviation fold's plan-vs-actual, over the flow-boundary axis (the
// O6 decision, recorded in curve.ts: the served report carries one
// cumulative minute per boundary and NO per-boundary timestamp — a clock
// axis would force the y axis into an unnamed ordinal). Every failure is
// a NAMED state: a missing index, a missing fold, unplaceable boundaries,
// an empty fold — never a blank chart slot dressed as data.

function renderPlanCurve(
  body: HTMLElement,
  st: ReplayState,
  passed: EventRecord[],
): void {
  const scenario = getScenario();
  if (scenario !== null) {
    // The what-if report carries no deviation section — the fold served
    // on the sim lane is the BASELINE run's. Naming that beats drawing
    // it as if it described this scenario.
    body.appendChild(el("p", "panel-note", t("popup.p1.scenarioNoDeviation")));
    return;
  }
  if (simIndexError !== null) {
    body.appendChild(
      el("p", "panel-warning", `${t("popup.p1.simIndexFailed")}: ${simIndexError}`),
    );
    return;
  }
  if (simIndex === null) {
    body.appendChild(el("p", "panel-note", t("popup.p1.simIndexLoading")));
    return;
  }

  const key = deviationKeyForLane(getLane());
  const report = simIndex.deviation[key];
  if (report === null) {
    // The edge's own words (deviation_notes), never ours.
    const note = simIndex.deviation_notes[key];
    body.appendChild(
      el(
        "p",
        "panel-warning",
        note !== undefined && note !== ""
          ? `${t("popup.p1.foldMissing")}: ${note}`
          : t("popup.p1.foldMissing"),
      ),
    );
    return;
  }

  const curve = deviationCurve(report);
  if (curve.boundaries.length === 0) {
    body.appendChild(el("p", "panel-note", t("popup.p1.foldEmpty")));
    return;
  }
  if (curve.skipped.length > 0) {
    // Motion honesty: a boundary the report cannot place is named, never
    // drawn on a guessed axis position.
    body.appendChild(
      el("p", "panel-warning",
         t("popup.p1.boundariesSkipped", { list: curve.skipped.join(", ") })),
    );
  }

  // Plan dashed, actual solid (§5), the unit's own step markers as dots
  // on the same minute scale. x = boundary index, labelled by the
  // flow order the PLAN's own minutes define (data, not invention).
  const series: Series[] = [
    {
      name: t("popup.p1.planLegend"),
      style: "dashed",
      color: "#8a94a3",
      points: curve.boundaries.map((_, i) => ({ x: i, y: curve.plan[i] ?? 0 })),
    },
    {
      name: t("popup.p1.actualLegend"),
      style: "solid",
      color: "#8fb0d9",
      points: curve.boundaries.map((_, i) => ({ x: i, y: curve.actuals[i] ?? 0 })),
    },
  ];
  const epoch = foldEpochMs(st.events);
  const dots = unitDotPoints(passed, curve, epoch);
  if (dots.length > 0) {
    series.push({
      name: t("popup.p1.unitSteps"),
      style: "dots",
      color: "#e0b458",
      points: dots,
    });
  } else if (st.events.length === 0) {
    // Empty fold: no epoch, no markers — named, never a fabricated zero.
    body.appendChild(el("p", "panel-note", t("popup.p1.noEventsNoDots")));
  }

  body.appendChild(
    buildChart(
      { series },
      {
        width: 480,
        height: 170,
        xTicks: curve.boundaries.map((_, i) => i),
        xLabels: curve.boundaries,
      },
    ),
  );
  if (isCleanReport(report)) {
    // The fold's own verdict: findings [] AND deltas {} — the chart still
    // draws both series (they coincide; that IS the evidence).
    body.appendChild(el("p", "panel-note", t("popup.p1.planHeld")));
  }
}

const unitOpener: PopupOpener = (args, ctx) => {
  const entityId = argString(args, "entityId");
  const body = ctx.handle.body();
  body.replaceChildren();

  if (entityId === null) {
    body.appendChild(el("p", "panel-note", t("popup.noSelection")));
    return;
  }

  // The store is a mailbox — the SAME object across renders — but the
  // cursor, the motion path and the zone are read FRESH per render (O6):
  // a lane switch replaces the fold underneath an open pop-up, and a
  // unit's detail must never show the old lane's facts.
  const st = replay.get();

  const renderStatus = (): void => {
    const tMs = replay.tMs() ?? 0;
    const path = st.sim?.paths.get(entityId) ?? null;
    const zone = path !== null && st.sim !== null ? zoneAt(path, tMs, st.sim.ctx) : null;
    body.replaceChildren();
    const created = lastMentioned(st.events, entityId, "entity_created");
    const passed = st.events.filter(
      (ev) => ev.type === "entity_step_passed" && ev.payload["entity_id"] === entityId,
    );
    const inspection = lastMentioned(st.events, entityId, "inspection_recorded");
    const bornAt = created !== null && typeof created["created_at"] === "string"
      ? Date.parse(`${created["created_at"]}Z`)
      : null;

    body.appendChild(
      kvGrid([
        [t("popup.p1.kind"), path?.kind ?? "—"],
        [t("popup.p1.order"), typeof created?.["order_id"] === "string" ? created["order_id"] : "—"],
        [t("popup.p1.zone"), zone ?? "—"],
        [t("popup.p1.born"), created !== null ? fmtClock(created["created_at"] as string) : "—"],
        [t("popup.p1.age"), bornAt !== null && tMs >= bornAt ? fmtMinutes((tMs - bornAt) / 60_000) : "—"],
        [t("popup.p1.stepsPassed"), String(passed.length)],
        [
          t("popup.p1.lastInspection"),
          inspection !== null
            ? `${String(inspection["gate"])} · ${String(inspection["score_total"])} · ${fmtClock(inspection["inspected_at"] as string)}`
            : "—",
        ],
      ]),
    );
    body.appendChild(el("div", "popup-section-title", t("popup.p1.planCurve")));
    // The deviation fold's plan-vs-actual curve (O6) — every failure a
    // named state, the clean world a named "plan held" note. The §5 slot
    // is never blank-dressed-as-data.
    renderPlanCurve(body, st, passed);
  };

  const renderModel = (): void => {
    body.replaceChildren();
    const path = st.sim?.paths.get(entityId) ?? null; // fresh: a lane switch may have replaced the fold
    if (path === null || st.layout === null) {
      body.appendChild(el("p", "panel-note", t("popup.p1.noPath")));
      return;
    }
    body.appendChild(
      kvGrid([
        [t("popup.p1.travel"), `${TRAVEL_MIN} min`],
        [t("popup.p1.jitter"), String(st.layout.jitterExtent)],
        [t("popup.p1.stops"), String(path.stops.length)],
      ]),
    );
    body.appendChild(el("div", "popup-section-title", t("popup.p1.schedule")));
    const table = el("table", "kv-table");
    for (const stop of path.stops) {
      const tr = el("tr");
      tr.appendChild(el("td", undefined, hhmm(stop.atMs)));
      tr.appendChild(el("td", undefined, stop.zone));
      table.appendChild(tr);
    }
    body.appendChild(table);
  };

  const renderMap = (): void => {
    body.replaceChildren();
    if (st.layout === null) {
      body.appendChild(el("p", "panel-note", t("popup.p1.noPath")));
      return;
    }
    const path = st.sim?.paths.get(entityId) ?? null;
    const zone =
      path !== null && st.sim !== null
        ? zoneAt(path, replay.tMs() ?? 0, st.sim.ctx)
        : null;
    body.appendChild(planSvg(st.layout, zone));
  };

  // Tab wiring: the shell resolved the tab labels through t() and
  // selectTab() only toggles classes — this opener owns the listeners
  // and the body per tab (the registry's contract).
  const buttons = Array.from(ctx.handle.el.querySelectorAll<HTMLButtonElement>(".popup-tab"));
  const renderers = new Map<string, () => void>([
    [buttons[0]?.textContent ?? "", renderStatus],
    [buttons[1]?.textContent ?? "", renderModel],
    [buttons[2]?.textContent ?? "", renderMap],
  ]);
  let activeLabel = buttons[0]?.textContent ?? "";
  const select = (label: string): void => {
    activeLabel = label;
    ctx.handle.selectTab(label);
    renderers.get(label)?.();
  };
  for (const btn of buttons) {
    btn.addEventListener("click", () => select(btn.textContent ?? ""));
  }

  // Lane switch (O6): the header pill stays visible while a pop-up is
  // open — a lane change swaps the fold under this unit's detail.
  // Re-render the active tab so the pop-up never keeps the old lane's
  // facts on screen. Self-cleaning subscription (the PopupHandle has no
  // teardown hook): the listener leaves on the first notification after
  // the body detaches.
  const unsubLane = onLaneChange(() => {
    if (!body.isConnected) {
      unsubLane();
      return;
    }
    renderers.get(activeLabel)?.();
  });

  select(activeLabel);
};

// --- P2 (and the P3/P4 instances): the line pop-up -----------------------------------------

const zoneOpener: PopupOpener = (args, ctx) => {
  const zoneId = argString(args, "zoneId");
  const body = ctx.handle.body();
  body.replaceChildren();

  if (zoneId === null) {
    body.appendChild(el("p", "panel-note", t("popup.noSelection")));
    return;
  }

  const st = replay.get();
  const tMs = replay.tMs() ?? 0;
  const layout = st.layout;

  // Title: the twin's own display label for floor zones; uppercased id as
  // fallback for zones outside the floor layout (P3/P4 keep their registry
  // titles when opened bare). Either way it is data, never a label invented
  // in this layer.
  const zoneRoom = layout?.floor.rooms.find((r) => r.id === zoneId);
  ctx.handle.el.querySelector(".popup-title")!.textContent =
    zoneRoom?.label ?? zoneId.toUpperCase();

  if (layout !== null) {
    body.appendChild(el("div", "popup-section-title", t("popup.p2.plan")));
    body.appendChild(planSvg(layout, zoneId));
  }

  // KPI grid: WIP here + the steps this zone hosts + their throughput.
  const hostedSteps =
    layout !== null
      ? Object.entries(layout.stepZone)
          .filter(([, z]) => z === zoneId)
          .map(([step]) => step)
      : [];
  const w = st.sim !== null ? wipAt(st.sim.paths, tMs, st.sim.ctx) : {};
  const tp = throughputAt(st.events, tMs);
  const tpHere = hostedSteps.reduce((sum, s) => sum + (tp[s] ?? 0), 0);
  const cold = telemetryAt(st.events, tMs, "cold_store", "temp_c");

  body.appendChild(el("div", "popup-section-title", t("popup.p2.kpis")));
  body.appendChild(
    kvGrid([
      [t("popup.p2.wipHere"), String(w[zoneId] ?? 0)],
      [t("popup.p2.stepsHosted"), hostedSteps.length > 0 ? hostedSteps.join(", ") : "—"],
      [t("popup.p2.throughput"), String(tpHere)],
      [
        t("popup.p2.coldTemp"),
        zoneId === "cold_store" && cold[0]?.latest !== undefined && cold[0]?.latest !== null
          ? `${cold[0].latest.toFixed(1)} °C`
          : "—",
      ],
    ]),
  );

  // Station temperature pills (O2 flag #1 — Mike's 2026-12-30 ruling (a):
  // honest-empty from existing routes, no new data). DESIGN §P2 asks for
  // per-station temperature callouts; the frozen log carries NO per-station
  // series (telemetry_read: cold_store/temp_c only — verified against the
  // canonical log). So the row folds the layout's own rooms through the
  // SAME telemetry fold: rooms with no series show "—", never an invented
  // number, and the note names the gap. The fold decides — when station
  // telemetry streams in, the pills light up with no UI change.
  const stations = stationTemps(layout?.floor.rooms ?? [], st.events, tMs);
  if (stations.length > 0) {
    body.appendChild(el("div", "popup-section-title", t("popup.p2.stationTemp")));
    const pillRow = el("div", "station-pill-row");
    let hasGap = false;
    for (const s of stations) {
      const pill = el("span", "station-pill");
      pill.appendChild(el("span", "station-pill-name", s.label));
      const value = el(
        "span",
        s.latest === null ? "station-pill-value empty" : "station-pill-value",
        s.latest === null ? "—" : `${s.latest.toFixed(1)} °C`,
      );
      if (s.latest === null) hasGap = true;
      pill.appendChild(value);
      pillRow.appendChild(pill);
    }
    body.appendChild(pillRow);
    if (hasGap) {
      body.appendChild(el("p", "panel-note", t("popup.p2.noStationTelemetry")));
    }
  }

  // The §5 chart — but only where a series exists. cold_store carries
  // the temp_c telemetry: solid actual, the band as horizontal dashed
  // limit lines, the now-marker, the shift axis. Every other zone gets
  // the honest empty state (no series in the twin -> no line drawn).
  body.appendChild(el("div", "popup-section-title", t("popup.p2.timeseries")));
  if (zoneId === "cold_store" && st.sim !== null && (cold[0]?.points.length ?? 0) > 0) {
    const shiftStartMs = shiftStart(st.sim.t0Ms);
    const series: Series[] = [
      {
        name: t("floor.coldSeries"),
        style: "solid",
        color: "#8fb0d9",
        points: cold[0].points.map((p) => ({
          x: shiftHour(p.at, shiftStartMs),
          y: p.value,
        })),
      },
    ];
    body.appendChild(
      buildChart(
        {
          series,
          limits: { values: [COLD_BAND_MIN, COLD_BAND_MAX], label: t("popup.p2.bandLabel") },
          nowX: shiftHour(tMs, shiftStartMs),
        },
        { width: 480, height: 170, title: t("floor.coldSeries") },
      ),
    );
  } else {
    body.appendChild(el("p", "panel-note", t("popup.p2.noTelemetry")));
  }

  // Alarms: the ▲ language, live from /v1/alarms. The route is a side
  // query — its failure renders a warning line, never a dead pop-up.
  // On the sim lane the route is refused BY NAME (O6): the same named
  // gap as P9/Logs — never the "failed" wording, because the lane is
  // working exactly as designed.
  const alarmHost = el("div", "violation-host");
  body.appendChild(el("div", "popup-section-title", t("popup.p2.violations")));
  body.appendChild(alarmHost);
  if (isSim()) {
    alarmHost.appendChild(el("p", "panel-note", t("alarms.simLaneGap")));
  } else {
    getJson<AlarmsResponse>("/v1/alarms")
      .then((res) => {
        if (disposedPopup(ctx.handle)) return;
        alarmHost.replaceChildren();
        // The window, not the wall: the route is the full truth, the
        // pop-up is a summary (violations.ts). The overflow count is
        // honest and points at P9 — never a silent truncation.
        const win = violationWindow(res.violations);
        if (win.shown.length === 0) {
          alarmHost.appendChild(el("p", "panel-note", t("popup.p2.noViolations")));
          return;
        }
        for (const v of win.shown) {
          const facts = Object.entries(v)
            .map(([k, val]) => `${k}: ${String(val)}`)
            .join(" · ");
          alarmHost.appendChild(el("p", "violation-chip", `▲ ${facts}`));
        }
        if (win.hidden > 0) {
          alarmHost.appendChild(
            el("p", "panel-note", t("popup.p2.moreViolations", { n: win.hidden })),
          );
        }
      })
      .catch((err) => {
        console.warn("alarms route failed:", err);
        if (disposedPopup(ctx.handle)) return;
        alarmHost.replaceChildren(
          el("p", "panel-warning", t("popup.p2.alarmsFailed")),
        );
      });
  }
};

/** The pop-up primitive replaces (or closes) handles; a late async
 * callback must not paint into a detached body. One check, two callers. */
function disposedPopup(handle: { el: HTMLElement }): boolean {
  return !document.contains(handle.el);
}