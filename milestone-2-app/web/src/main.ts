// N3/N4 — data-driven replay over the N2 floor plan: entity tokens
// derived from the canonical event log (position.ts mirrors motion.py
// exactly), one client clock with a scrub bar, per-zone WIP counters,
// and the N4 panels (panels.ts — orders / findings / escalations /
// gates / cold store / throughput, same pure (log, t) contract). The
// log is the source of truth; nothing on screen is fabricated.
//
// Deep-path imports (Babylon 9 canonical .js form — root imports pull the
// whole engine into the entry chunk; the hello-world B0 lesson).
import { Engine } from "@babylonjs/core/Engines/engine.js";
import { Scene } from "@babylonjs/core/scene.js";
import { ArcRotateCamera } from "@babylonjs/core/Cameras/arcRotateCamera.js";
import { HemisphericLight } from "@babylonjs/core/Lights/hemisphericLight.js";
import { Vector3 } from "@babylonjs/core/Maths/math.vector.js";
import { Color3, Color4 } from "@babylonjs/core/Maths/math.color.js";
import { StandardMaterial } from "@babylonjs/core/Materials/standardMaterial.js";
import { DynamicTexture } from "@babylonjs/core/Materials/Textures/dynamicTexture.js";
import { CreateBox } from "@babylonjs/core/Meshes/Builders/boxBuilder.js";
import { CreateGround } from "@babylonjs/core/Meshes/Builders/groundBuilder.js";
import type { Mesh } from "@babylonjs/core/Meshes/mesh.js";

import { fetchLayout, type Layout, type Room } from "./layout.ts";
import { wallsFromRooms } from "./floorplan.ts";
import { fetchLog, fetchSidecar, type EventRecord } from "./log.ts";
import { buildPaths, positionAt, scrubGridMax, wipAt, type Sim } from "./position.ts";
import {
  escalationsAt,
  findingsAt,
  gatesAt,
  ordersAt,
  telemetryAt,
  throughputAt,
  type SidecarFinding,
} from "./panels.ts";

// --- scene frame -------------------------------------------------------------

const canvas = document.getElementById("renderCanvas") as HTMLCanvasElement;
const engine = new Engine(canvas, true, { adaptToDeviceRatio: true });
const scene = new Scene(engine);
scene.clearColor = new Color4(0.07, 0.08, 0.09, 1);

const badgeEl = document.getElementById("badge");

function setBadge(text: string): void {
  if (badgeEl) badgeEl.textContent = text;
}

// --- geometry constants (rendering, not layout — Python owns the plan) -------

const WALL_H = 0.3;   // wall extrusion height, meters
const WALL_T = 0.12;  // wall thickness
const PAD_Y = 0.01;   // room pads sit just above the ground
const LABEL_Y = 0.04; // label plane above the pad
const ENT_SIZE = 0.36; // entity token footprint, meters
const ENT_Y = 0.45;   // entity float height — clear of walls, reads "on the belt"

// --- build ---------------------------------------------------------------------

function darken(hex: string, factor: number): Color3 {
  return Color3.FromHexString(hex).scale(factor);
}

function buildRooms(layout: Layout): void {
  for (const room of layout.floor.rooms) {
    const w = room.x1 - room.x0;
    const h = room.y1 - room.y0;
    const pad = CreateGround(`pad-${room.id}`, { width: w, height: h }, scene);
    pad.position.set((room.x0 + room.x1) / 2, PAD_Y, (room.y0 + room.y1) / 2);
    const mat = new StandardMaterial(`padMat-${room.id}`, scene);
    mat.diffuseColor = darken(room.color, 0.28); // muted floor; walls + labels carry the read
    mat.specularColor = Color3.Black();
    pad.material = mat;

    // Station label: name + the steps it hosts (all 12 legible on the plan).
    const label = CreateGround(
      `label-${room.id}`,
      { width: Math.min(w * 0.92, 3.4), height: Math.min(h * 0.6, 1.6) },
      scene,
    );
    label.position.set((room.x0 + room.x1) / 2, LABEL_Y, (room.y0 + room.y1) / 2);
    label.material = labelMaterial(room);
  }
}

function labelMaterial(room: Room): StandardMaterial {
  const tex = new DynamicTexture(`labelTex-${room.id}`, { width: 512, height: 256 }, scene, false);
  tex.hasAlpha = true;
  const ctx = tex.getContext() as CanvasRenderingContext2D;
  ctx.clearRect(0, 0, 512, 256);
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillStyle = "rgba(235, 238, 244, 0.95)";
  ctx.font = "bold 64px system-ui, sans-serif";
  ctx.fillText(room.label, 256, 100);
  ctx.fillStyle = "rgba(180, 188, 200, 0.85)";
  ctx.font = "36px system-ui, sans-serif";
  ctx.fillText(room.steps, 256, 172);
  tex.update();

  const mat = new StandardMaterial(`labelMat-${room.id}`, scene);
  mat.diffuseTexture = tex;
  mat.emissiveTexture = tex; // unlit: labels stay readable regardless of light angle
  mat.disableLighting = true;
  mat.specularColor = Color3.Black();
  mat.useAlphaFromDiffuseTexture = true;
  return mat;
}

function buildWalls(layout: Layout): void {
  // Walls are DERIVED from rooms + doors (floorplan.ts) — never shipped
  // pre-computed — so the plan cannot disagree with the room contract.
  const walls = wallsFromRooms(layout.floor.rooms, layout.floor.doors, layout.floor.doorWidth);
  const mat = new StandardMaterial("wallMat", scene);
  mat.diffuseColor = new Color3(0.55, 0.58, 0.63);
  mat.specularColor = new Color3(0.08, 0.08, 0.08);

  walls.forEach((s, i) => {
    const horiz = s.y0 === s.y1;
    const len = horiz ? s.x1 - s.x0 : s.y1 - s.y0;
    const wall = CreateBox(
      `wall-${i}`,
      { width: horiz ? len : WALL_T, height: WALL_H, depth: horiz ? WALL_T : len },
      scene,
    );
    wall.position.set((s.x0 + s.x1) / 2, WALL_H / 2, (s.y0 + s.y1) / 2);
    wall.material = mat;
  });
}

function buildConveyor(layout: Layout): void {
  // Seams as thin ribbon boxes, not lines: WebGL clamps line width to 1px,
  // and a conveyor belt should read as a belt on the plan.
  const seamMat = new StandardMaterial("seamMat", scene);
  seamMat.diffuseColor = new Color3(0.32, 0.36, 0.42);
  seamMat.specularColor = new Color3(0.05, 0.05, 0.05);
  const SEAM_W = 0.18;
  const SEAM_H = 0.04;

  layout.floor.conveyor.forEach((p, i) => {
    if (i === 0) return; // segments only: anchor[i-1] -> anchor[i]
    const q = layout.floor.conveyor[i - 1];
    const len = p.x - q.x; // the seams run strictly along +x (Python tests this)
    const seg = CreateBox(
      `seam-${i}`,
      { width: len, height: SEAM_H, depth: SEAM_W },
      scene,
    );
    seg.position.set((q.x + p.x) / 2, SEAM_H / 2 + 0.005, q.y);
    seg.material = seamMat;
  });

  // Dwell-station markers: the anchors entities will park at (N3).
  const markerMat = new StandardMaterial("markerMat", scene);
  markerMat.diffuseColor = new Color3(0.45, 0.5, 0.56);
  markerMat.specularColor = Color3.Black();
  layout.floor.conveyor.forEach((p, i) => {
    const marker = CreateBox(`station-${i}`, { width: 0.34, height: 0.06, depth: 0.34 }, scene);
    marker.position.set(p.x, 0.03, p.y);
    marker.material = markerMat;
  });
}

function buildScene(layout: Layout): void {
  // Ground slab: big enough to frame the whole building with margin.
  const xs = layout.floor.rooms.flatMap((r) => [r.x0, r.x1]);
  const ys = layout.floor.rooms.flatMap((r) => [r.y0, r.y1]);
  const cx = (Math.min(...xs) + Math.max(...xs)) / 2;
  const cy = (Math.min(...ys) + Math.max(...ys)) / 2;
  const ground = CreateGround(
    "ground",
    { width: Math.max(...xs) - Math.min(...xs) + 8, height: Math.max(...ys) - Math.min(...ys) + 8 },
    scene,
  );
  ground.position.set(cx, 0, cy);
  const groundMat = new StandardMaterial("groundMat", scene);
  groundMat.diffuseColor = new Color3(0.11, 0.12, 0.14);
  groundMat.specularColor = Color3.Black();
  ground.material = groundMat;

  buildRooms(layout);
  buildWalls(layout);
  buildConveyor(layout);

  // Locked top-down 2D camera — the architectural plan-view recipe from
  // hello-world B0: rotation pinned, pan + wheel zoom only.
  const camera = new ArcRotateCamera(
    "cam",
    -Math.PI / 2,
    0.01,
    16,
    new Vector3(cx, 0, cy),
    scene,
  );
  camera.attachControl(canvas, true);
  camera.lowerBetaLimit = camera.upperBetaLimit = 0.01; // no tilt, ever
  camera.lowerAlphaLimit = camera.upperAlphaLimit = -Math.PI / 2; // no spin
  camera.panningSensibility = 80;
  camera.wheelDeltaPercentage = 0.02;
  camera.pinchDeltaPercentage = 0.02;

  const light = new HemisphericLight("light", new Vector3(0, 1, 0), scene);
  light.intensity = 0.95;
}

// --- N3: replay state — entities, clock, WIP ------------------------------------

const app = {
  layout: null as Layout | null,
  events: [] as EventRecord[],
  sidecar: [] as SidecarFinding[],
  sim: null as Sim | null,
  entities: new Map<string, Mesh>(),
  entityMats: new Map<string, StandardMaterial>(),
  // Live clock follows the log tail (a completed replay just parks there);
  // dragging the scrub bar takes over. Same two-mode contract as
  // hello-world B2: scrubbing twice to the same minute lands on the
  // same numbers, because everything is a pure function of (log, t).
  live: true,
  scrubMin: 0,
};

const clockEl = document.getElementById("clock");
const scrubEl = document.getElementById("scrub") as HTMLInputElement | null;
const liveBtn = document.getElementById("liveBtn");
const wipRowsEl = document.getElementById("wipRows");
const wipTotalEl = document.getElementById("wipTotal");

type WipRow = { zone: string; fill: HTMLElement; count: HTMLElement };
const wipRows: WipRow[] = [];

// Which zones get WIP bars: every zone the step->zone map can route an
// entity to, plus "ship" (the parking anchor order_shipped parks at —
// motion.py's convention; the shipped step never maps to a floor zone).
// cold_store is ambient: no entity event references it, so it gets no
// bar here (its telemetry lands in the N4 panel).
function wipZoneOrder(layout: Layout): string[] {
  const wipZones = new Set([...Object.values(layout.stepZone), "ship"]);
  return layout.zones.map((z) => z.id).filter((id) => wipZones.has(id));
}

function buildWipPanel(layout: Layout): void {
  if (!wipRowsEl) return;
  const zoneColor = new Map(layout.zones.map((z) => [z.id, z.color]));
  for (const zone of wipZoneOrder(layout)) {
    const row = document.createElement("div");
    row.className = "wip-row";
    const name = document.createElement("span");
    name.className = "wip-name";
    name.textContent = zone.toUpperCase();
    const track = document.createElement("div");
    track.className = "wip-track";
    const fill = document.createElement("div");
    fill.className = "wip-fill";
    fill.style.background = zoneColor.get(zone) ?? "#888";
    track.appendChild(fill);
    const count = document.createElement("span");
    count.className = "wip-n";
    count.textContent = "0";
    row.append(name, track, count);
    wipRowsEl.appendChild(row);
    wipRows.push({ zone, fill, count });
  }
}

// --- N4: panels — orders / findings / escalations / gates / cold / throughput -----
//
// Every panel is a pure function of (log, t) — panels.ts mirrors
// milestone-1's viewer.replay() fold. The DOM update is signature-gated:
// the derivation runs every 0.1 min like the WIP bars, but the DOM is
// only touched when the derived rows actually changed.

const tpRowsEl = document.getElementById("tpRows");
const gateChipsEl = document.getElementById("gateChips");
const gateNonPassEl = document.getElementById("gateNonPass");
const coldTempEl = document.getElementById("coldTemp");
const coldSparkEl = document.getElementById("coldSpark") as HTMLCanvasElement | null;
const orderRowsEl = document.getElementById("orderRows");
const escRowsEl = document.getElementById("escRows");
const findRowsEl = document.getElementById("findRows");

type TpRow = { step: string; fill: HTMLElement; count: HTMLElement };
const tpRows: TpRow[] = [];
const gateChips: Record<string, HTMLElement> = {};

// Throughput rows follow the layout's step order (data, not code) —
// plus any step the log shows that stepZone doesn't know (defensive).
function buildThroughputPanel(layout: Layout): void {
  if (!tpRowsEl) return;
  for (const step of Object.keys(layout.stepZone)) addTpRow(step);
}

function addTpRow(step: string): TpRow | null {
  if (!tpRowsEl) return null;
  const existing = tpRows.find((r) => r.step === step);
  if (existing) return existing;
  const row = document.createElement("div");
  row.className = "wip-row";
  const name = document.createElement("span");
  name.className = "wip-name";
  name.textContent = step.toUpperCase();
  const track = document.createElement("div");
  track.className = "wip-track";
  const fill = document.createElement("div");
  fill.className = "wip-fill";
  fill.style.background = "#6f8fbf";
  track.appendChild(fill);
  const count = document.createElement("span");
  count.className = "wip-n";
  count.textContent = "0";
  row.append(name, track, count);
  tpRowsEl.appendChild(row);
  const tpRow = { step, fill, count };
  tpRows.push(tpRow);
  return tpRow;
}

function buildGateChips(): void {
  if (!gateChipsEl) return;
  for (const gate of ["pass", "conditional", "fail"]) {
    const chip = document.createElement("span");
    chip.className = `gate-chip ${gate}`;
    const b = document.createElement("b");
    b.textContent = "0";
    chip.append(document.createTextNode(`${gate} `), b);
    gateChipsEl.appendChild(chip);
    gateChips[gate] = b;
  }
}

function hhmm(ms: number | null): string {
  if (ms === null) return "-";
  return new Date(ms).toISOString().slice(11, 16);
}

function makeRow(title: string, badge: string | null, sub: string, detail: string | null): HTMLElement {
  const row = document.createElement("div");
  row.className = "panel-row";
  const head = document.createElement("div");
  head.className = "row-title";
  const id = document.createElement("span");
  id.className = "row-id";
  id.textContent = title;
  head.appendChild(id);
  if (badge !== null) {
    const b = document.createElement("span");
    b.className = `status-badge ${badge.toLowerCase()}`;
    b.textContent = badge;
    head.appendChild(b);
  }
  row.appendChild(head);
  if (sub) {
    const s = document.createElement("div");
    s.className = "row-sub";
    s.textContent = sub;
    row.appendChild(s);
  }
  if (detail) {
    const d = document.createElement("div");
    d.className = "row-detail";
    d.textContent = detail;
    row.appendChild(d);
  }
  return row;
}

function rebuildList(el: HTMLElement | null, note: string | null, build: () => HTMLElement[]): void {
  if (!el) return;
  const built = build();
  // Signature compare without re-rendering: stash the last HTML per list.
  const sig = JSON.stringify(built.map((n) => n.outerHTML));
  if (listSigs.get(el) === sig) return;
  listSigs.set(el, sig);
  el.textContent = "";
  if (built.length === 0 && note !== null) {
    const p = document.createElement("div");
    p.className = "panel-note";
    p.textContent = note;
    el.appendChild(p);
  }
  for (const node of built) el.appendChild(node);
}

const listSigs = new WeakMap<HTMLElement, string>();

// Cold-store sparkline: the temp_c series over the quality band. Pure
// canvas — no Babylon, redrawn only when the series changes.
function drawSparkline(series: { at: number; value: number }[]): void {
  if (!coldSparkEl) return;
  const ctx = coldSparkEl.getContext("2d");
  if (!ctx) return;
  const W = coldSparkEl.width;
  const H = coldSparkEl.height;
  ctx.clearRect(0, 0, W, H);
  const lo = Math.min(2.0, ...series.map((p) => p.value)) - 0.5;
  const hi = Math.max(6.0, ...series.map((p) => p.value)) + 0.5;
  const y = (v: number) => H - ((v - lo) / (hi - lo)) * H;
  // The band itself: green wash inside [2.0, 6.0].
  ctx.fillStyle = "rgba(127, 191, 127, 0.12)";
  ctx.fillRect(0, y(6.0), W, y(2.0) - y(6.0));
  ctx.strokeStyle = "#3a4150";
  ctx.beginPath();
  ctx.moveTo(0, y(2.0));
  ctx.lineTo(W, y(2.0));
  ctx.moveTo(0, y(6.0));
  ctx.lineTo(W, y(6.0));
  ctx.stroke();
  if (series.length === 0) return;
  // x spread across the series' own time span (first -> last reading).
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
  ctx.fillStyle = last.value < 2.0 || last.value > 6.0 ? "#d97f7f" : "#7fbf7f";
  ctx.beginPath();
  ctx.arc(x(last.at), y(last.value), 2.5, 0, Math.PI * 2);
  ctx.fill();
}

let lastColdSig = "";

function updatePanels(tMin: number): void {
  const sim = app.sim;
  if (!sim) return;
  const tMs = sim.t0Ms + tMin * 60_000;

  // Throughput — cumulative per step, bars scale to the largest count.
  const tp = throughputAt(app.events, tMs);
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
  const g = gatesAt(app.events, tMs);
  for (const gate of Object.keys(gateChips)) {
    gateChips[gate].textContent = String(g.counts[gate as keyof typeof g.counts]);
  }
  rebuildList(gateNonPassEl, "all gates passed", () =>
    g.non_pass.map((np) =>
      makeRow(np.entity_id, np.gate.toUpperCase(), `step ${np.step} · score ${String(np.score_total)}`,
              np.reasons.length > 0 ? `reasons: ${np.reasons.join(", ")}` : null),
    ),
  );

  // Cold store — latest °C + band check + sparkline.
  const cold = telemetryAt(app.events, tMs, "cold_store", "temp_c");
  const coldSig = JSON.stringify(cold);
  if (coldSig !== lastColdSig) {
    lastColdSig = coldSig;
    const series = cold[0]?.points ?? [];
    const latest = cold[0]?.latest ?? null;
    if (coldTempEl) {
      coldTempEl.textContent = latest === null ? "--" : `${latest.toFixed(1)} °C`;
      coldTempEl.classList.toggle("out-of-band", latest !== null && (latest < 2.0 || latest > 6.0));
    }
    drawSparkline(series);
  }

  // Orders — lifecycle rows.
  rebuildList(orderRowsEl, "no orders yet", () =>
    ordersAt(app.events, tMs).map((o) =>
      makeRow(o.order_id, o.status, `${o.customer} · ${o.product} · ${o.qty_cans} cans / ${o.qty_boxes} boxes`,
              `placed ${hhmm(o.placed_at)} · shipped ${hhmm(o.shipped_at)} · closed ${hhmm(o.closed_at)}`),
    ),
  );

  // Escalations — opened/resolved rows.
  rebuildList(escRowsEl, "no escalations", () =>
    escalationsAt(app.events, tMs).map((e) =>
      makeRow(e.escalation_id, e.resolved_at !== null ? "RESOLVED" : "OPEN",
              `${e.severity} · ${e.entity_id ?? "-"} · ${e.step ?? "-"}`,
              e.resolution !== null ? e.resolution : e.detail),
    ),
  );

  // Findings — the log outranks the sidecar, at every cursor.
  rebuildList(findRowsEl, "no findings — clean shift", () =>
    findingsAt(app.events, app.sidecar, tMs).map((f) =>
      makeRow(f.finding_id, f.status.toUpperCase(), `${f.source} · ${f.check}`,
              f.status === "resolved"
                ? `resolved by ${f.resolved_by ?? "?"}: ${f.resolution ?? "-"}`
                : f.sentence),
    ),
  );
}

function entityMaterial(kind: string): StandardMaterial {
  let mat = app.entityMats.get(kind);
  if (!mat) {
    const hex = app.layout?.kindColors[kind] ?? "#c8c8c8";
    mat = new StandardMaterial(`entMat-${kind}`, scene);
    mat.diffuseColor = Color3.FromHexString(hex);
    mat.emissiveColor = Color3.FromHexString(hex).scale(0.22); // kind reads on the dark floor
    mat.specularColor = new Color3(0.1, 0.1, 0.1);
    app.entityMats.set(kind, mat);
  }
  return mat;
}

async function rebuildEntities(): Promise<void> {
  const sim = app.sim;
  if (!sim) return;
  for (const view of app.entities.values()) view.dispose();
  app.entities.clear();
  for (const path of sim.paths.values()) {
    const mesh = CreateBox(
      `ent-${path.id}`,
      { width: ENT_SIZE, height: ENT_SIZE * 0.7, depth: ENT_SIZE },
      scene,
    );
    mesh.position.y = ENT_Y;
    mesh.material = entityMaterial(path.kind);
    mesh.setEnabled(false); // off-floor until its first stop
    app.entities.set(path.id, mesh);
  }
}

// --- the shared clock -----------------------------------------------------------

function currentMinute(): number {
  const sim = app.sim;
  if (!sim) return 0;
  return app.live ? sim.tailMin : Math.min(app.scrubMin, sim.tailMin);
}

// The scrub bar's max: the log tail rounded UP to the slider's own step
// grid (index.html), so the last partial step — where the demo's
// resolutions land in the committed evidence — is reachable by scrubbing
// instead of LIVE-only (REVIEW.md). The step is read from the element:
// one grid, one source of truth.
function scrubMaxMin(): number {
  if (!app.sim) return 0;
  const step = Number(scrubEl?.step) || 0.5;
  return scrubGridMax(app.sim.tailMin, step);
}

function factoryClock(t0Ms: number, tMin: number): string {
  const d = new Date(t0Ms + tMin * 60_000);
  return d.toISOString().slice(11, 16); // HH:MM of the simulated plant clock
}

let lastWipMin = Number.NaN;

function updateWip(tMin: number): void {
  const sim = app.sim;
  if (!sim || !wipTotalEl) return;
  const tMs = sim.t0Ms + tMin * 60_000;
  const w = wipAt(sim.paths, tMs, sim.ctx);
  let max = 4; // scale floor: short bars for small counts, never /0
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
  wipTotalEl.textContent = `on floor: ${total}`;
}

function renderMinute(tMin: number): void {
  const sim = app.sim;
  if (!sim) return;
  const tMs = sim.t0Ms + tMin * 60_000;

  for (const [entityId, mesh] of app.entities) {
    const path = sim.paths.get(entityId);
    if (!path) continue;
    const pos = positionAt(path, tMs, sim.ctx);
    if (pos === null) {
      mesh.setEnabled(false);
    } else {
      mesh.setEnabled(true);
      mesh.position.x = pos.x;
      mesh.position.z = pos.y; // plan (x, y) -> Babylon (x, z)
    }
  }

  if (clockEl) {
    clockEl.textContent = `${factoryClock(sim.t0Ms, tMin)} · minute ${tMin.toFixed(1)}`;
  }
  // The scrub bar follows the live clock; dragging it takes over.
  if (scrubEl && app.live) scrubEl.value = String(tMin);

  // WIP + panels refresh at 0.1-min granularity — same clock, not every frame.
  if (Number.isNaN(lastWipMin) || Math.abs(tMin - lastWipMin) >= 0.1) {
    lastWipMin = tMin;
    updateWip(tMin);
    updatePanels(tMin);
  }
}

// --- log polling -------------------------------------------------------------------

// Poll hygiene (REVIEW.md, low cluster + the stale badge): setInterval
// stacks a new poll on top of a slow one, a corrupt mid-file line stalls
// the replay forever while the badge keeps claiming "live", and a
// deterministic re-run into the same run-dir yields the same count and
// the same final event_id with different payloads. Each gets a guard.
let pollInFlight = false;
let pollFailures = 0;
const STALE_AFTER = 3; // consecutive failed polls (~6 s) before "stale"

async function poll(): Promise<void> {
  if (pollInFlight) return; // a slow server must not stack polls: two
                            // overlapping rebuilds leave a stale sim
                            // under a fresh mesh, and it persists
  pollInFlight = true;
  try {
    const [events, sidecar] = await Promise.all([fetchLog(), fetchSidecar()]);
    // The sidecar can change without a new event (the agent's
    // report_finding write path) — panels follow both.
    const sidecarChanged = JSON.stringify(sidecar) !== JSON.stringify(app.sidecar);
    app.sidecar = sidecar;
    if (events.length === 0) {
      // An empty log can still carry sidecar findings (report_finding is
      // the one write path that never touches events.jsonl) — sync the
      // sidecar before returning. Nothing to rebuild: no events, no sim.
      if (sidecarChanged) updatePanels(currentMinute());
      return;
    }
    // Whole-log comparison, not tail-only: same count + same final
    // event_id with different payloads is a re-run, not "unchanged".
    // At this log scale the stringify is noise; the expensive part
    // (rebuild) stays gated behind eventsChanged.
    const eventsChanged = JSON.stringify(events) !== JSON.stringify(app.events);
    if (eventsChanged) {
      app.events = events;
      app.sim = await buildPaths(events, app.layout!);
      await rebuildEntities();
      if (scrubEl) scrubEl.max = String(scrubMaxMin());
    }
    if (eventsChanged || sidecarChanged) updatePanels(currentMinute());
    if (pollFailures > 0) {
      // Readable again — take the stale badge down.
      pollFailures = 0;
      setBadge(app.live ? "N4 · replay (live)" : "N4 · scrub");
    }
  } catch (err) {
    pollFailures += 1;
    console.warn("poll failed:", err);
    if (pollFailures === STALE_AFTER) {
      // The parse layer is deliberately loud; the UI must not hide the
      // smoke alarm. After STALE_AFTER consecutive failures the data on
      // screen is frozen, so the badge says so (REVIEW.md).
      setBadge("replay stale — log unreadable");
    }
  } finally {
    pollInFlight = false;
  }
}

// --- boot ------------------------------------------------------------------------

async function boot(): Promise<void> {
  const [layout, events, sidecar] = await Promise.all([
    fetchLayout(),
    fetchLog(),
    fetchSidecar(),
  ]);
  app.layout = layout;
  app.events = events;
  app.sidecar = sidecar;
  buildScene(layout);
  buildWipPanel(layout);
  buildThroughputPanel(layout);
  buildGateChips();

  app.sim = await buildPaths(events, layout);
  await rebuildEntities();

  // Scrub bar: one client clock, two modes. Dragging pauses live and
  // drives the same positionAt() the render loop uses — scrubbing twice
  // to the same minute must land on the same numbers. The max rides the
  // step grid so the tail's last partial minute stays reachable.
  if (scrubEl) {
    scrubEl.max = String(scrubMaxMin());
    scrubEl.value = String(app.sim.tailMin);
    scrubEl.addEventListener("input", () => {
      app.live = false;
      app.scrubMin = Number(scrubEl.value);
      setBadge("N4 · scrub");
    });
  }
  liveBtn?.addEventListener("click", () => {
    app.live = true;
    setBadge("N4 · replay (live)");
  });

  engine.runRenderLoop(() => {
    renderMinute(currentMinute());
    scene.render();
  });
  window.setInterval(poll, 2000);
  window.addEventListener("resize", () => engine.resize());

  setBadge(events.length === 0 ? "waiting for events…" : "N4 · replay (live)");
}

boot().catch((err) => {
  console.error(err);
  setBadge("error — see console");
});