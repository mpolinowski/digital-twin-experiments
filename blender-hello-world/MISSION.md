# MISSION — blender-hello-world (P0)

**Goal:** prove the Blender → `mesh.npz` → Rerun bridge in isolation, at
hello-world scale, using the same zone layout as `../rerun-hello-world`
so the two recordings can be compared directly.

Twin framing: the scene is the **virtual model** (as-designed/as-made
geometry [20]); `mesh.npz` is the scene↔twin **data contract**. Later
steps layer **as-used** data (ERP events, vision) on top — a 3D model
alone is a component of a twin, not a twin [23].

## Bridge contract (`run/mesh.npz`)

| key      | dtype   | shape  | meaning                                             |
|----------|---------|--------|-----------------------------------------------------|
| `xyz`    | float32 | (N, 3) | meters, Z-up, *triangle soup* (N/3 triangles)       |
| `colors` | uint8   | (N, 3) | sRGB per vertex, Lambertian shade baked in          |

Plus `run/twin.blend` — the scene itself, for Blender-side inspection.
This is the same contract the warehouse digital twin uses
(`s10_build.py` → `viewer.py`), so P1–P3 can reuse both halves unchanged.

## Layout

Same ZONES as rerun-hello-world (receiving, cold_store, process, pack,
ship), 20 × 16 m floor, 5 m zone pads, station platforms in the far
corner, one simple machine per zone (cylinder tank in cold_store).
Colors are stored as sRGB in materials and round-trip through the
exporter's linear→sRGB conversion, so the two hello-worlds match.

## Commands

```bash
# 1. Build the scene + export the bridge (runs INSIDE Blender)
blender --background --python blender/build_scene.py

# 2. Render it in Rerun
uv run blender-hello-world                        # spawns the viewer
uv run blender-hello-world --save run/twin.rrd    # record only
```

### Gotcha: clean environment for Blender (Hermes terminals)

Under the Hermes agent terminal, Blender's embedded Python picks up the
agent's venv through the environment and dies with
`ModuleNotFoundError: No module named 'math'` (Blender 5.3 links the
system `libpython3.14`; a normal user terminal is unaffected). Run
Blender with a minimal environment:

```bash
env -i HOME="$HOME" PATH=/usr/bin:/bin \
  blender --background --python blender/build_scene.py
```

## Verified 2026-12-24

- Build: 16 objects, 816 verts, 272 tris; bounds x[−10.5, 10.0]
  y[−8.5, 8.0] z[−0.1, 1.9] (meters; plan on XY, height on Z — the
  scene is genuinely Z-up).
- `mesh.npz`: xyz (816, 3) float32 + colors (816, 3) uint8; color range
  41–241 (the shade bake works — colors are not flat 255).
- `twin.rrd`: `rerun rrd verify` → *1 file verified without error.*

## Success criteria

- [x] `build_scene.py` runs headless, saves `twin.blend` + `mesh.npz`
- [x] `mesh.npz` matches the bridge contract
- [x] viewer logs `world/mesh` and the recording verifies
- [x] Mike's screenshot: mesh renders in the viewer (colored, shaded) — `assets/blender-hello-world.jpg`

## Out of scope (later steps)

- Animation / moving totes (rerun-hello-world already proved timelines)
- Cameras, detection overlays, ERP data (P1/P2 hello-worlds)
- Real factory geometry (P3: the warehouse `s10_build.py` pattern scales
  this exact exporter up)