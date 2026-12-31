// The Babylon renderer — the ONLY module in this app that touches
// Babylon (DESIGN §3.3: "We keep Babylon (2D plan view proven; Blender
// mesh.npz is the 3D seam)"). Everything here is rendering infrastructure
// lifted from m2's main.ts: same geometry constants, same locked
// top-down camera recipe, same kind->material mapping. No domain logic
// behind it — positions come in from position.ts (pure), events are
// picked out as {kind, id} and handed back up.
//
// m8 T5 — the bundle seam: Babylon is a LAZY chunk. The static graph
// below carries TYPES only (erased at build — verbatimModuleSyntax);
// every VALUE arrives through loadBabylon()'s one awaited dynamic
// import, so the engine's bulk rides a chunk the browser fetches when
// the floor panel mounts and the entry chunk stays shell-sized. Deep
// .js paths, not the root import (Babylon 9 canonical form — root
// imports pull the whole engine into the entry chunk; the hello-world
// B0 lesson). The import-graph gate's ALLOWED_EXTERNAL lists exactly
// these, its scanner reads the dynamic import("...") form too, and a
// test pins this file as the ONE place the seam lives — the one-file
// claim is enforced, not just commented.
//
// A failed chunk load is a NAMED failure (FloorChunkLoadError): the
// WebGL arm in index.ts keeps its signed-off string, and the chunk arm
// says what actually happened — the two never trade places.
import type { Engine } from "@babylonjs/core/Engines/engine.js";
import type { Scene } from "@babylonjs/core/scene.js";
import type { Mesh } from "@babylonjs/core/Meshes/mesh.js";
import type { StandardMaterial } from "@babylonjs/core/Materials/standardMaterial.js";
import type { Color3 } from "@babylonjs/core/Maths/math.color.js";
// Type-only on purpose: these names are erased at build, so the entry
// chunk carries zero Babylon. mountFloor's local bindings of the same
// names carry the VALUES — type annotations resolve to the imports
// above, `new` resolves to the locals.

import type { Layout, Room } from "./layout.ts";
import { wallsFromRooms } from "./floorplan.ts";
import { positionAt, type Sim } from "./position.ts";

// --- geometry constants (rendering, not layout — Python owns the plan) -------
// Byte-faithful from m2 main.ts.

const WALL_H = 0.3;    // wall extrusion height, meters
const WALL_T = 0.12;   // wall thickness
const PAD_Y = 0.01;    // room pads sit just above the ground
const LABEL_Y = 0.04;  // label plane above the pad
const ENT_SIZE = 0.36; // entity token footprint, meters
const ENT_Y = 0.45;    // entity float height — clear of walls, reads "on the belt"
const SEAM_W = 0.18;   // conveyor seam ribbon width
const SEAM_H = 0.04;   // conveyor seam ribbon height

export interface FloorPick {
  kind: "entity" | "zone" | "device" | "ground";
  id: string;
  /** Where the pick landed, in plan coords (x east, z = plan y north) —
   * attached for zone/ground/device picks, the surfaces a placement can
   * land on or reference. Entity picks carry it too (harmless; no
   * consumer today). Absent only when the ray hit nothing. */
  point?: { x: number; z: number };
}

/** A placed device as the renderer sees it — id + plan coords, nothing
 * else. The renderer knows no device domain; index.ts folds the doc
 * down to this seam. */
export interface FloorDeviceMarker {
  id: string;
  x: number;
  y: number;
}

export interface FloorRenderer {
  /** (Re)build entity meshes from sim.paths — after a log rebuild. */
  syncEntities(sim: Sim): void;
  /** (Re)build the placed-device markers (O7) — after a devices-doc
   * change. The mailbox is the doc's home; this is its floor face. */
  syncDevices(devices: FloorDeviceMarker[]): void;
  /** Place every entity for tMs — the pure positionAt fold, per frame. */
  renderPositions(sim: Sim, tMs: number): void;
  /** Per-frame hook (the floor index registers clock/WIP/pill updates). */
  onFrame(cb: () => void): void;
  resize(): void;
  dispose(): void;
}

export interface MountedFloor {
  renderer: FloorRenderer;
  engine: Engine;
  scene: Scene;
}

/** The chunk-load failure, named: the browser could not fetch the
 * renderer's lazy Babylon chunk (the connection dropped, or a stale
 * page points at a replaced deploy). NOT a WebGL verdict — index.ts
 * names the two failures differently, and the signed-off WebGL string
 * keeps its bytes. */
export class FloorChunkLoadError extends Error {
  constructor(cause: unknown) {
    super("the floor renderer's lazy chunk failed to load", { cause });
    this.name = "FloorChunkLoadError";
  }
}

/** The seam's one door: every Babylon VALUE, one awaited load. The
 * rejection that climbs out of here is the CHUNK's, never the
 * device's — the device's verdict is whatever mountFloor throws after
 * this resolves. */
async function loadBabylon() {
  try {
    return await Promise.all([
      import("@babylonjs/core/Engines/engine.js"),
      import("@babylonjs/core/scene.js"),
      import("@babylonjs/core/Cameras/arcRotateCamera.js"),
      import("@babylonjs/core/Lights/hemisphericLight.js"),
      import("@babylonjs/core/Maths/math.vector.js"),
      import("@babylonjs/core/Maths/math.color.js"),
      import("@babylonjs/core/Materials/standardMaterial.js"),
      import("@babylonjs/core/Materials/Textures/dynamicTexture.js"),
      import("@babylonjs/core/Meshes/Builders/boxBuilder.js"),
      import("@babylonjs/core/Meshes/Builders/groundBuilder.js"),
      // Side-effect registration (the O2 pick fix, unchanged by the
      // seam): the pure Scene ships a dummy scene.pick() stub; this
      // specifier registers the real Ray implementation onto
      // Scene.prototype (RegisterRay). Without it, clicks never pick.
      import("@babylonjs/core/Culling/ray.js"),
    ]);
  } catch (err) {
    throw new FloorChunkLoadError(err);
  }
}

export async function mountFloor(
  container: HTMLElement,
  layout: Layout,
  onPick: (pick: FloorPick) => void,
): Promise<MountedFloor> {
  // The local bindings shadow the module-scope type-only imports
  // (values here, types there — verbatimModuleSyntax keeps the types
  // out of the bundle either way).
  const [
    { Engine },
    { Scene },
    { ArcRotateCamera },
    { HemisphericLight },
    { Vector3 },
    { Color3, Color4 },
    { StandardMaterial },
    { DynamicTexture },
    { CreateBox },
    { CreateGround },
  ] = await loadBabylon();

  function darken(hex: string, factor: number): Color3 {
    return Color3.FromHexString(hex).scale(factor);
  }

  const canvas = document.createElement("canvas");
  canvas.className = "floor-canvas";
  container.appendChild(canvas);

  const engine = new Engine(canvas, true, { adaptToDeviceRatio: true });
  const scene = new Scene(engine);
  scene.clearColor = new Color4(0.07, 0.08, 0.09, 1);

  // --- static scene ----------------------------------------------------------

  function buildRooms(): void {
    for (const room of layout.floor.rooms) {
      const w = room.x1 - room.x0;
      const h = room.y1 - room.y0;
      const pad = CreateGround(`pad-${room.id}`, { width: w, height: h }, scene);
      pad.position.set((room.x0 + room.x1) / 2, PAD_Y, (room.y0 + room.y1) / 2);
      const mat = new StandardMaterial(`padMat-${room.id}`, scene);
      mat.diffuseColor = darken(room.color, 0.28); // muted floor; walls + labels carry the read
      mat.specularColor = Color3.Black();
      pad.material = mat;
      // Zone pads are pick targets (click -> line pop-up); the metadata
      // is the whole contract — the renderer knows no room ids.
      pad.metadata = { kind: "zone", id: room.id };

      // Station label: name + the steps it hosts (all 12 legible on the plan).
      // Top-centre, not room-centre: the belt runs through each room's middle
      // and entities ride it (ENT_Y floats above LABEL_Y), so a centred label
      // sat directly under the traffic and got obscured by passing boxes.
      // Hugging the top wall keeps the name readable at a glance.
      const labelW = Math.min(w * 0.92, 3.4);
      const labelH = Math.min(h * 0.42, 1.1);
      const label = CreateGround(
        `label-${room.id}`,
        { width: labelW, height: labelH },
        scene,
      );
      label.position.set(
        (room.x0 + room.x1) / 2,
        LABEL_Y,
        room.y1 - labelH / 2 - 0.12,
      );
      label.material = labelMaterial(room, labelW, labelH);
      label.isPickable = false; // the pad beneath takes the click
    }
  }

  function labelMaterial(room: Room, planeW: number, planeH: number): StandardMaterial {
    // Texture matched to the plane's aspect so the stretched text stays
    // proportional; the name auto-shrinks to fit — "RECEIVING DOCK" at 64px
    // overflowed a 512px canvas and its ends were clipped.
    const texW = 512;
    const texH = Math.max(64, Math.round((texW * planeH) / planeW));
    const tex = new DynamicTexture(`labelTex-${room.id}`, { width: texW, height: texH }, scene, false);
    tex.hasAlpha = true;
    const ctx = tex.getContext() as CanvasRenderingContext2D;
    ctx.clearRect(0, 0, texW, texH);
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    const maxW = texW - 40;
    let px = Math.min(64, Math.floor(texH * 0.42));
    ctx.font = `bold ${px}px system-ui, sans-serif`;
    const nameW = ctx.measureText(room.label).width;
    if (nameW > maxW) {
      px = Math.max(20, Math.floor((px * maxW) / nameW));
      ctx.font = `bold ${px}px system-ui, sans-serif`;
    }
    ctx.fillStyle = "rgba(235, 238, 244, 0.95)";
    ctx.fillText(room.label, texW / 2, Math.round(texH * 0.36));
    let spx = Math.max(18, Math.floor(px * 0.56));
    ctx.font = `${spx}px system-ui, sans-serif`;
    const stepsW = ctx.measureText(room.steps).width;
    if (stepsW > maxW) {
      spx = Math.max(14, Math.floor((spx * maxW) / stepsW));
      ctx.font = `${spx}px system-ui, sans-serif`;
    }
    ctx.fillStyle = "rgba(180, 188, 200, 0.85)";
    ctx.fillText(room.steps, texW / 2, Math.round(texH * 0.64));
    tex.update();

    const mat = new StandardMaterial(`labelMat-${room.id}`, scene);
    mat.diffuseTexture = tex;
    mat.emissiveTexture = tex; // unlit: labels stay readable regardless of light angle
    mat.disableLighting = true;
    mat.specularColor = Color3.Black();
    mat.useAlphaFromDiffuseTexture = true;
    return mat;
  }

  function buildWalls(): void {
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
      wall.isPickable = false;
    });
  }

  function buildConveyor(): void {
    // Seams as thin ribbon boxes, not lines: WebGL clamps line width to 1px,
    // and a conveyor belt should read as a belt on the plan.
    const seamMat = new StandardMaterial("seamMat", scene);
    seamMat.diffuseColor = new Color3(0.32, 0.36, 0.42);
    seamMat.specularColor = new Color3(0.05, 0.05, 0.05);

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
      seg.isPickable = false;
    });

    // Dwell-station markers: the anchors entities park at.
    const markerMat = new StandardMaterial("markerMat", scene);
    markerMat.diffuseColor = new Color3(0.45, 0.5, 0.56);
    markerMat.specularColor = Color3.Black();
    layout.floor.conveyor.forEach((p, i) => {
      const marker = CreateBox(`station-${i}`, { width: 0.34, height: 0.06, depth: 0.34 }, scene);
      marker.position.set(p.x, 0.03, p.y);
      marker.material = markerMat;
      marker.isPickable = false;
    });
  }

  function buildGround(): { cx: number; cy: number } {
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
    // Ground is a pick target (O7): placement mode consumes ground picks
    // (a spot outside every room is still a spot). index.ts decides what
    // a ground pick MEANS — nothing is armed, it means nothing.
    ground.isPickable = true;
    ground.metadata = { kind: "ground", id: "ground" };
    return { cx, cy };
  }

  const { cx, cy } = buildGround();
  buildRooms();
  buildWalls();
  buildConveyor();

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

  // --- picking: click -> {kind, id} or nothing --------------------------------

  canvas.addEventListener("click", () => {
    // scene.pick against the pickable meshes only (walls/labels are
    // isPickable=false); metadata carries the contract upward. The
    // picked point rides along for the surfaces a placement can land
    // on — the renderer computes WHERE, index.ts decides WHAT IT MEANS.
    const hit = scene.pick(scene.pointerX, scene.pointerY);
    const meta = hit?.pickedMesh?.metadata as FloorPick | undefined;
    if (
      meta === undefined ||
      (meta.kind !== "entity" &&
        meta.kind !== "zone" &&
        meta.kind !== "device" &&
        meta.kind !== "ground")
    ) {
      return;
    }
    const p = hit?.pickedPoint;
    onPick(
      p === null || p === undefined
        ? meta
        : { ...meta, point: { x: p.x, z: p.z } },
    );
  });

  // --- entity meshes -----------------------------------------------------------

  const entities = new Map<string, Mesh>();
  const entityMats = new Map<string, StandardMaterial>();

  function materialFor(kind: string): StandardMaterial {
    let mat = entityMats.get(kind);
    if (!mat) {
      const hex = layout.kindColors[kind] ?? "#c8c8c8";
      mat = new StandardMaterial(`entMat-${kind}`, scene);
      mat.diffuseColor = Color3.FromHexString(hex);
      mat.emissiveColor = Color3.FromHexString(hex).scale(0.22); // kind reads on the dark floor
      mat.specularColor = new Color3(0.1, 0.1, 0.1);
      entityMats.set(kind, mat);
    }
    return mat;
  }

  function syncEntities(sim: Sim): void {
    for (const view of entities.values()) view.dispose();
    entities.clear();
    for (const path of sim.paths.values()) {
      const mesh = CreateBox(
        `ent-${path.id}`,
        { width: ENT_SIZE, height: ENT_SIZE * 0.7, depth: ENT_SIZE },
        scene,
      );
      mesh.position.y = ENT_Y;
      mesh.material = materialFor(path.kind);
      mesh.setEnabled(false); // off-floor until its first stop
      mesh.metadata = { kind: "entity", id: path.id };
      entities.set(path.id, mesh);
    }
  }

  function renderPositions(sim: Sim, tMs: number): void {
    for (const [entityId, mesh] of entities) {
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
  }

  // --- device markers (O7) -----------------------------------------------------
  //
  // Placed devices as static markers on the plan: small flat tokens,
  // clearly not the moving entity boxes. The mailbox is the doc's home;
  // index.ts folds PlacedDevice[] down to {id, x, y} and hands it over —
  // the renderer keeps knowing no device domain. Markers are pick
  // targets: clicking one opens P10's read-out.

  const DEVICE_SIZE = 0.22;
  const DEVICE_Y = 0.075;
  const DEVICE_HEX = "#7fd6c2"; // sensor teal — reads on the dark floor, unlike the kind palette
  const deviceMeshes = new Map<string, Mesh>();
  let deviceMat: StandardMaterial | null = null;

  function syncDevices(devices: FloorDeviceMarker[]): void {
    for (const mesh of deviceMeshes.values()) mesh.dispose();
    deviceMeshes.clear();
    if (deviceMat === null) {
      deviceMat = new StandardMaterial("deviceMat", scene);
      deviceMat.diffuseColor = Color3.FromHexString(DEVICE_HEX);
      deviceMat.emissiveColor = Color3.FromHexString(DEVICE_HEX).scale(0.3);
      deviceMat.specularColor = Color3.Black();
    }
    for (const d of devices) {
      const mesh = CreateBox(
        `dev-${d.id}`,
        { width: DEVICE_SIZE, height: 0.07, depth: DEVICE_SIZE },
        scene,
      );
      mesh.position.set(d.x, DEVICE_Y, d.y); // plan (x, y) -> Babylon (x, z)
      mesh.material = deviceMat;
      mesh.metadata = { kind: "device", id: d.id };
      deviceMeshes.set(d.id, mesh);
    }
  }

  const frameCallbacks: (() => void)[] = [];
  engine.runRenderLoop(() => {
    for (const cb of frameCallbacks) cb();
    scene.render();
  });
  window.addEventListener("resize", () => engine.resize());

  // The stage can change size WITHOUT a window resize firing (panel growth,
  // font swap, sidebar toggle). A stale backing buffer gets stretched to fit
  // the CSS box by the browser, while scene.pick casts its ray from the CSS
  // pointer coords — the two drift apart and picks land off-target (big zone
  // pads absorb the error, small entity tokens don't). Keep the buffer glued
  // to the element's actual box.
  const sizeObserver = new ResizeObserver(() => engine.resize());
  sizeObserver.observe(canvas);

  return {
    engine,
    scene,
    renderer: {
      syncEntities,
      syncDevices,
      renderPositions,
      onFrame(cb) {
        frameCallbacks.push(cb);
      },
      resize() {
        engine.resize();
      },
      dispose() {
        frameCallbacks.length = 0;
        entities.clear();
        entityMats.clear();
        for (const mesh of deviceMeshes.values()) mesh.dispose();
        deviceMeshes.clear();
        deviceMat?.dispose();
        sizeObserver.disconnect();
        engine.stopRenderLoop();
        engine.dispose();
        canvas.remove();
      },
    },
  };
}
