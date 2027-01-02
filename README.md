# Digital Twin Experiments — Food Factory Floor

> 🏭 The goal: **a digital twin of a factory floor, connected to live or
> simulated data, that discovers potential issues in the entire flow** —
> bottlenecks, stalling WIP, temperature excursions, orders about to slip.
> Each folder is a self-contained [`uv`](https://docs.astral.sh/uv/) package,
> building **one idea at a time** on top of the last: from a bare Rerun
> timeline, through a Blender→Rerun mesh bridge, to an ERP-driven replay
> where totes actually move across the floor — then all the way to the full
> pineapple factory: an event-sourced digital twin with watchdog and MCP
> agent loop ([milestone-1-app](milestone-1-app/)) and its Babylon.js
> digital-shadow web app over the same canonical log
> ([milestone-2-app](milestone-2-app/)) — on through the honest listener
> that makes the camera a sensor over MQTT
> ([milestone-3-app](milestone-3-app/)), the operational layer with
> hierarchy, KPIs and a policy-gated read-only API
> ([milestone-4-app](milestone-4-app/)), the what-if sim lane
> ([milestone-5-app](milestone-5-app/)), through the production-hardened
> stack that survives its own chaos drills
> ([milestone-6-app](milestone-6-app/)), to the operator surface that makes
> the twin the thing operators actually watch
> ([milestone-7-app](milestone-7-app/)), and on to production readiness
> ([milestone-8-app](milestone-8-app/)): the live store becomes SQLite,
> ingestion rides a real broker, and every decision lands against a
> username — and on to deployable ([milestone-9-app](milestone-9-app/)):
> the stack becomes one `docker compose` command over TimescaleDB, devices
> join by publishing, and the grounded ask rides behind a tool boundary,
> traced end to end. The hello-world stages share one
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
* [Babylon.js docs](https://doc.babylonjs.com/)
* [Eclipse Mosquitto docs](https://mosquitto.org/documentation/) — the MQTT broker
* [OpenTelemetry docs](https://opentelemetry.io/docs/)

---

## Architecture

How it fits together: a fake ERP feeds a source-agnostic adapter that normalizes raw lines into the **canonical event log** — the single source of truth the twin never mutates. Replay projects that log into state + event-derived motion, and the Rerun viewer renders the Floor (spatial 3D) and ERP (charts, orders, alerts) tabs on one shift timeline. The AI layer sits beside the log, **derived and read-only**: hybrid anomaly detectors, grounded ask, and ADVISORY recommendations — a human approves, nothing executes. The data factory (seeded scenarios + the Blender scene) pushes known-bad data through the same pipeline to prove the detectors catch it. The operator surface ([milestone-7-app](milestone-7-app/)) renders all of it over the same read-only `/v1/` stack — the gateway is the only authenticated edge, and the only writes are human-approved alarm acks/resolves in an audit sidecar. milestone-8-app takes the same stack out of PoC shape: the live store becomes SQLite (the canonical log stays sacred — a regenerable projection), the broker lane rides inside the gateway, and login replaces the role switcher — every decision lands against a username. The architecture chart lives in the [erp-hello-world README](erp-hello-world/README.md) — every chip in it is a real file or CLI in this repo. The milestone graph:

| Stage | Folders | What it proves |
| :-- | :-- | :-- |
| Hello timeline → hello browser | `rerun-hello-world`, `blender-hello-world`, `erp-hello-world`, `babylonjs-hello-world` | One timeline, one mesh bridge, one canonical log, one browser-render loop — the twin pattern at hello-world scale |
| **The twin** | `milestone-1-app` (M1–M4) | The full 12-step order-to-cash cycle, event-sourced: lineage, count reconciliation, quality gates, a read-only watchdog that catches cross-step failures, an MCP tool surface an agent investigates through — Rerun replays the whole shift |
| **The digital shadow** | `milestone-2-app` (N1–N4) | The same backend ported unchanged, behind a Babylon.js 2D web app: floor plan derived from layout data, entity motion mirrored from the log, DOM panels that are pure functions of (events, t) |
| **The honest listener** | `milestone-3-app` (L1–L5) | MQTT/Sparkplug ingestion + camera-as-sensor: fail-closed lifecycle, perception with provenance, retention — the perception-native digital shadow (ROADMAP Stage 2 + P1′) |
| **The operational layer** | `milestone-4-app` (C1–C5) | ISA-95 hierarchy, machine states, KPIs + alarms, a versioned read-only HTTP + MCP API with RBAC enforced at the edge, one-command container stack (ROADMAP Stage 3) |
| **The sim lane** | `milestone-5-app` (S1–S4) | What-if without contaminating what-did: discrete-event sim on a separate log, plan-vs-actual deviation, rules-first predictive — the physical log sha256-gated sacred (ROADMAP Stage 4) |
| **Boring & recoverable** | `milestone-6-app` (R1–R5) | Production hardening, earned: gateway auth, observability, chaos suite, recovery drills, schema versioning — where the build stops being a demo and starts being infrastructure (ROADMAP Stage 5) |
| **The operator surface** | `milestone-7-app` (O1–O7) | The twin becomes what operators watch: a role-scoped web surface over the same `/v1/` stack — alarms as the only writes (audit lane, canonical log sha256-identical), cited insights, named sim lanes, device onboarding by a human (P10–P13) |
| **Production readiness** | `milestone-8-app` (T1–T5) | The stack out of PoC shape: the live store becomes SQLite (the canonical log stays sacred — a regenerable projection), ingestion rides a real broker under Sparkplug discipline, and login replaces the role switcher — every decision lands against a username, in the store and the audit sidecar |
| **Deployable** | `milestone-9-app` (T1–T6) | The stack out of the dev loop and into one `docker compose` command: TimescaleDB live store, hardened broker, telemetry with retention, dynamic device onboarding, Grafana + Langfuse at both ends — and the grounded ask behind a tool boundary, traced end to end |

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
The building blocks, in the order they earn their place:

| Building block | What it is |
| :-- | :-- |
| **Rerun SDK** 📡 | Timeline-native logger + viewer: log any entity (3D points, meshes, images, scalars, tables) with timestamps, and one `shift` timeline scrubs 3D, plots and tables in sync. Recorded `.rrd` files are self-contained — any shift can be replayed later, no server needed. |
| **Blender (`bpy`)** 🧊 | Scene authoring in meters, Z-up: build the factory headless and export `mesh.npz` (float32 triangle soup + uint8 sRGB vertex colors, Lambertian shade baked in) — the bridge contract the full twin reuses. |
| **ERP export + adapter** 🔌 | The system-of-record seam: connectors (file drop today, SQLite stand-in; a real DB/API poller plugs into the same seam) normalize into a canonical event log — `order.received`, `material.intake`, `unit.stage.enter/exit`, `order.packed`, `order.shipped`, `alert.raised`. Kind-aware idempotent cursor (byte offset or rowid; a mismatch refuses); unknown or malformed lines become `alert.raised` — never dropped silently, never crash the adapter. |
| **Motion model** 🚚 | `position(t)` derived from events only: dwell at a zone anchor between arrivals, straight-line seams between anchors in transit. No fabricated paths — the twin doesn't make up data. Where the log records creation and passage but not transformation, consumption is **inferred and bounded** (milestone-4 `motion.py`): a parent leaves the floor when its last child is created, a packed can leaves with it — removal only, entities never teleport. |
| **Babylon.js** 💻 | The browser-native twin surface (`babylonjs-hello-world` → `milestone-2-app`): a locked top-down 2D plan view, layout-as-data (the client never hardcodes the floor plan), and one clock driving scene + panels + charts — every panel is a pure function of (events, t), so scrubbing is sync by construction. |
| **MQTT + Sparkplug-style ingestion** 🎧 | The twin's ear from `milestone-3-app` on: NBIRTH/NDEATH/NDATA topics, Last-Will testament, fail-closed lifecycle — a gapped source is named with its duration, never silently backfilled. The camera plugs in as a sensor; a deterministic emulator stands in for it in every test. `paho-mqtt` is the only core dep beyond stdlib. |
| **Read-only API + MCP** 🏢 | The operational surface (`milestone-4-app`, `milestone-6-app`): versioned `/v1/` HTTP + stdio MCP (ten tools, ALL reads), RBAC as policy-as-data enforced at the edge. No write path exists: AST-proven, not promised. |

---

## 📚 Research — a tour of the folders

**The learning ladder (in order):**

```
📡 rerun-hello-world      H0–H3: log → view → record → replay; one timeline moves 3D + feed + plots + tables    (hello timeline)
🧊 blender-hello-world    P0:   headless bpy scene → mesh.npz → Rerun Mesh3D bridge                             (hello geometry)
🏭 erp-hello-world        P1–P4: ERP export → canonical events → totes moving over the real Blender floor; snapshot fast start; AI layer (anomaly scan, grounded ask, advisory recs)   (hello twin)
🍍 milestone-1-app        M1–M4: 12-step order-to-cash, event-sourced — lineage, count reconciliation, quality gates; watchdog + MCP agent loop; Rerun Floor/ERP replay   (the twin)
💻 babylonjs-hello-world  B0–B4: Python data → browser render → scrub timeline → deterministic replay; Python-oracle parity to 1e-9; fit verdict — LIFT   (hello browser)
🌐 milestone-2-app        N1–N4: backend ported unchanged; Babylon.js 2D web viewer — layout-as-data floor plan, scrub replay, DOM panels; A-vs-B snapshot verdict   (the digital shadow)
🎥 milestone-3-app        L1–L5: MQTT/Sparkplug ingestion, camera-as-sensor, lifecycle trichotomy, perception + registration, retention   (the honest listener)
🏢 milestone-4-app        C1–C5: ISA-95 hierarchy, machine state machines, KPIs + alarms, policy-gated read-only HTTP + MCP API, container stack   (the operational layer)
🔮 milestone-5-app        S1–S4: discrete-event sim lane on a separate log, what-if scenarios, plan-vs-actual deviation, rules-first predictive maintenance   (the sim lane)
🛡️ milestone-6-app        R1–R5: hardened stack + gateway auth, observability, chaos suite, recovery drills, schema versioning   (boring & recoverable)
👷 milestone-7-app        O1–O7: operator surface over /v1/ — role-scoped shell, Babylon floor, alarm ack/resolve, cited insights, named sim lanes, device onboarding   (the operator surface)
🚀 milestone-8-app        T1–T5: production readiness — SQLite live store + explicit migration, broker ingestion (NBIRTH/NDEATH/NDATA), login replaces the role switcher, fulfillment KPI, bundle split   (production readiness)
🏗️ milestone-9-app        T1–T6: deployable — TimescaleDB live store + caggs, one-command compose stack, telemetry + retention, device templates + dynamic onboarding, ask tool + Langfuse mirror   (deployable)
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

### 📁 [babylonjs-hello-world](babylonjs-hello-world/)

The same job `rerun-hello-world` did for the Rerun viewer, for a browser
frontend: prove **Python data → browser render → interactive timeline →
deterministic replay** in Babylon.js *before* it gets lifted into
`milestone-2-app`. One simulated shift: three totes walk the toy factory
flow while an orders table, throughput scalars and a cold-store °C
sparkline all update on **the same clock** — scrub twice to the same
minute and you land on the same numbers, by construction.

| Step | What's inside | 🎯 Takeaway |
| :-- | :-- | :-- |
| **B0 — Env** | Vite + TS in `web/` (not the CDN fallback); Babylon 9.40 pinned; DOM-overlay panels instead of Babylon GUI; the locked top-down 2D camera recipe | Decide the shape that gets lifted — the milestone-2 frontend is this decision, not a spike to throw away |
| **B1 — First scene** | Python emits the canonical JSONL (167 events, same shape as milestone-1's); the browser renders zone pads + labels and three moving totes on a shared clock | The data contract ports for free — the log shape is already the twin's |
| **B2 — Record & replay** | `positionAt()` as a pure function of (stops, t); scrub bar; Python-oracle parity over 241 samples × 3 totes to 1e-9; 13/13 headless tests | Scrub-safety by construction — Node 26 strips TS natively, so the suite runs with zero test-framework deps |
| **B3 — Panels** | Orders table + throughput scalars + cold-store °C line as DOM panels reading the same minute from the same clock; 18/18 tests | Sync is structural, not synchronized-by-hand — every panel is a pure function of (events, t) |
| **B4 — Fit verdict** | Measured against the Rerun experience: bundle 1,215 kB (293 kB gzip), ~35 lazy chunks, polling-vs-SSE one-pager | **LIFT** into milestone-2-app — keep the shape, adapt the details; Rerun won time-to-first-pixel, but for a web-facing twin the Babylon leg is the one that scales |

→ [README](babylonjs-hello-world/README.md) · [MISSION](babylonjs-hello-world/MISSION.md)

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

### 📁 [milestone-3-app](milestone-3-app/)

The honest listener: MQTT ingestion with Sparkplug-style discipline, and
the camera as a sensor — the first **perception-native** milestone. An
append-only canonical log, declarative topic→event mapping, fail-closed
source lifecycle (birth / data / death — never a silent backfill), a
deterministic camera emulator with plantable perception failures, and a
read-only Rerun viewer. The plant core stays byte-identical to
milestone-1-app; what changed is how data gets in — and how honestly it
gets reported. `paho-mqtt` is the only new core dep; a test proves the
core stays stdlib + paho (Rerun is viewer-layer only).

| Gate | What's inside | 🎯 Takeaway |
| :-- | :-- | :-- |
| **L1 — Contract** | `registry.py` (asset model v3.1.0) + `mapping.json` — declarative topic→event mapping (ROADMAP 2.1) | The mapping is data: topics become events without per-topic adapter code |
| **L2 — Ingest** | `adapter.py` — NBIRTH/NDEATH/NDATA + Last-Will testament (ROADMAP 2.2) | The broker testifies about dead sources — Sparkplug-style discipline at the edge |
| **L3 — Lifecycle** | `lifecycle.py` + `health.py` — fail-closed source lifecycle (ROADMAP 2.3) | A gapped source is named with its duration — never silently backfilled |
| **L4 — Perception** | `perception.py` + `registration.py` + `cameras.json`; `viewer.py` replays the log into Rerun (ROADMAP 2.4 + P1′) | The camera is a sensor with provenance — the stub fallback never fabricates an image the wire didn't deliver; the viewer is read-only over the log |
| **L5 — Retention** | `retention.py` (ROADMAP 2.5) | The canonical log's lifecycle ends with declared retention, enforced in code |

Exit test: the broker is killed mid-shift — the health doc **names the
gapped sources and the duration**, and the replay comes out clean.
"Camera offline" ≠ "broker down" ≠ "torn tail": the trichotomy is proven,
not asserted. The planted failure that proves it: an occluded camera
(`--scenario occlusion`) fires an alarm but delivers zero detection frames
— `m3-perception` names the `occlusion_gap` failure, cites its evidence,
and **exits 1**. One documented deviation: the ROADMAP sketches a
Babylon.js web viewer at 2.4 — milestone-3 replays into **Rerun** instead
(the web viewer is milestone-2's lift, already proven). Recorded in
MISSION.md, not quietly swapped.

→ [README](milestone-3-app/README.md) · [MISSION](milestone-3-app/MISSION.md)

### 📁 [milestone-4-app](milestone-4-app/)

One twin, many consumers: the operational layer arrives. ISA-95 /
IEC 62264-2 hierarchy as data, guarded machine state machines, KPIs and
alarms beside the log, and a versioned read-only HTTP + MCP surface with
RBAC as policy-as-data enforced at the edge — the Ditto pattern, turned
inward. The core ports from milestone-3-app unchanged except package
names, and the ported suite is the contract against drift. One dependency
total: `paho-mqtt` — the operational layer itself is stdlib-only.

| Gate | What's inside | 🎯 Takeaway |
| :-- | :-- | :-- |
| **C1 — Hierarchy** | `hierarchy.py` + `hierarchy.json` — enterprise → site → area → work-center → machine as data (ROADMAP 3.1) | The plant structure is data: `m4-hierarchy resolve` walks any canonical log through it |
| **C2 — State** | `statemachine.py` — guarded machine states: up-and-busy / down-pre-planned / down-remedial, AMS 300-1 dynamic flows (ROADMAP 3.2) | Machine state is derived from events, never declared — the log decides what the machine is doing |
| **C3 — KPIs + alarms** | `kpi.py` + `alarms.py` — OEE, cycle time, WIP age, gate pass rates beside the log (ROADMAP 3.3) | Pure folds over the canonical log — advisory only; the log remains the source of truth |
| **C4 — API** | `api/server.py` (`/v1/` HTTP) + `api/mcp_server.py` (stdio, ten tools, ALL reads) + `policies.json` (ROADMAP 3.4) | RBAC as policy-as-data enforced at the edge — the Ditto pattern, turned inward |
| **C5 — Stack** | `deploy/` — broker + twin + consumer, one command (ROADMAP 3.5) | A second consumer ships against the same API without touching internals — and is proven stdlib-only by AST |

Exit test: a second consumer (`m4-consumer`, one-shot) builds the full
shift report through `/v1/` only — health ok, 263 events · OEE 1.0 ·
gates 80/80 · cycle 158 min production / 174 min order · WIP 0 at close ·
0 alarm violations — and imports zero app modules (`tests/test_c5.py`
proves it by AST). An unauthorized caller is denied **by policy, at the
edge**. And no write path exists — AST-proven, not promised.

→ [README](milestone-4-app/README.md) · [MISSION](milestone-4-app/MISSION.md)

### 📁 [milestone-5-app](milestone-5-app/)

The sim lane: what-if scenarios without contaminating what-did. A
discrete-event simulation runs on **its own log** with its own id space;
what-if scenarios (bottleneck, machine down, demand spike) are forward
simulations whose faults live in the report, not the log; plan-vs-actual
deviation reuses the erp/m1 anomaly trio; and predictive maintenance is
rules-first and ADVISORY-only, with ML documented as a later seam, not
built. The physical log is sacred: sha256 identical before == after any
sim run, test-gated with the digest pinned.

| Gate | What's inside | 🎯 Takeaway |
| :-- | :-- | :-- |
| **S1 — Sim engine** | `sim/engine.py` — discrete-event sim on a separate log: `source: "sim"`, `SIM-` id space (ROADMAP 4.1) | The sim lane gets its own log and its own id space — the physical log is sha256-gated sacred |
| **S2 — What-if** | `sim/whatif.py` — forward simulation: bottleneck, machine down, demand spike (ROADMAP 4.2) | Faults live in the report, not the log — a what-if never contaminates what-did |
| **S3 — Deviation** | `deviation.py` — plan-vs-actual on the existing dwell / ts-regression / count-drift detectors, per-lane sidecars (ROADMAP 4.3) | The erp/m1 anomaly trio, adapted — deviations cite their evidence rows, per lane, no cross-contamination |
| **S4 — Predictive** | `predictive.py` — rules-first recommendations on planted history; ADVISORY-only sidecars (ROADMAP 4.4) | ML is a documented seam, not built — a human approves, always |

Exit test: the sim bottleneck **reproduces in the viewer** as congestion +
dwell findings citing `SIM-` rows — and the physical log comes out
byte-identical (263 events, byte-identical to the m3 oracle — the digest
the sha256 gate pins). The viewer replays any lane: `m5-viewer --run-dir
sim-run/whatif-bottleneck --lane sim`.

![The bottleneck bites — units stack where quality is starved](milestone-5-app/assets/milestone-5-line_05.png)

The bottleneck bites — units stack where quality is starved: entity dots
pile up as the queue cannot clear, and the first dwell deviation fires at
08:30. This is the congestion the exit test asks for.

![The twin names it — five dwell deviations, each citing its evidence rows](milestone-5-app/assets/milestone-5-deviation_01.png)

The twin names it — five `dwell_deviation` findings, each citing its
evidence rows (e.g. dwell drifting 135.0 → 150.0, +15.0 min). The fault
lives in the sim lane's report; the physical log comes out byte-identical.

→ [README](milestone-5-app/README.md) · [MISSION](milestone-5-app/MISSION.md)

### 📁 [milestone-6-app](milestone-6-app/)

Boring & recoverable — production hardening, earned: a one-command stack
where the gateway is the only authenticated edge, observability with OTel
metrics/traces, a chaos suite that attacks the system on purpose, recovery
drills against a disk that no longer exists, and schema versioning that
names unknown versions instead of guessing them. The twin stays a pure
reader; the canonical log mounts read-only.

| Gate | What's inside | 🎯 Takeaway |
| :-- | :-- | :-- |
| **R1 — Orchestration + edge auth** | `deploy/` — one-command stack (broker + twin + gateway + consumer); `gateway.py` — authn/RBAC terminates at the edge, stateless, policy-as-data (ROADMAP 5.1 + 5.2) | The gateway is the only thing that authenticates; the twin behind it publishes no port |
| **R2 — Observability** | `observability.py` — OTel metrics/traces, JSON logs, health-doc alerting (ROADMAP 5.3) | Structured logs stay stdlib; console exporters today, OTLP the documented seam |
| **R3 — Chaos suite** | `chaos/runner.py` + `chaos/scenarios.py` — four named injections: network partition, broker restart, torn tail, clock skew; inject → observe → assert (ROADMAP 5.4) | Same seed = byte-identical logs — chaos that is itself deterministic, so a failure is reproducible |
| **R4 — Recovery drills** | `recovery.py` — snapshot cadence, disk-loss replay drill, retention enforcement; the canonical log never shrinks (ROADMAP 5.5) | The exit test: the log survives a disk that no longer exists — byte-for-byte, verdict `REPLAYABLE` |
| **R5 — Versioning** | `versioning.py` — every event tagged; old logs replay under the new schema; unknown versions named, never guessed (ROADMAP 5.6) | Replay milestone-1's log through the versioned schema — 263 events, registry 3.1.0, `REPLAYABLE` |

Exit test (R4): feed → snapshot → simulated disk loss → restore → replay —
the health doc shows recovery, the two sha256 strings are the same string,
and the verdict is **REPLAYABLE**. Then R5 replays milestone-1's log
through the versioned schema. And the edge actually denies: a tokenless
`/v1/health` request comes back `401` with the decision logged at the
gateway — no token ever touches the walkthrough.

![Chaos timeline — four named injections, each inject → observe → assert](milestone-6-app/assets/m6-03-chaos-timeline.svg)

The chaos timeline under `--seed 7`: network partition, broker restart,
torn tail, clock skew — each inject → observe → assert. All four scenarios
pass, and the same seed replays byte-identical.

→ [README](milestone-6-app/README.md) · [MISSION](milestone-6-app/MISSION.md)

### 📁 [milestone-7-app](milestone-7-app/)

The operator surface: the twin becomes **the thing operators actually
watch**. A non-technical employee, scoped to their role, reads plant
state, sees alarms, and resolves a finding **without an engineer in the
room** — over the existing `/v1/` stack, adding no backend capability:
the browser talks only to the m6 gateway (the only authenticated edge),
and the only write-like actions are human-approved alarm/finding acks +
resolves in an audit sidecar — the canonical log comes out
sha256-identical.

| Gate | What's inside | 🎯 Takeaway |
| :-- | :-- | :-- |
| **O1 — shell** | sidebar nav, KPI strip, hierarchy navigation; the shell imports **zero** domain packages — an import-graph test pins it | The shell knows no domains: it renders what `/v1/` delivers, nothing it invents |
| **O2 — floor** | the m2 Babylon lift over `/v1/layout` — layout-as-data, canvas picking, unit/zone pop-ups (P1/P2/P8) | The floor is data: the client never hardcodes the plan, and motion is the twin's own |
| **O3 — roles** | Viewer/Operator/Engineer switcher on an inclusion-chain ladder; edge denials carry **zero domain fields** | Absent-not-hidden: a denied response has no domain data to hide |
| **O4 — alarms** | narrow gateway write path (ack/resolve) → audit sidecar; bell + P9/P5/P7/Logs surfaces; sha256 proof after a live ack | Alarms are the only writes — the log stays sacred, proven by hash, not promise |
| **O5 — insights** | `POST /v1/ask` at the edge — grounded answers, citations validated against fetched event ids; ADVISORY recs with human approve; quality fold | Insights cite, or they don't render — unknown citations are named, never laundered |
| **O6 — lanes** | `?lane=sim` folded at the edge + `/v1/sim` scenario menu; lane pill, simulator + what-if pop-ups, P1 plan-vs-actual curve | The lane is named, always — what-if never contaminates what-did, and the UI says which lane you're on |
| **O7 — devices** | P10 detail, P11 config (stale writes refused by the edge), P12 pool/binding with the inferred-datatype chip, P13 users on a versioned roster | Devices are onboarded by a human, not by a config file — the UI binds existing profiles only, and datatype rides discovery, never guessed into a binding |

O1–O7 + the Exit walkthrough: built and **signed off** (Mike,
2027-01-01) — every gate closed on tool output or his sign-off, never
self-certified. milestone-7 is **superseded by
[milestone-8-app](milestone-8-app/)** — the production-readiness leg
reuses this surface, re-runs the O7 wire contract against the SQL live
store, and replaces the role switcher with login.

![The operator shell — devices-tree sidebar, KPI strip, doorway tabs](milestone-7-app/assets/milestone-7-app_o1_shell.png)

The shell at boot: the devices-tree sidebar (rooms folded, placed sensors
with live read-outs), KPI strip, doorway tabs — every number a pure render
of what the edge delivered, nothing hardcoded.

![The floor — the m2 Babylon lift over /v1/layout](milestone-7-app/assets/milestone-7-app_o2_floor.png)

The floor: zones, stations and moving units over `/v1/layout` — the same
layout-as-data contract milestone-2 proved, now behind the gateway's RBAC
edge.

![A grounded answer — every citation resolves to a log event](milestone-7-app/assets/milestone-7-app_o5_ask_answered.png)

O5's ask pop-up: a live question answered from the twin's own data —
every citation chip resolves to an event, and clicking one deep-links P7
to exactly that row. Unknown citations are named, never laundered.

→ [README](milestone-7-app/README.md) · [MISSION](milestone-7-app/MISSION.md)

### 📁 [milestone-8-app](milestone-8-app/)

Production readiness — the leg that takes the stack out of PoC shape.
The live store becomes **SQLite** (the canonical log stays sacred — SQL
is the live store and write surface, never a replacement), the stack
ingests from a **real broker** under Sparkplug discipline (Paho client
behind the gateway; the sim publisher emits NBIRTH/NDEATH/NDATA and
rebirths on reconnect), and **every decision lands against a person** —
login replaces the role switcher, the audit lane's actor is the username
with the bound subject behind it. Plus the material-fulfillment KPI fold
and the Babylon bundle split. Nothing m7 shipped changes shape on screen:
the wire contracts move to SQL, the behavior stays byte-identical.

| Gate | What's inside | 🎯 Takeaway |
| :-- | :-- | :-- |
| **T1 — SQL** | `store.py` LiveStore — nine tables; `migrate.py` the explicit import step, reconciled row-for-row | The live store becomes SQL; the canonical log stays sacred — the store is a regenerable projection, rebuilt via `m8-migrate`, never the record |
| **T2 — the wire** | `sim.py` — three SIM- devices under the Sparkplug convention (NBIRTH/NDEATH/NDATA, rebirth on reconnect); loopback mosquitto; `MqttBridge` (paho) riding inside the gateway | The full chain — sim → broker → gateway → SQL → SSE → floor — with no reload anywhere; kill the broker and FEED DOWN names the gap, readings freeze, recovery is the emitter's own rebirth |
| **T3 — login** | `session.py` — username-only login, scrypt hash, 12 h TTL, lockout guard; `policies.json` default-deny at the edge | The role switcher is gone — a decision lands against a username with its bound subject behind; a refusal is information, not an outage: the 403 cites the policy row |
| **T4 — KPI** | `/v1/kpis` material fulfillment + the windowed throughput chart (24 h · 10 m · 1 m) on the floor's right rail | One payload rides strip, tile and chart — the tile equals the payload to the byte, never a client guess |
| **T5 — hygiene** | The Babylon bundle split — entry 1,331.72 kB → 154.25 kB behind one lazy seam in `renderer.ts` | The engine loads lazily; a failed chunk names itself instead of taking the shell with it |

Signed off (2027-01-01, Mike): T1 · T2 · T3 · T4 · T5 · Exit — the
production chain — plus the post-review hardening and the credential
seam (Open decision #10). The gateway stays standalone stdlib by
discipline: store and bridge are INJECTED into `gateway.serve()`, and
the m6 AST whitelist test stays green, untouched.

![The chain running — FEED RUNNING, the cold store's temp riding the rail](milestone-8-app/assets/milestone-8-app_t2_chain_running.png)

The T2 chain live: sim → broker → gateway → SQL → SSE → floor, no reload
anywhere — the badge says what the hub said, never "running" on faith.

![The broker killed — FEED DOWN, every chip offline, readings frozen](milestone-8-app/assets/milestone-8-app_t2_drill_down.png)

The gap named, never papered over: the broker killed, FEED DOWN in the
badge, readings frozen at the last observation — and the sim's rebirth
brings every chip back online.

![T3 login — the username-only sign-in card on the dark shell](milestone-8-app/assets/milestone-8-app_login.png)

The T3 login surface: the role switcher is gone — username-only, and the
edge's refusals render verbatim.

→ [README](milestone-8-app/README.md) · [MISSION](milestone-8-app/MISSION.md)

### 📁 [milestone-9-app](milestone-9-app/)

The deployable leg: the stack stops being a dev loop and becomes **one
`docker compose` command** — TimescaleDB underfoot (the canonical log
stays sacred; the store is a regenerable projection), a hardened broker,
telemetry with retention that never touches the log, devices that join
**dynamically** (publish the right payload to the right topic →
placeable automatically, readouts rendered from a coded device template),
and Grafana + Langfuse watching both ends. The grounded ask moves
**behind a tool boundary** — a stdio MCP server that owns grounding →
model call → citation validation — with every ask mirrored to Langfuse
as one 4-span trace, fail-soft. Signed off (2027-01-02, Mike): T1–T6 +
Exit + the post-Exit rows.

| Gate | What's inside | 🎯 Takeaway |
| :-- | :-- | :-- |
| **T1 — Store swap** | `store.py` — TimescaleDB hypertable + three continuous aggregates; m8's tables ported 1:1; `m9-migrate` reconciles row-for-row against the fold oracles | The store becomes SQL-at-scale; the wire contract is byte-identical — m8's suite green, UNMODIFIED, as the drift oracle |
| **T2 — One-command stack** | `deploy/compose.yaml` — seven services, every bind loopback-only, health-gated; `run/dev.sh` the same surface with a port preflight | Clean clone → `.env` → up, zero manual steps; the broker-kill drill names FEED DOWN and windows the gap — never backfills |
| **T3 — Telemetry into the TSDB** | Retention policy + the time-window lane (`read_telemetry`/`read_buckets`) behind the edge | History answers through the edge with its source named (hypertable vs cagg); `twin_ro` is SELECT-only, refused on writes |
| **T4 — Template registry** | `templates/` — what a device IS, as data: metrics, units, ranges, coded zones (IEC 60751 / ISO 20816-1 bands borrowed, the boundary named) | The registry is data, never code — fail-closed at the door; standards cited as schemas, not certification |
| **T5 — Dynamic onboarding** | NBIRTH template hint → discovered pool → scripted human placement → readouts per template | A new device type joins without hand-registration; the room is derived by the fold, never guessed |
| **T6 — Observability + recovery** | Structured JSON from all three services, deduped findings, the recovery drill (snapshot → disk loss → restore → rebuild) | The projection can die and be born again — the corrupt variant names its fallback, and the fallback ACTUALLY RUNS |
| **Post-Exit — Ask tool + Langfuse** | `ask_tool.py` — stdio MCP, `grounded_ask(question)` owns the whole ask; stdlib OTLP-JSON mirror, one trace per ask | The model call sits behind a named, securable seam; a dead tool degrades to a named 502, never a crash; keys never ride in a trace |

![The compose stack, whole — twin, gateway, sim, web, Timescale, broker and Grafana, with the Langfuse side beside them; every container Up and healthy](milestone-9-app/assets/milestone-9-docker-deploy.png)

The stack as one command: seven containers Up and healthy, every bind loopback-only — the deployable shape the milestone's name promises.

![The grounded ask answered — FND-TL-001 named open, the bundle's gaps stated plainly, the latest packing pinned to EV-000246](milestone-9-app/assets/milestone-9-ask-popup.png)

The grounded ask on the operator surface: the answer cites the events it derives from — the open finding, the gap, the packing event — or it doesn't render.

![The never-guess contract rendered — "I can't answer that one from this bundle — there is no temperature data in it"](milestone-9-app/assets/milestone-9-ask-popup-never-guess.png)

And the refusal, rendered verbatim: no temperature data in the bundle, so the answer says so, names the specific gap, and points at the one plausible lead. A refusal is information, not an outage.

→ [README](milestone-9-app/README.md) · [MISSION](milestone-9-app/MISSION.md)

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
| P1′ | Vision-derived unit ids + detection overlays on camera feeds | ✅ done (shipped as milestone-3 L4) |
| P3 | BarChart WIP views + flow graph | ✅ done |
| P4 | AI layer: anomaly detection, "ask the factory", synthetic scenarios, advisory recommendations (ladder items 1/2/3/6) | ✅ done |
| **M1–M4** | milestone-1-app: 12-step event-sourced cycle — lineage, count reconciliation, quality gates, watchdog, MCP agent loop, Rerun replay | ✅ done |
| **B0–B4** | babylonjs-hello-world: Python data → browser render → scrub timeline → deterministic replay; Python-oracle parity to 1e-9; fit verdict — LIFT | ✅ done |
| **N1–N4** | milestone-2-app: backend port + Babylon.js 2D web viewer — layout-as-data floor plan, scrub replay, pure-function panels; A-vs-B verdict | ✅ done |
| **L1–L5** | milestone-3-app: MQTT/Sparkplug ingestion, camera-as-sensor, lifecycle trichotomy, perception + registration, retention | ✅ done |
| **C1–C5** | milestone-4-app: ISA-95 hierarchy, machine state machines, KPIs + alarms, policy-gated read-only HTTP + MCP API, container stack | ✅ done |
| **S1–S4** | milestone-5-app: discrete-event sim lane on a separate log, what-if scenarios, plan-vs-actual deviation, rules-first predictive | ✅ done |
| **R1–R5** | milestone-6-app: hardened stack + gateway auth, observability, chaos suite, recovery drills, schema versioning | ✅ done |
| **O1–O7** | milestone-7-app: operator surface over /v1/ — role-scoped shell, Babylon floor, alarm ack/resolve (audit lane), cited insights, named sim lanes, device onboarding (P10–P13) | ✅ done — all gates + Exit signed off; superseded by milestone-8-app |
| **T1–T5** | milestone-8-app: SQLite live store + explicit migration, broker ingestion (NBIRTH/NDEATH/NDATA) behind the gateway, login replaces the role switcher (scrypt sessions, 12 h TTL), fulfillment KPI + windowed chart, Babylon bundle split | ✅ done — signed off 2027-01-01 |
| **T1–T6** | milestone-9-app: deployable — TimescaleDB live store + caggs, one-command compose stack (hardened broker, loopback-only), telemetry + retention, device template registry + dynamic onboarding, Grafana + Langfuse, grounded ask behind a tool boundary | ✅ done — signed off 2027-01-02 |

Phase numbers follow each repo's `MISSION.md` (build order), not the
generic P0–P4 list — when in doubt, the MISSION wins. Maturity rungs:
H0–H3 = viewer de-risk; P0 = static 3D model; P1–P2 = **digital shadow**
(P2V pipeline); P2.5–P3 = **live-data twin**; P1′ = perception (DTS
slot 1); P4 = **predictive twin**; M1–M4 = **full process twin**
(mirroring, watchdog + human-governed agent loop); N1–N4 =
**digital-shadow web surface** over the same twin (browser-native,
scrub timeline); B0–B4 = **web-loop de-risk** (the lift that becomes
N1–N4); L1–L5 = **perception-native listener** (P1′ delivered);
C1–C5 = **operational layer** (hierarchy → policy-gated API);
S1–S4 = **what-if lane + predictive twin** (rules-first; ML documented
as a seam); R1–R5 = **infrastructure** (chaos-proven, recoverable,
replayable); O1–O7 = **the operator surface** (the twin becomes what
operators watch: roles at the edge, alarms as the only writes, cited
insights, named lanes); T1–T5 = **production readiness** (the stack out
of PoC shape: SQL live store, broker lane at the edge, login
accountability); T1–T6 (milestone-9) = **deployable** (the stack as one
compose command: TSDB underfoot, telemetry with retention, devices that
join by publishing, observability at both ends).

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
folds into P1′ (perception — shipped as milestone-3 L4); item 5 stays
deferred. The grounding
rule extends motion honesty to the AI layer: every finding, answer
and recommendation cites the events it derives from — the twin never
states what the log does not support.

Anti-pattern named in [17]: **"accidental architecture"** — one-off
pilot builds that must be rebuilt per use case. Our repeatable template
(config → scene → connector → viewer) is the answer; every new use
case's data needs go into the schema *before* the first use case ships.

The milestone: the twin running against **live or simulated data**,
continuously surfacing flow issues — the read-only projection becomes the
thing operators actually watch. The loop is closed: the m2 viewer's LIVE
mode polls a running log tail — the same loop, one adapter seam away from
a real ERP. milestone-3 ingests live MQTT + camera data into that log;
milestone-5 runs the what-if lane beside it; milestone-6 keeps the whole
stack boring and recoverable under chaos; milestone-7-app is that frame
made surface — the operator surface over the same stack, O1–O7 + Exit
all signed off; milestone-8-app is that
stack out of PoC shape — the live store becomes SQL, the broker lane
rides inside the gateway, and login replaces the role switcher, so every
decision lands against a username; milestone-9-app makes it
**deployable** — one compose command over TimescaleDB, devices that join
by publishing, and the grounded ask behind a tool boundary, traced end
to end.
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
zone pads only). The milestone apps are standalone — no Blender
dependency, own logs, own stores; the container stacks
(`milestone-4-app/deploy`, `milestone-6-app/src/milestone_6_app/deploy`)
bind 127.0.0.1 only.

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

### babylonjs-hello-world

```sh
cd babylonjs-hello-world && uv sync              # once (Python 3.14, stdlib only)
cd web && npm install && npm run build && cd ..  # once (Node 20+, Babylon 9.40)

uv run babylonjs-hello-world          # emit the shift (paced ~30 s), serve web/dist, open a tab
uv run babylonjs-hello-world --emit-only              # just write run/events.jsonl
uv run babylonjs-hello-world --no-pace --no-browser  # headless
cd web && npm test                                   # 18 headless tests, ~90 ms
```

### milestone-3-app

```sh
cd milestone-3-app && uv sync --group dev

uv run pytest tests/ -q                    # all green — no network, no mocks
uv run milestone-3-app                     # canonical shift → run/events.jsonl
uv run m3-adapter                          # L2 — live ingestion off the broker
uv run m3-health                           # L3 — derived health doc
uv run m3-viewer                           # L3/L4 — Rerun replay: health + detection overlays

# the honest-listener proof: a blinded camera, named with evidence, exit 1
uv run m3-adapter --emulate --run-dir test-occ --scenario occlusion --seed 42
uv run m3-perception --run-dir test-occ
```

### milestone-4-app

```sh
cd milestone-4-app && uv sync --group dev

uv run pytest tests/ -q                    # all green — no network, no mocks
uv run m4-hierarchy check                  # C1 — contract ↔ registry ↔ floor consistency
uv run m4-hierarchy resolve --events run/events.jsonl
uv run m4-state                            # C2 — machine state machines + no-drift fold
uv run m4-kpi                              # C3 — KPI + alarms sidecar
uv run m4-api                              # C4 — versioned read-only HTTP surface
uv run m4-mcp                              # C4 — stdio MCP: ten tools, ALL reads
uv run m4-consumer                         # C5 — the exit test: second consumer, /v1/ only

# C5 — the container stack (127.0.0.1 only)
cd deploy
cp -n .env.example .env                    # never clobbers an existing .env — tokens live there
docker compose up -d --wait                # broker → twin → consumer, health-gated
docker compose ps -a                       # consumer shows as Exited (0)
docker compose down
```

### milestone-5-app

```sh
cd milestone-5-app && uv sync --group dev

uv run pytest tests/ -q                    # all green — no network, no mocks
uv run milestone-5-app                     # physical lane: one cycle, sacred log (sha256-gated)
uv run m5-sim                              # sim lane: clean baseline → sim-run/
uv run m5-whatif                           # forward sim: bottleneck / machine down / demand spike
uv run m5-deviation                        # plan-vs-actual: dwell / ts-regression / count-drift
uv run m5-predictive                       # rules-first recommendations — ADVISORY only
uv run m5-viewer --run-dir sim-run/whatif-bottleneck --lane sim   # the exit test, in the viewer
```

### milestone-6-app

```sh
cd milestone-6-app && uv sync --group dev

uv run pytest tests/ -q                    # all green — no network, no mocks

# R3–R5 — chaos, recovery, versioning
uv run m6-chaos --run-dir run/chaos --seed 7 --svg run/chaos/timeline.svg
uv run m6-recovery drill --run-dir run/recovery-drill --backup-dir run/recovery-drill-backup
uv run m6-versioning replay ../milestone-1-app/run/events.jsonl   # REPLAYABLE

# R1 — the stack (127.0.0.1 only; the gateway is the only authenticated edge)
cd src/milestone_6_app/deploy
cp -n .env.example .env                    # never clobbers an existing .env — tokens live there
docker compose up -d --build
docker compose ps -a                       # broker/twin/gateway Up (healthy); consumer Exited (0)
docker compose logs gateway                # one JSON line per request — denials land here
docker compose down
```

### milestone-7-app

```sh
cd milestone-7-app && uv sync --group dev

.venv/bin/python -m pytest tests/ -q      # the static server's wire, byte-level — all green
cd web && npm install && npm test         # headless TS tests (node --test) — all green
npx tsc --noEmit && npx vite build        # types clean + bundle → web/dist
cd ..

run/dev.sh                                # dev loop: twin :8799 + gateway :8798 + Vite :5173
                                          # prereqs: milestone-4-app built, milestone-6-app present;
                                          # Ctrl-C stops all three
```

The dev loop is the topology production runs: the browser talks only to
the gateway, which authenticates + applies `policies.json` and forwards
(bearer included) to the twin. The static server — `npm run build` then
`uv run milestone-7-app`, on :8080 — exists to smoke-test the built
bundle; it proxies nothing, on purpose (`/v1/` answers `not_proxied`).

### milestone-8-app

```sh
cd milestone-8-app && uv sync --group dev

.venv/bin/python -m pytest tests/ -q      # all green

run/dev.sh                                # full stack: sim + loopback broker :18883 +
                                         # twin :8799 + gateway :8798 + Vite :5173;
                                         # Ctrl-C stops all
```

The dev loop grows a wire: three SIM- devices publish
Sparkplug-disciplined NBIRTH/NDEATH/NDATA to m6's loopback-only
mosquitto, the paho bridge rides inside the gateway, and the SQL live
store (`run/twin.db`) is rebuilt from the record at any time via
`m8-migrate`. Login replaces the role switcher — the stack's one edge,
the stack's one identity.

### milestone-9-app

```sh
cd milestone-9-app && uv sync --group dev

cp -n .env.example .env                        # never clobbers — placeholders only;
                                               # live values stay in the gitignored .env
.venv/bin/python -m pytest tests/ -q           # all green (the store tests need the 5433
                                               # test store — its docker run is pinned in
                                               # compose.yaml's timescale ports comment)
run/dev.sh                                     # the whole stack as ONE compose command:
                                               # Timescale :5436 + hardened broker :18884 +
                                               # gateway :8798 + sim + web + Grafana :8801
```

The front door is http://127.0.0.1:8802 — not 8800, which the Langfuse
stack holds for its own web. The roster starts empty on purpose
("names are the operator's, not ours"): the sign-in card carries a
sign-up entry for the FIRST user — the edge opens it once, on an empty
roster, and closes it for good after (Mike's 2027-01-02 ruling) — and
later names ride the write:users lane, curl and all in the README.
