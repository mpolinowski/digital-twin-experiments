# Blender Hello World (P0)

The Blender → Rerun bridge, proven at hello-world scale.

Blender builds a small factory scene (same zone layout as
`../rerun-hello-world`, meters, Z-up) and exports it as `run/mesh.npz` —
the same bridge contract the warehouse digital twin uses. A tiny Rerun
viewer loads that file and renders it as a single `rr.Mesh3D`.

In twin vocabulary: the scene is the **virtual model** — the
**as-designed / as-made** geometry layer [20]. A 3D model is a
foundational *component* of a twin, not a twin [23]; twin-ness arrives
when live ERP/vision data flows over it (P1+). The `mesh.npz` contract
is the scene↔twin **data contract**.

## Quick start

```bash
# build the scene + export the bridge (Blender 5.3, headless)
blender --background --python blender/build_scene.py

# render it
uv run blender-hello-world
```

Under a Hermes agent terminal, run Blender with a clean environment
(its embedded Python otherwise picks up the agent venv and fails):

```bash
env -i HOME="$HOME" PATH=/usr/bin:/bin \
  blender --background --python blender/build_scene.py
```

![Blender Hello World](./assets/blender-hello-world.jpg)

## What this proves

- `bpy` scene construction runs headless and saves `twin.blend`
- the `mesh.npz` contract: float32 triangle-soup positions + uint8 sRGB
  vertex colors with a Lambertian shade baked in
- Rerun renders the exported mesh (`Spatial3DView`, Z-up, meters)

See `MISSION.md` for the full plan, verified numbers, and the
clean-environment gotcha.
