# Digital Twin Experiments — Food Factory Floor

> 🏭 The goal: **a digital twin of a factory floor, connected to live or
> simulated data, that discovers potential issues in the entire flow** —
> bottlenecks, stalling WIP, temperature excursions, orders about to slip.
> Each folder is a self-contained [`uv`](https://docs.astral.sh/uv/) package,
> building **one idea at a time** on top of the last: from a bare Rerun
> timeline, through a Blender→Rerun mesh bridge, to an ERP-driven replay
> where totes actually move across the floor. Every stage shares the same
> zone layout (receiving, cold_store, process, pack, ship — meters, Z-up),
> so recordings compare directly.

* [Rerun docs](https://rerun.io/docs)
* [Blender `bpy` API](https://docs.blender.org/api/current/)

---

# Just Imagine

> It's 09:00 and the ERP says everything is on plan: **SO-88123** (Acme
> Foods, 2 totes, due Dec 25) and **SO-88124** (Baltic Market, 1 tote, due
> Dec 26) are both received. The twin shows the flow as it really is.
> Scrub to **09:12** and all three totes are strung along the
> receiving→cold_store seam — the cold store's intake is the slowest thing
> on the floor. At **09:50** a cold_store temperature alarm fires: 6.2 °C
> against a 4.0 limit. By **10:35** SO-88123 is packed and gone. At shift
> end, SO-88124's tote — TOTE-00419 — is still parked at process, and two
> garbage lines in the ERP export were flagged instead of silently dropped.
> The twin never wrote a single line back to the ERP. It's a **read-only
> projection** that shows you *where* the flow struggles, so you can ask
> *why* before a due date slips.

![Three totes mid-seam at 09:12:15 — receiving→cold_store](erp-hello-world/assets/erp-hello-world_03.jpg)

---

## 🛠️ What are these technologies used for?

**The twin is a read-only projection of the factory's data onto one
timeline.** The ERP stays the system of record; the twin watches. Three
technologies do the work:

| Building block | What it is |
| :-- | :-- |
| **Rerun SDK** 📡 | Timeline-native logger + viewer: log any entity (3D points, meshes, images, scalars, tables) with timestamps, and one `shift` timeline scrubs 3D, plots and tables in sync. Recorded `.rrd` files are self-contained — any shift can be replayed later, no server needed. |
| **Blender (`bpy`)** 🧊 | Scene authoring in meters, Z-up: build the factory headless and export `mesh.npz` (float32 triangle soup + uint8 sRGB vertex colors, Lambertian shade baked in) — the bridge contract the full twin reuses. |
| **ERP export + adapter** 🔌 | The system-of-record seam: connectors (file drop today, SQLite stand-in; a real DB/API poller plugs into the same seam) normalize into a canonical event log — `order.received`, `material.intake`, `unit.stage.enter/exit`, `order.packed`, `order.shipped`, `alert.raised`. Kind-aware idempotent cursor (byte offset or rowid; a mismatch refuses); unknown or malformed lines become `alert.raised` — never dropped silently, never crash the adapter. |
| **Motion model** 🚚 | `position(t)` derived from events only: dwell at a zone anchor between arrivals, straight-line seams between anchors in transit. No fabricated paths — the twin doesn't make up data. |

---

## 📚 Research — a tour of the folders

**The learning ladder (in order):**

```
📡 rerun-hello-world      H0–H3: log → view → record → replay; one timeline moves 3D + feed + plots + tables    (hello timeline)
🧊 blender-hello-world    P0:   headless bpy scene → mesh.npz → Rerun Mesh3D bridge                             (hello geometry)
🏭 erp-hello-world        P1–P2.5: ERP export → canonical events → totes moving over the real Blender floor; snapshot fast start   (hello twin)
```

### 📁 [rerun-hello-world](rerun-hello-world/)

Prove the Rerun loop — **log → view → record → replay** — before any Blender
scene, detection or ERP exists. One simulated shift: three totes walk the
factory flow while a generated camera feed with a detection overlay,
throughput scalars and an orders table all update on the **same timeline**.
That synchronization is the pattern the twin uses for real cameras + ERP
events.

| Step | What's inside | 🎯 Takeaway |
| :-- | :-- | :-- |
| **H0 — Env** | `uv` + `rerun-sdk==0.47.*` + numpy 2.5.5 on Python 3.14; import smoke test | The whole project stack stays on 3.14 — nothing else installed until a step needs it |
| **H1 — First log** | Z-up view coordinates, `Points3D` + `Boxes3D`, a generated `Image` on a `frame` timeline | Entities log and render from the very first script |
| **H2 — Record & replay** | `--save run/hello.rrd`, reopen with the `rerun` CLI | `.rrd` files are self-contained — review a shift later with no server; a running viewer *relays* files instead of opening a second window |
| **H3 — Twin pattern preview** | Blueprint: `Spatial3DView` + `TextDocumentView` + `TimeSeriesView` sharing one timeline | The skeleton the full twin grows into; entity-path conventions (`world/` static, `erp/` operational) get set here |

![Rerun Hello World](rerun-hello-world/assets/rerun-hellow-world_01.jpg)

→ [README](rerun-hello-world/README.md) · [MISSION](rerun-hello-world/MISSION.md)

### 📁 [blender-hello-world](blender-hello-world/)

The Blender → Rerun bridge, proven at hello-world scale. Blender builds a
small factory scene (same zone layout as `rerun-hello-world`, meters, Z-up)
headless and exports `run/mesh.npz` — the same bridge contract the warehouse
digital twin uses. A tiny Rerun viewer loads it as a single `rr.Mesh3D`:
**16 objects, 816 verts, 272 tris**, bounds x [−10.5, 10.0] / y [−8.5, 8.0] /
z [−0.1, 1.9].

| What's inside | 🎯 Takeaway |
| :-- | :-- |
| `bpy` scene construction, headless (`--background --python`), saves `twin.blend` | The floor is authored once, exported as data |
| `mesh.npz` contract: float32 xyz triangle soup + uint8 sRGB colors, Lambertian shade baked in | One file is the whole bridge — geometry in, geometry out, no viewer coupling |
| Renders as `Mesh3D` in `Spatial3DView` (Z-up, meters) | The same mesh `erp-hello-world` renders units over |
| Two gotchas recorded: Z-up fix, and Blender's embedded Python must run in a clean env (`env -i HOME=… PATH=… blender …`) under agent terminals | The pitfalls are documented so later phases don't re-derive them |

![Blender Hello World](blender-hello-world/assets/blender-hello-world.jpg)

→ [README](blender-hello-world/README.md) · [MISSION](blender-hello-world/MISSION.md)

### 📁 [erp-hello-world](erp-hello-world/)

The ERP → Rerun leg: a simulated ERP export drop normalizes into the
canonical event log, and a Rerun viewer replays it as orders, moving totes
and throughput — over the real Blender floor when `blender-hello-world`'s
`run/mesh.npz` exists. **ERP stays the system of record; the twin is a
read-only projection.**

```
ERP file drop ──► adapter ──► events.jsonl ──► viewer ──► Rerun
 (pipe-delimited)  normalize    canonical       replay     orders table
                   + cursor     JSONL log       on         unit markers
                   + alerts                     "shift"    throughput / WIP
```

| Phase | What's inside | 🎯 Takeaway |
| :-- | :-- | :-- |
| **P1 — the loop** | `erp-fake` writes a realistic export (2 orders, 3 totes, a cold_store temperature alarm, 2 bad lines — 22 raw rows → 22 canonical events); `erp-adapter` normalizes with an idempotent cursor; the viewer replays orders, totes, throughput, WIP and alerts on the shared `shift` timeline | A realistic shift survives normalization; malformed lines become `alert.raised`, never dropped silently |
| **P2 — motion** | `motion.py`: `position(t)` from events only — dwell at zone anchors, straight-line seams in transit, shipped units leave the floor, parked units stay. Conveyor centerlines (`world/conveyors/<conv_id>`) join the anchors; units are sampled every 60 s between events. 26 tests | Totes visibly ride the seams mid-path (screenshot gate, crop-verified against the data dump) — and no motion is fabricated |
| **P2.5 — source seam + fast start** | `connectors.py`: file-drop + SQLite stand-in behind one seam — a real DB/API poller plugs in the same way; kind-aware cursor with replacement guards; alert-fallback ts fix; `erp-snapshot` + `--from-snapshot` restore state and replay only the tail. 36 tests | Swapping the ERP source never touches normalization; the viewer opens at current state instead of replaying the whole shift |

![ERP Hello World — floor](erp-hello-world/assets/erp-hello-world_01.jpg)

![ERP Hello World — ERP tab](erp-hello-world/assets/erp-hello-world_02.jpg)

![P2 gate — three totes on the receiving→cold_store seam at 09:12:15](erp-hello-world/assets/erp-hello-world_03.jpg)

![P2 gate — ERP panels still populated after the motion change](erp-hello-world/assets/erp-hello-world_04.jpg)

![P2.5 gate — snapshot-started viewer at 11:20: orders, alerts (ts fix visible), TOTE-00419 at process](erp-hello-world/assets/erp-hello-world_05.jpg)

→ [README](erp-hello-world/README.md) · [MISSION](erp-hello-world/MISSION.md)

---

## 🗺️ Roadmap to the milestone

| Phase | What it adds | Status |
| :-- | :-- | :-- |
| H0–H3 | Rerun loop + twin pattern (one timeline, everything in sync) | ✅ done |
| P0 | Blender scene → `mesh.npz` → `Mesh3D` bridge | ✅ done |
| P1 | ERP export → canonical events → replay | ✅ done |
| P2 | Motion interpolation + conveyor seams | ✅ done |
| **P2.5** | Connector seam (file-drop + SQLite stand-in), ts monotonicity fix, fast-start snapshots | ✅ done |
| P1′ | Vision-derived unit ids + detection overlays on camera feeds | planned |
| P3 | BarChart WIP views + flow graph | ✅ done (pending Mike's shot) |

The milestone: the twin running against **live or simulated data**,
continuously surfacing flow issues — the read-only projection becomes the
thing operators actually watch.

---

## 🧰 Run it

All folders: Python 3.14, own `uv.lock`, deps pinned. **Build order
matters:** `blender-hello-world` first — its `run/mesh.npz` is the floor
`erp-hello-world` renders units over (without it, the viewer falls back to
zone pads only).

### rerun-hello-world

```sh
cd rerun-hello-world && uv sync

uv run rerun-hello-world                        # spawns the viewer, ~5 s shift animation
uv run rerun-hello-world --save run/hello.rrd   # record without a window
uv run rerun run/hello.rrd                      # replay (streams into an open viewer)
```

### blender-hello-world

```sh
cd blender-hello-world

# headless scene build + mesh.npz export (clean env — Blender's embedded
# Python otherwise picks up the agent venv and fails)
env -i HOME="$HOME" PATH=/usr/bin:/bin blender --background --python blender/build_scene.py

uv run blender-hello-world                      # render mesh.npz in Rerun
```

### erp-hello-world

```sh
cd erp-hello-world && uv sync

uv run erp-fake         # 1. write the simulated ERP export (run/erp-export.txt)
uv run erp-adapter      # 2. normalize → run/events.jsonl (idempotent; --fresh to reset)
uv run erp-hello-world  # 3. replay into the Rerun viewer on :9876 (blocks — run in background)

uv run erp-hello-world --save run/erp.rrd       # …or record headless
uv run rerun rrd verify run/erp.rrd             # integrity check
uv run pytest                                   # 36 tests

# P2.5 — alternate source + fast start
uv run erp-fake --target sqlite                 # populate run/erp.db (SQLite stand-in)
uv run erp-adapter --source sqlite --cursor run/cursor-sqlite.json   # canonical log from the DB
uv run erp-snapshot                             # run/snapshot.json (state + last ts)
uv run erp-hello-world --from-snapshot          # viewer starts at current state, replays only the tail
```