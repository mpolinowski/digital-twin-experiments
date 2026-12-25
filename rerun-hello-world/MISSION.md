# MISSION — rerun-hello-world

**Mission:** Prove the Rerun loop — log → view → record → replay — on this machine, using the exact patterns the food-factory digital twin will build on. Smallest possible project that de-risks the viewer before any Blender scene, detection or ERP work exists.

**Parent project:** `creating-a-digital-twin` (Hermes skill). This repo is the Rerun sandbox; the twin itself lives elsewhere later. Phases after this: P0 Blender scene → `mesh.npz`, P1 vision pipeline, P2 ERP bridge, P3 integrated view (see skill).

**Twin vocabulary:** the H steps de-risk the **data pipeline** (DTS slot 4) and the **visualization interfaces for non-experts** (DTS slot 6 [24]); the entity-path conventions below are the project's first **data contract**. The full twin is a **process twin** / Kritzinger **digital shadow** (root README, "Twin identity & source grounding").

## Ground-truth facts (verified 2026-12-24)

1. Python **3.14.9** pinned (`.python-version`). `rerun-sdk==0.47.0` resolves (pulls `pyarrow==27.0.0`). `torch==2.16.0` and `ultralytics==8.4.254` also resolve on cp314 → **whole project stack stays on 3.14**; no fallback to 3.12 needed.
2. rerun-sdk **not yet installed** in this project's venv (H0 does it).
3. Viewer: `rr.init(..., spawn=True)` opens the desktop viewer; saved `.rrd` files are self-contained, replayable with `rerun <file>.rrd` — no server needed to review a shift later.
4. API era is rerun-sdk 0.4x. Patterns/pitfalls: skill `creating-a-digital-twin`, `references/rerun-viewer.md`. API ground truth: `~/Downloads/Rerun_Skills/rerun-source-code`.
5. OpenCV frames are BGR → `rr.Image(bgr, color_model="BGR")` (matters from H1's image step on).
6. Machine: RTX 5090 Laptop 24 GB (future detection), Blender 5.3.0 headless (future P0). Neither is needed here.
7. Entry point: `pyproject.toml` declares `rerun-hello-world = "rerun_hello_world:main"` → `main()` must exist in `src/rerun_hello_world/__init__.py` (uv_build + src layout).

## Hello-world plan

| Step | What | Verify by | Status |
|---|---|---|---|
| **H0 — Env** | `uv add rerun-sdk==0.47.*`; `uv sync`; import smoke test. Nothing else gets installed until a step needs it. | `uv run python -c "import rerun; print(rerun.__version__)"` → 0.47.x | ✅ done 2026-12-24 (0.47.0 + numpy 2.5.5) |
| **H1 — First log** | Script logs: `ViewCoordinates.RIGHT_HAND_Z_UP` (static), one `Points3D` + one `Boxes3D`, one generated `Image` on a `frame` timeline. `spawn=True`. | Viewer opens; all four entities visible; 3D + image panes both populated | ✅ done — exit 0, viewer spawned; visual confirm: Mike's eyes |
| **H2 — Record & replay** | Run with `--save run/hello.rrd` (via `rr.script_add_args`/`script_setup` so `--save`/`--view` work); reopen the file. | `rerun run/hello.rrd` replays; timeline scrubs; entities reappear | ✅ done — 640 KB `RRF2` file; replay CLI loaded it and streamed into the live viewer (relay model) |
| **H3 — Twin pattern preview** | Minimal blueprint: `Spatial3DView(world)` + `TextDocumentView` + `TimeSeriesView`, side by side; two entities sharing one `shift` timeline so they scrub together. | Layout resembles the P3 skeleton in the skill; scrubbing moves 3D + plot + text in sync | ✅ done — blueprint applied without error; layout/scrub confirm: Mike's eyes |

H1–H3 are one small script each (or one script with flags) — keep them throwaway-simple. The point is confidence in the loop and the conventions, not features.

## Success criteria

- [x] `uv run rerun-hello-world` opens the viewer with every logged entity visible (H1) — exit 0 + viewer spawned; visual pass = Mike
- [x] `uv run rerun run/hello.rrd` replays the recording with timeline intact (H2) — CLI loaded the `RRF2` file and streamed it into the live viewer (relay model)
- [x] H3 blueprint uses the skill's entity-path conventions (`world/` static + temporal split; timeline named `frame` here — the twin will use `shift`/timestamps) — the skeleton P3 will grow
- [x] README.md filled in: what this repo proves, how to run H0–H3, verified API facts

## Out of scope

Blender scene, camera feeds, detection, tracking, ERP events, calibration. Those are P0+ in the parent project. If a hello-world step starts needing them, it has grown past its mission — stop and re-scope.

## Conventions (carry into later phases)

- Entity paths follow the skill's map: `world/` static scene, `cam/` feeds, `erp/` business data. No improvised paths.
- `static=True` for geometry that never changes; everything operational is temporal on the `shift` timeline.
- Dependencies added only when a step needs them, pinned with `uv add` (lockfile committed).
- `run/` is gitignored (recordings are artifacts, not source).