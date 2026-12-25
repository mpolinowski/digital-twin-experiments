// B1 — the toy factory floor: five zone pads with DynamicTexture labels,
// three totes walking the flow on a shared clock, fed by the canonical
// log the Python side paces out. Deep-path imports (Babylon 9 canonical
// .js form — root imports pull the whole engine into the entry chunk).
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
import { CreateLines } from "@babylonjs/core/Meshes/Builders/linesBuilder.js";

import { fetchLayout, type Layout } from "./layout.ts";
import { fetchLog, type EventRecord } from "./log.ts";
import { buildTimeline, positionAt, type Timeline } from "./position.ts";
import { ordersState, throughput, coldStore } from "./panels.ts";

// --- scene frame -------------------------------------------------------------

const canvas = document.getElementById("renderCanvas") as HTMLCanvasElement;
const engine = new Engine(canvas, true, { adaptToDeviceRatio: true });
const scene = new Scene(engine);
scene.clearColor = new Color4(0.07, 0.08, 0.09, 1);

// Locked top-down 2D camera — the skill's architectural plan-view recipe:
// rotation pinned, pan + wheel zoom only. Same recipe milestone-2 N2 uses.
const camera = new ArcRotateCamera(
  "cam",
  -Math.PI / 2,
  0.01,
  26,
  new Vector3(0, 0, 0),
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

// Factory floor under everything.
const floor = CreateGround("floor", { width: 30, height: 24 }, scene);
floor.position.y = -0.02;
const floorMat = new StandardMaterial("floorMat", scene);
floorMat.diffuseColor = new Color3(0.13, 0.14, 0.16);
floor.material = floorMat;

// --- dynamic pieces (built once the layout arrives) --------------------------

type ToteView = { mesh: ReturnType<typeof CreateBox>; color: string };

const app = {
  layout: null as Layout | null,
  events: [] as EventRecord[],
  timeline: null as Timeline | null,
  totes: new Map<string, ToteView>(),
  // Live clock: anchored to the log tail (the scene follows the server's
  // emit pace, not wall-minute == shift-minute). Scrub (B2) takes over.
  anchorWallMs: 0,
  anchorMin: 0,
  tailMin: 0,
  live: true,
  scrubMin: 0,
};

const clockEl = document.getElementById("clock");
const badgeEl = document.getElementById("badge");
const scrubEl = document.getElementById("scrub") as HTMLInputElement | null;
const liveBtn = document.getElementById("liveBtn");

// Panel DOM (B3) — rebuilt from the pure derivations in panels.ts.
const ordersBody = document.querySelector("#ordersTable tbody")!;
const shippedEl = document.getElementById("shippedCount")!;
const wipEl = document.getElementById("wipCount")!;
const arrivedEl = document.getElementById("arrivedCount")!;
const tempLatestEl = document.getElementById("tempLatest")!;
const tempLineEl = document.getElementById("tempLine")!;
const tempRangeEl = document.getElementById("tempRange")!;

function flatLabelMaterial(name: string, layoutZone: { color: string; label: string }): StandardMaterial {
  const tex = new DynamicTexture(`${name}Tex`, { width: 512, height: 256 }, scene, false);
  const ctx = tex.getContext() as CanvasRenderingContext2D;
  ctx.fillStyle = layoutZone.color;
  ctx.fillRect(0, 0, 512, 256);
  ctx.fillStyle = "rgba(20, 22, 26, 0.92)";
  ctx.font = "bold 72px system-ui, sans-serif";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(layoutZone.label, 256, 128);
  tex.update();
  const mat = new StandardMaterial(name, scene);
  mat.diffuseTexture = tex;
  mat.specularColor = Color3.Black();
  return mat;
}

function buildScene(layout: Layout): void {
  // Flow path: straight segments between consecutive zone anchors.
  const anchors = layout.flow.map(
    (z) => new Vector3(layout.zones.find((zone) => zone.id === z)!.x, 0.02, layout.zones.find((zone) => zone.id === z)!.z),
  );
  CreateLines("flow", { points: anchors }, scene);
  const flowMat = new StandardMaterial("flowMat", scene);
  flowMat.emissiveColor = new Color3(0.35, 0.38, 0.42);
  flowMat.disableLighting = true;
  scene.getMeshByName("flow")!.material = flowMat;

  for (const zone of layout.zones) {
    const pad = CreateGround(
      `pad-${zone.id}`,
      { width: zone.w, height: zone.h },
      scene,
    );
    pad.position.set(zone.x, 0, zone.z);
    pad.material = flatLabelMaterial(`padMat-${zone.id}`, zone);
  }

  for (const tote of layout.totes) {
    const mesh = CreateBox(`tote-${tote.id}`, { width: 1.3, height: 1.0, depth: 1.3 }, scene);
    mesh.position.y = 0.5;
    mesh.setEnabled(false); // off-floor until its first arrival
    const mat = new StandardMaterial(`toteMat-${tote.id}`, scene);
    mat.diffuseColor = Color3.FromHexString(tote.color);
    mat.specularColor = new Color3(0.15, 0.15, 0.15);
    mesh.material = mat;
    app.totes.set(tote.id, { mesh, color: tote.color });
  }
}

// --- the shared clock ----------------------------------------------------------

function currentMinute(): number {
  if (!app.timeline || !app.layout) return 0;
  if (!app.live) return app.scrubMin;
  // Follow the log tail, advancing at the server's emit pace. If a poll
  // lands ahead of the clock (server burst), the clock jumps with it.
  const driftMin = (Date.now() - app.anchorWallMs) / 1000 / app.layout.paceSPerMin;
  return Math.min(app.tailMin, Math.max(0, app.anchorMin + driftMin));
}

function reanchor(minute: number): void {
  app.anchorWallMs = Date.now();
  app.anchorMin = minute;
}

// Panels: same clock, same log, recomputed at t — never forward-only,
// so scrubbing back shows exactly what scrubbing forward showed.
let lastPanelMin = Number.NaN;

function updatePanels(tMin: number): void {
  if (!app.timeline) return;
  const t0Ms = app.timeline.t0Ms;

  ordersBody.replaceChildren();
  for (const order of ordersState(app.events, tMin, t0Ms)) {
    const row = document.createElement("tr");
    const cells = [order.orderId, order.toteId, String(order.qty), order.status, order.currentZone ?? "—"];
    for (const text of cells) {
      const td = document.createElement("td");
      td.textContent = text;
      row.appendChild(td);
    }
    if (order.status === "shipped") row.lastElementChild?.classList.add("status-shipped");
    ordersBody.appendChild(row);
  }

  const tp = throughput(app.events, tMin, t0Ms);
  shippedEl.textContent = String(tp.shipped);
  wipEl.textContent = String(tp.wip);
  arrivedEl.textContent = String(tp.arrivals);

  const cs = coldStore(app.events, tMin, t0Ms);
  if (cs.latest === null) {
    tempLatestEl.textContent = "—";
    tempLatestEl.classList.remove("out-of-range");
    tempLineEl.setAttribute("points", "");
    tempRangeEl.textContent = "no readings yet";
  } else {
    tempLatestEl.textContent = `${cs.latest.toFixed(1)} °C`;
    // Safe band for this toy: 2.0–6.0 °C (the seeded wobble lives inside).
    tempLatestEl.classList.toggle("out-of-range", cs.latest < 2.0 || cs.latest > 6.0);
    const n = cs.series.length;
    const lo = cs.min!;
    const hi = Math.max(cs.max!, lo + 0.1); // flat series still gets a visible band
    const yOf = (v: number) => 30 - ((v - lo) / (hi - lo)) * 28;
    let pts: string;
    if (n === 1) {
      // A single point draws nothing as a polyline — show a stub segment.
      const y = yOf(cs.series[0]).toFixed(1);
      pts = `58,${y} 62,${y}`;
    } else {
      pts = cs.series
        .map((v, i) => `${((i / (n - 1)) * 120).toFixed(1)},${yOf(v).toFixed(1)}`)
        .join(" ");
    }
    tempLineEl.setAttribute("points", pts);
    tempRangeEl.textContent = `min ${lo.toFixed(1)} / max ${hi.toFixed(1)} · ${n} readings`;
  }
}

function renderMinute(tMin: number): void {
  if (!app.timeline || !app.layout) return;
  for (const [toteId, view] of app.totes) {
    const stops = app.timeline.stopsByTote.get(toteId) ?? [];
    const pos = positionAt(
      stops,
      app.timeline.zonePos,
      tMin,
      app.layout.dwellMin,
      app.layout.travelMin,
    );
    if (pos === null) {
      view.mesh.setEnabled(false);
    } else {
      view.mesh.setEnabled(true);
      view.mesh.position.x = pos.x;
      view.mesh.position.z = pos.z;
    }
  }
  if (clockEl) clockEl.textContent = `shift minute ${tMin.toFixed(1)}`;
  // The scrub bar follows the live clock; dragging it takes over (B2).
  if (scrubEl && app.live) scrubEl.value = String(tMin);

  // Panels refresh at 0.1-min granularity — same clock, just not every
  // frame (the table rebuild is the expensive part, and 10 Hz is plenty).
  if (Number.isNaN(lastPanelMin) || Math.abs(tMin - lastPanelMin) >= 0.1) {
    lastPanelMin = tMin;
    updatePanels(tMin);
  }
}

// --- log polling ---------------------------------------------------------------

async function poll(): Promise<void> {
  try {
    const events = await fetchLog();
    if (events.length === 0) return;
    if (app.events.length === events.length && app.events.at(-1)?.event_id === events.at(-1)?.event_id) {
      return; // unchanged — skip the rebuild
    }
    app.events = events;
    const timeline = buildTimeline(events, app.layout!);
    const grew = timeline.tailMin > app.tailMin;
    app.timeline = timeline;
    app.tailMin = timeline.tailMin;
    if (grew) reanchor(timeline.tailMin);
  } catch (err) {
    console.warn("poll failed:", err);
  }
}

// --- boot ------------------------------------------------------------------------

function setBadge(text: string): void {
  if (badgeEl) badgeEl.textContent = text;
}

function goLive(): void {
  reanchor(app.tailMin);
  app.live = true;
  setBadge("live");
}

async function boot(): Promise<void> {
  const layout = await fetchLayout();
  app.layout = layout;
  buildScene(layout);

  // Scrub bar: one client clock, two modes. Dragging pauses live and
  // drives the same positionAt() the render loop uses — scrubbing twice
  // to the same minute must land on the same numbers (B2's contract).
  if (scrubEl) {
    scrubEl.max = String(layout.shiftLenMin);
    scrubEl.addEventListener("input", () => {
      app.live = false;
      app.scrubMin = Number(scrubEl.value);
      setBadge("scrub");
    });
  }
  liveBtn?.addEventListener("click", goLive);

  // Anchor the live clock from the first poll: wall-time now == log tail.
  await poll();
  reanchor(app.tailMin);

  engine.runRenderLoop(() => {
    renderMinute(currentMinute());
    scene.render();
  });
  window.setInterval(poll, 500);
  window.addEventListener("resize", () => engine.resize());

  setBadge("live");
}

boot().catch((err) => {
  console.error(err);
  if (badgeEl) badgeEl.textContent = "error — see console";
});