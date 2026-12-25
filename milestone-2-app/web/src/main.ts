// N2 — the static 2D floor plan: rooms, walls, station labels, conveyor
// seams, all derived from /layout.json (zones.py owns the data). No
// entities yet (N3), no panels (N4) — this milestone is the architecture.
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

import { fetchLayout, type Layout, type Room } from "./layout.ts";
import { wallsFromRooms } from "./floorplan.ts";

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

// --- boot ------------------------------------------------------------------------

async function boot(): Promise<void> {
  const layout = await fetchLayout();
  buildScene(layout);
  setBadge("N2 · static plan");

  engine.runRenderLoop(() => scene.render());
  window.addEventListener("resize", () => engine.resize());
}

boot().catch((err) => {
  console.error(err);
  setBadge("error — see console");
});