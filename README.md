# Digital Twin Experiments — Food Factory Floor

> 🏭 The goal: **a digital twin of a factory floor, connected to live or
> simulated data, that discovers potential issues in the entire flow** —
> bottlenecks, stalling WIP, temperature excursions, orders about to slip.
> Each folder is a self-contained [`uv`](https://docs.astral.sh/uv/) package,
> building **one idea at a time** on top of the last: from a bare Rerun
> timeline, through a Blender→Rerun mesh bridge, to an ERP-driven replay
> where totes actually move across the floor — then all the way to the full
> pineapple factory: an event-sourced digital twin with watchdog and MCP
> agent loop ([milestone-1-app](milestone-1-app/)), and its Babylon.js
> digital-shadow web app over the same canonical log
> ([milestone-2-app](milestone-2-app/)). The hello-world stages share one
> zone layout (receiving, cold_store, process, pack, ship — meters, Z-up)
> so recordings compare directly; the milestone apps share the **canonical
> event log + data contract** instead.
>
> **Twin identity (source-grounded):** a **process twin** of the floor —
> deliberately a **digital shadow** on Kritzinger's ladder (automated
> physical-to-virtual, no virtual-to-physical actuation). Read-only is a
> design stance, not a limitation: *the twin is a projection, not a control
> plane*. Terminology and goals below are anchored to the DigiTwin source
> corpus (see "Twin identity & source grounding").

* [Rerun docs](https://rerun.io/docs)
* [Blender `bpy` API](https://docs.blender.org/api/current/)

---

## Architecture

How it fits together: a fake ERP feeds a source-agnostic adapter that normalizes raw lines into the **canonical event log** — the single source of truth the twin never mutates. Replay projects that log into state + event-derived motion, and the Rerun viewer renders the Floor (spatial 3D) and ERP (charts, orders, alerts) tabs on one shift timeline. The AI layer sits beside the log, **derived and read-only**: hybrid anomaly detectors, grounded ask, and ADVISORY recommendations — a human approves, nothing executes. The data factory (seeded scenarios + the Blender scene) pushes known-bad data through the same pipeline to prove the detectors catch it. The architecture chart lives in the [erp-hello-world README](erp-hello-world/README.md) — every chip in it is a real file or CLI in this repo. The milestone graph, now that the last stage closed:

| Stage | Folders | What it proves |
| :-- | :-- | :-- |
| Hello timeline → hello twin | `rerun-hello-world`, `blender-hello-world`, `erp-hello-world` | One timeline, one mesh bridge, one canonical log — the twin pattern at hello-world scale |
| **The twin** | `milestone-1-app` (M1–M4) | The full 12-step order-to-cash cycle, event-sourced: lineage, count reconciliation, quality gates, a read-only watchdog that catches cross-step failures, an MCP tool surface an agent investigates through — Rerun replays the whole shift |
| **The digital shadow** | `milestone-2-app` (N1–N4) | The same backend ported unchanged, behind a Babylon.js 2D web app: floor plan derived from layout data, entity motion mirrored from the log, DOM panels that are pure functions of (events, t) |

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
timeline.** The ERP stays the system of record; the twin watches. In
twin vocabulary: the adapter + motion model are the **P2V
(physical-to-virtual) pipeline**, the canonical JSONL + entity map is
the project's **data contract**, and the viewer is the **visualization
interface** that keeps the twin readable by non-experts (DTS slot 6).
Three technologies do the work:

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
🏭 erp-hello-world        P1–P4: ERP export → canonical events → totes moving over the real Blender floor; snapshot fast start; AI layer (anomaly scan, grounded ask, advisory recs)   (hello twin)
🍍 milestone-1-app        M1–M4: 12-step order-to-cash, event-sourced — lineage, count reconciliation, quality gates; watchdog + MCP agent loop; Rerun Floor/ERP replay   (the twin)
🌐 milestone-2-app        N1–N4: backend ported unchanged; Babylon.js 2D web viewer — layout-as-data floor plan, scrub replay, DOM panels; A-vs-B snapshot verdict   (the digital shadow)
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
| **P3 — integrated view** | ERP tab 2×2: throughput + WIP series on top, current-state WIP bars + static flow graph below (5 zone nodes at floor-plan positions, 4 directed seams); bar values only from `state.wip()`. 42 tests | Motion honesty extends to every visual — values come only from state; topology is structure, not data (`static=True`) |
| **P4 — AI layer** | anomaly scan (hybrid detectors: process-knowledge topology + dwell-cohort statistics + ts ordering) → sidecar + static viewer docs; seeded data factory with four injectable anomalies (closed loop: clean → 0 findings, each injection caught); grounded ask (every citation resolves to a log event); ADVISORY recommendations — human approves, nothing executed. 85 tests | Motion honesty extends to the AI layer: every finding, answer and recommendation cites the events it derives from — derived, never authoritative |

![ERP Hello World — floor](erp-hello-world/assets/erp-hello-world_01.jpg)

![ERP Hello World — ERP tab](erp-hello-world/assets/erp-hello-world_02.jpg)

![P2 gate — three totes on the receiving→cold_store seam at 09:12:15](erp-hello-world/assets/erp-hello-world_03.jpg)

![P2 gate — ERP panels still populated after the motion change](erp-hello-world/assets/erp-hello-world_04.jpg)

![P2.5 gate — snapshot-started viewer at 11:20: orders, alerts (ts fix visible), TOTE-00419 at process](erp-hello-world/assets/erp-hello-world_05.jpg)

![P3 evidence — Floor tab mid-shift: 2×2 blueprint tree and flow/WIP streams arrived](erp-hello-world/assets/erp-hello-world_06.jpg)

![P3 gate — ERP tab at 11:20: WIP bars (process=1) and the Flow topology in 3D](erp-hello-world/assets/erp-hello-world_07.jpg)

![P4 gate — Floor tab at 11:20: Findings and Advice panels from the AI layer](erp-hello-world/assets/erp-hello-world_08.jpg)

→ [README](erp-hello-world/README.md) · [MISSION](erp-hello-world/MISSION.md)

### 📁 [milestone-1-app](milestone-1-app/)

The full pineapple factory, event-sourced. One customer order (24 cans =
4 boxes) flows through 12 steps — order, billing, purchasing, farm bill,
arrival, receiving, quality, cut, canning, packing, loading, ship — with
every fact appended to `events.jsonl` and projected into SQLite by a single
write path. Per-step quality gates catch single-entity failures; the
**watchdog** runs four read-only cross-step checks (count reconciliation,
lineage, timing plausibility, telemetry correlation) that per-step gates
structurally cannot, pages a human, and hands the case to an agent over a
hand-rolled 10-tool MCP surface. Every resolution is human-approved and
recorded. Rerun replays the whole shift — Floor + ERP tabs — from the same
canonical log. Stdlib-only core; no mocks anywhere.

| Step | What's inside | 🎯 Takeaway |
| :-- | :-- | :-- |
| **M1** | process core + SQL store | The event log is canonical, SQL is a projection — replaying the log reproduces the store of record row-for-row, proven by test |
| **M2** | quality gates + exceptions | Deduction → score → band (pass ≥ 7.0); rejected units leave the flow, pool reorders are human-adjudicated |
| **M3** | watchdog + MCP + agent loop | Cross-step failures pass every per-step gate — only the watchdog sees them; 8 read + 2 write tools, result-capped; the agent investigates against a real stdio server |
| **M4** | Rerun live view | Floor + ERP tabs on one shift timeline; entity motion derived from events only — dwell + straight-line, nothing fabricated |

![M4 gate — Floor tab at shift end](milestone-1-app/assets/digital-twin-milestone1_01.jpg)

M4 gate — Floor tab at shift end: entity dots appear only in the zones holding inventory (the `[2, 24, 0, 24, 0, 4]` WIP bars on the ERP tab are the evidence), ORD-2026-0001 closed, FND-W-001 RESOLVED — the log-beats-sidecar merge on screen.

![M4 gate — ERP tab: WIP bars, gates, telemetry, throughput](milestone-1-app/assets/digital-twin-milestone1_02.jpg)

M4 gate — ERP tab: end-state WIP bars, quality gates "pass 80 · conditional 0 · fail 0", cold-store °C against the 2–6 gate window, cumulative throughput per step — all on the same timeline.

→ [README](milestone-1-app/README.md) · [MISSION](milestone-1-app/MISSION.md)

### 📁 [milestone-2-app](milestone-2-app/)

The production lift: the milestone-1 backend ported **unchanged** (same
behavior, same tests, same data contract), with the Rerun projection replaced
by a **Babylon.js 2D web app**. Three decisions keep it honest: **layout is
data** — Python emits rooms and doors only, walls are derived in TypeScript,
so the floor plan cannot drift from the contract; **jitter is contract data**
— co-located entities separate under a deterministic ±0.3 m offset computed
identically (SHA-256, byte-for-byte) in Python and TS; **panels are pure
functions of (events, t)** — scrub-safe by construction, with DOM rebuilds
throttled and signature-gated. One clock drives scene, panels and charts;
LIVE mode polls the log tail every 2 s. The Option-B snapshot spike got a
written verdict: replay wins — same staleness, no second implementation to
drift, scrub timeline kept.

| Step | What's inside | 🎯 Takeaway |
| :-- | :-- | :-- |
| **N1** | backend port | 4 CLI entries, ported suite green at every phase — the engine never imports the viewer stack |
| **N2** | 2D floor plan | Rooms + doors from `layout.json`, walls derived in pure TS — the plan *is* the contract; 12 steps legible on the architecture |
| **N3** | data-driven replay | `motion.py` semantics mirrored in TS with byte-identical jitter; scrub bar (0.5-min steps) + LIVE tail; WIP counters from the same fold |
| **N4** | panels + spike | Orders, WIP, throughput, quality-gate chips, cold-store °C sparkline, findings/escalations — all scrub-safe; Option-B spike → A verdict with measurements |

![08:15 — mid-flow: cut in progress, first can, cold store in band](milestone-2-app/assets/Digital_Shadow_Industrial_AI_03.png)

08:15 — mid-flow: 24 pineapples at the cut anchor (the overlapping blob is the jitter contract working — the numbers are the evidence), first can through the line, gates 49, cold store 3.9 °C inside the 2.0–6.0 band.

![14:14 — log tail: order closed, end-state WIP](milestone-2-app/assets/Digital_Shadow_Industrial_AI_06.png)

14:14 — the log tail: ORD-2026-0001 CLOSED (shipped 09:50, cycle closed 10:06), end-state WIP {dock 2, cut 24, pack 24, ship 4} — the same bars as milestone-1's M4 gate, derived from the canonical log in Mike's browser. All six screenshots with per-shot descriptions live in the app README.

→ [README](milestone-2-app/README.md) · [MISSION](milestone-2-app/MISSION.md)

---

## 🧬 Twin identity & source grounding

Terminology and goals are anchored to the DigiTwin source corpus — 26
papers in `~/Downloads/DigiTwin/`, digested into
`~/Downloads/DigiTwin/digests/` and mirrored in the
`creating-a-digital-twin` skill's `references/`. Citation `[NN]` =
source number, shared across digests. Reliability legend used there:
🟢 established · 🟡 second-hand stats (verify before quoting) · 🔴
vendor marketing.

| What we are | The term | Source |
| :-- | :-- | :-- |
| A **process twin** of a food-factory floor (IBM taxonomy: component / asset / system / **process**) | process twin, approaching system-twin scope | [23] |
| Position on the automation ladder: automated physical-to-virtual, **no virtual-to-physical** | **digital shadow** (Kritzinger: digital model → digital shadow → digital twin) | [23], [16] |
| The data half of the value equation | **data + models = value**; start small, prove value, scale big | [06] Willcox |
| Geometry half: as-designed (Blender plan) / as-made (built station); as-used (ERP + vision) arrives later — and the *divergence* between them is the cheap insight | as-designed / as-made / as-used | [20] |
| Why no actuation: *the twin is a projection, not a control plane* — read-only removes the manipulated-twin→physical-harm class; residual risk is event-stream integrity (signed/auditable events) | read-only projection = security feature | [25], [12] |
| Lifecycle position: **modeling → mirroring → intervening → autonomous management**; we are at *mirroring* (live data, synced view), advisory-only toward *intervening* | 4-stage twin lifecycle | [09] survey §1–6 |
| Horizon: the twin as the factory's **intelligence layer** — passive → intelligent → **agentic AI twins** (explain what happened, simulate what could, recommend what to do) | AI-native factory | [17] (vendor-sponsored — directional) |
| Architecture it slots into: twin + physical-entity interface + external-data interface, six AI slots (perception → … → operator support) | Digital Twin System (DTS) | [24] |
| Interop stance: **no universal DT standard exists** ([02][05][07][15][16]) and no standard DT data model either — our canonical JSONL + entity map *is* the de facto **data contract**; OPC UA / MQTT at instrumentation, OpenUSD for scene interchange, JSON-LD/OWL the semantic direction | standards before bespoke | [02], [17], [09] §8.5 |
| Integration dimensions covered at PoC level: **operator / product / process** (people, materials, equipment); missing by design: product feedback, operator support, process actuation | 3-dimension integration | [02] Alfaro-Viquez et al. |
| LLM-layer honesty: the survey's limit language is **physical fidelity, closed-loop stability, trustworthiness** — no production LLM-controlled twins exist; build **retrieval-grounded, citation-producing** features, and our own eval (no DT+LLM benchmarks exist) | trustworthiness by grounding | [09] §6, §8.3 |
| Failure modes to watch: scene drift, schema drift, semantic gaps, alert fatigue, operator trust, edge–cloud gap | twin failure modes | [02]–[07] |

Measurable outcomes (directional 🟡 — second-hand Gartner/McKinsey
figures per the digests' ledger, not audited): downtime reduction,
planning-time reduction, early quality warning [13]. The energy-sector
review's transferable lesson: **hybrid** model-based + data-based
systems beat pure ML (98.3% fault detection) — the twin's ERP process
knowledge is what makes camera detections hybrid instead of a second
standalone detector [13].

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
| P3 | BarChart WIP views + flow graph | ✅ done |
| P4 | AI layer: anomaly detection, "ask the factory", synthetic scenarios, advisory recommendations (ladder items 1/2/3/6) | ✅ done |
| **M1–M4** | milestone-1-app: 12-step event-sourced cycle — lineage, count reconciliation, quality gates, watchdog, MCP agent loop, Rerun replay | ✅ done |
| **N1–N4** | milestone-2-app: backend port + Babylon.js 2D web viewer — layout-as-data floor plan, scrub replay, pure-function panels; A-vs-B verdict | ✅ done |

Phase numbers follow each repo's `MISSION.md` (build order), not the
generic P0–P4 list — when in doubt, the MISSION wins. Maturity rungs:
H0–H3 = viewer de-risk; P0 = static 3D model; P1–P2 = **digital shadow**
(P2V pipeline); P2.5–P3 = **live-data twin**; P1′ = perception (DTS
slot 1); P4 = **predictive twin**; M1–M4 = **full process twin**
(mirroring, watchdog + human-governed agent loop); N1–N4 =
**digital-shadow web surface** over the same twin (browser-native,
scrub timeline).

**P4 — the AI-native ladder** (ranked from the digests):

1. **Unsupervised anomaly detection** on the canonical event stream —
   no labeled failures needed; Tancredi 2022 food-plant precedent [04],
   the closest published analog to this stack.
2. **"Ask the factory"** — LLM/NL query layer over timeline + events,
   RAG-grounded with citations to the underlying events + timestamps
   (conversational accountability) — never free-form generation
   [09] §6.1.
3. **DT as data factory** — synthetic scenarios from the Blender scene
   to train/validate the analytics layer [02].
4. **Camera↔scene registration** (calibrated extrinsics + homography)
   overlaying detections on the 3D view [05].
5. **Model-update automation** — the cheapest path to twin-like
   self-maintenance without actuation risk (DTS slot 2) [24].
6. **Agentic recommendations, human-governed** — recommend first
   (MAPE-K perception/analysis/planning), bounded autonomy later
   [09] §6.2, [17], [24].

P4 shipped items 1, 2, 3, 6 (anomaly scan + grounded ask + data
factory + advisory recommendations — code commit c4aa35a). Item 4
folds into P1′ (perception); item 5 stays deferred. The grounding
rule extends motion honesty to the AI layer: every finding, answer
and recommendation cites the events it derives from — the twin never
states what the log does not support.

Anti-pattern named in [17]: **"accidental architecture"** — one-off
pilot builds that must be rebuilt per use case. Our repeatable template
(config → scene → connector → viewer) is the answer; every new use
case's data needs go into the schema *before* the first use case ships.

The milestone: the twin running against **live or simulated data**,
continuously surfacing flow issues — the read-only projection becomes the
thing operators actually watch. The two milestone apps close that loop
against the simulated engine: the m2 viewer's LIVE mode polls a running
log tail — the same loop, one adapter seam away from a real ERP.
Outcome framing (directional [13],
[17]): unplanned-downtime reduction, planning-time reduction, early
quality warning — the named high-value use cases (predictive
maintenance, quality inspection, line balancing, energy management).
Every gate is verified against explicit criteria; every visual is
motion-honest — values come only from state, nothing is fabricated.

---

## 🧰 Run it

All folders: Python 3.14, own `uv.lock`, deps pinned. **Build order
matters:** `blender-hello-world` first — its `run/mesh.npz` is the floor
`erp-hello-world` renders units over (without it, the viewer falls back to
zone pads only). The two milestone apps are standalone — no Blender
dependency, own logs, own stores.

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
uv run pytest                                   # 85 tests

# P2.5 — alternate source + fast start
uv run erp-fake --target sqlite                 # populate run/erp.db (SQLite stand-in)
uv run erp-adapter --source sqlite --cursor run/cursor-sqlite.json   # canonical log from the DB
uv run erp-snapshot                             # run/snapshot.json (state + last ts)
uv run erp-hello-world --from-snapshot          # viewer starts at current state, replays only the tail

# P4 — AI layer (read-only: derive, never write back)
uv run erp-anomaly-scan           # scan the canonical log -> run/anomalies.jsonl sidecar
uv run erp-scenario --seed 7 --inject dwell_jam --inject misroute   # synthetic known-bad stream
uv run erp-ask "where TOTE-00419" # grounded query — every claim cites events
uv run erp-recommend              # ADVISORY recommendations — human approves, nothing executes
```

### milestone-1-app

```sh
cd milestone-1-app && uv sync

.venv/bin/milestone-1-app --run-dir run                                # clean cycle
.venv/bin/milestone-1-app --inject ts_desync --run-dir run-m3 --scan   # watchdog catches what the gates can't
.venv/bin/python -m milestone_1_app.agent_demo --run-dir run-m3        # agent loop via the real MCP server
.venv/bin/mcp-server --run-dir run-m3                                  # standalone stdio MCP server
.venv/bin/m1-viewer --run-dir run-m3                                   # Rerun: Floor + ERP tabs
.venv/bin/python -m pytest tests/ -q                                   # 75 tests, no mocks
```

### milestone-2-app

```sh
cd milestone-2-app && uv sync

.venv/bin/milestone-2-app --inject ts_desync --seed 42 --run-dir run-findings --scan
.venv/bin/python -m milestone_2_app.agent_demo --run-dir run-findings  # human resolution via MCP

cd web && npm install && npm run build && cd ..     # viewer build, once (Vite + TS)
.venv/bin/m2-viewer --run-dir run-findings          # Babylon.js web app on :8000
.venv/bin/python -m pytest tests/ -q                # 76 tests, no mocks
cd web && npm test                                  # 43 headless TS tests (node --test)
```
