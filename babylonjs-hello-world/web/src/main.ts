// B0 — toolchain proof: a spinning box on a ground pad, deep-path imports
// (Babylon 9 canonical form — root imports pull the whole engine into the
// entry chunk). Replaced by the toy factory floor in B1.
import { Engine } from "@babylonjs/core/Engines/engine.js";
import { Scene } from "@babylonjs/core/scene.js";
import { ArcRotateCamera } from "@babylonjs/core/Cameras/arcRotateCamera.js";
import { HemisphericLight } from "@babylonjs/core/Lights/hemisphericLight.js";
import { Vector3 } from "@babylonjs/core/Maths/math.vector.js";
import { Color3, Color4 } from "@babylonjs/core/Maths/math.color.js";
import { StandardMaterial } from "@babylonjs/core/Materials/standardMaterial.js";
import { CreateBox } from "@babylonjs/core/Meshes/Builders/boxBuilder.js";
import { CreateGround } from "@babylonjs/core/Meshes/Builders/groundBuilder.js";

const canvas = document.getElementById("renderCanvas") as HTMLCanvasElement;
const engine = new Engine(canvas, true);
const scene = new Scene(engine);
scene.clearColor = new Color4(0.08, 0.09, 0.1, 1);

const camera = new ArcRotateCamera(
  "cam",
  -Math.PI / 2,
  Math.PI / 3,
  14,
  Vector3.Zero(),
  scene,
);
camera.attachControl(canvas, true);

const light = new HemisphericLight("light", new Vector3(0, 1, 0), scene);
light.intensity = 0.9;

const ground = CreateGround("ground", { width: 20, height: 20 }, scene);
const groundMat = new StandardMaterial("groundMat", scene);
groundMat.diffuseColor = new Color3(0.16, 0.18, 0.21);
ground.material = groundMat;

const box = CreateBox("box", { size: 2 }, scene);
box.position.y = 1.5;
const boxMat = new StandardMaterial("boxMat", scene);
boxMat.diffuseColor = new Color3(0.91, 0.64, 0.24);
box.material = boxMat;

scene.onBeforeRenderObservable.add(() => {
  box.rotation.y += engine.getDeltaTime() * 0.001;
});

engine.runRenderLoop(() => scene.render());
window.addEventListener("resize", () => engine.resize());