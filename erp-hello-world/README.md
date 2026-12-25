# ERP Hello World (P1–P4)

The ERP → Rerun leg of the twin, proven at hello-world scale: a
simulated ERP export drop is normalized into the canonical event log,
and a Rerun viewer replays that log as orders, moving totes and
throughput — over the real Blender floor from `../blender-hello-world`
when its `run/mesh.npz` exists.

**ERP stays the system of record.** The twin is a read-only projection;
nothing here writes back. In twin vocabulary: this repo is the
**P2V (physical-to-virtual) pipeline** + analytics layer of a
**process twin**; the running system is a **digital shadow** (Kritzinger
ladder) — automated P2V, deliberately **no V2P**. Read-only is a design
stance: *the twin is a projection, not a control plane* [23], [25]. The
canonical JSONL + entity map is the project's **data contract** — the
de facto interop standard (no universal DT standard exists; OPC UA/MQTT
come at instrumentation) [02].

![digital-twin-experiments architecture — fake ERP to canonical event log to Rerun twin, with a derived read-only AI layer](./assets/digital-twin-experiments_architecture.png)

## Quick start

```bash
uv sync

uv run erp-fake       # 1. write the simulated ERP export (run/erp-export.txt)
uv run erp-adapter    # 2. normalize -> canonical log (run/events.jsonl)
uv run erp-hello-world          # 3. replay into the Rerun viewer
uv run erp-hello-world --save run/erp.rrd   # …or record only

uv run pytest         # 85 tests

# P2.5 — alternate source + fast start
uv run erp-fake --target sqlite   # populate run/erp.db (SQLite stand-in)
uv run erp-adapter --source sqlite --cursor run/cursor-sqlite.json
uv run erp-snapshot               # run/snapshot.json (state + last ts)
uv run erp-hello-world --from-snapshot   # start at current state, replay only the tail

# P4 — AI layer (read-only: findings, answers, advice — never control)
uv run erp-anomaly-scan           # scan the canonical log -> run/anomalies.jsonl
uv run erp-scenario --seed 7 --inject dwell_jam --inject misroute
                                  # data factory: synthetic stream + closed-loop catch
uv run erp-ask "where TOTE-00419" # grounded query — every claim cites events
uv run erp-recommend              # ADVISORY recommendations — human approves
```

The adapter is idempotent: re-running it against an unchanged source
adds nothing (kind-aware cursor in `run/cursor.json` — byte offset for
file drops, rowid for SQLite; a kind mismatch refuses with the `--fresh`
hint, and legacy `{"offset"}` cursors migrate). Replaced the export
file? `uv run erp-adapter --fresh`.

![P1 gate — Floor tab: orders, alerts and the zone floor on the shift timeline](./assets/erp-hello-world_01.jpg)

P1 gate — Floor tab. A simulated ERP export drop arrives as the canonical event log and gets replayed: orders and alerts tables beside the Blender floor with its five zone-colored stations, all on the shared `shift` timeline. This is the twin's core stance — a read-only projection of the factory, never a control plane.

![P1 gate — ERP tab: per-zone throughput and WIP time series](./assets/erp-hello-world_02.jpg)

P1 gate — ERP tab. Per-zone throughput and WIP time series — the twin's analytics layer. Every line on these plots comes from the canonical event log alone; the viewer adds no numbers of its own.

![P2 gate — three totes mid-seam at 09:12:15](./assets/erp-hello-world_03.jpg)

P2 gate — three totes caught mid-seam at 09:12:15, moving between zone anchors along straight-line connector seams over the real Blender floor. Motion is derived from events only: dwell at anchors, straight-line transit between them, no fabricated paths.

![P2 gate — ERP panels still populated after the motion change](./assets/erp-hello-world_04.jpg)

P2 gate — the ERP panels (orders, alerts, throughput, WIP) still populated after the motion change. The 3D motion layer and the analytics layer are two independent projections of the same canonical log — breaking one does not take down the other.

![P2.5 gate — snapshot-started viewer at 11:20](./assets/erp-hello-world_05.jpg)

P2.5 gate — the viewer started with `--from-snapshot` at 11:20: current state (orders, alerts, tote positions) restored instantly, replaying only the tail of new events. The fast-start path any real deployment needs — you should not have to replay hours of history to see "now".

![P3 evidence — Floor tab mid-shift at 10:27: 2×2 blueprint tree and flow/WIP streams arrived](./assets/erp-hello-world_06.jpg)

P3 evidence — Floor tab at 10:27, mid-shift. The sidebar shows the named 2×2 blueprint tree and the `erp/flow` + `erp/wip_bars` streams arriving in the viewer: the P3 data contract landed. Taken on the Floor tab, so the ERP-tab rendering still needed proof — that is the next shot.

![P3 gate — ERP tab at 11:20: WIP bars (process=1) and the Flow topology in 3D](./assets/erp-hello-world_07.jpg)

P3 gate — ERP tab at 11:20. The 2×2 layout: throughput + WIP time series on top; current-state WIP bars and the Flow panel below. Bars show process = 1 (TOTE-00419 parked at the mixer, every other zone 0) — values come only from `state.wip()`, no fabricated counts. Flow renders the factory topology as five labeled zone nodes at their floor-plan positions joined by the four directed seams — a static 3D projection that survives Rerun 0.47's named-timeline GraphView collapse. This shot closes P3.

![P4 gate — Floor tab at 11:20: Findings and Advice panels from the AI layer](./assets/erp-hello-world_08.jpg)

P4 gate — Floor tab at 11:20, the AI layer live in the viewer. The Findings panel shows the anomaly scan's one honest result: TOTE-00419's `dwell_outlier` — 45 min in cold_store vs the 14-min cohort median, caught by the hybrid detector (process-knowledge topology + dwell-cohort statistics), with the derived-layer note stating it cites evidence events. The Advice panel below it turns that finding into an ADVISORY recommendation — inspect the cold_store chain before the next batch — with its evidence line (the unit's stage events) attached: recommend / explain / human approves, nothing executed, no write-back anywhere. Orders and Alerts keep rendering beside them, and the STREAMS list carries `erp/anomalies` + `erp/recommendations` — the twin's AI layer is derived from the canonical log, never authoritative over it. This shot closes P4.

## The loop

```
ERP file drop ──► adapter ──► events.jsonl ──► viewer ──► Rerun
 (pipe-delimited)  normalize    canonical       replay     orders table
                   + cursor     JSONL log       on         unit markers
                   + alerts                     "shift"    throughput/WIP
                                                           + WIP bars
                                                           + flow graph
```

The connector seam (P2.5): `FileDropConnector` and `SqliteDbConnector`
both hand a `FetchResult` to the same adapter core — a real DB/API
poller is one more connector, normalization untouched.

Raw shape (deliberately NOT the canonical schema — normalizing it is
the adapter's job):

```
2026-12-24T09:25:00Z|STAGE_IN|TOTE-00417|order=SO-88123|zone=process|station=station_mixer_01
```

Canonical events follow the small vocabulary in the creating-a-digital-twin
skill (`order.received`, `material.intake`, `unit.stage.enter/exit`,
`order.packed`, `order.shipped`, `alert.raised`). Unknown or malformed
lines become `alert.raised` events with the raw line in `meta` — never
dropped silently, never crash the adapter. The alert fallback's ts
rides the last *emitted* event, so the canonical log stays monotonic
(P2.5 fix — it used to inherit the last successful line's ts and
could run backwards).

## What this proves

- a file-drop ERP adapter with an idempotent, replayable cursor
- the canonical event schema survives a realistic shift (2 orders,
  3 totes, a temperature alarm, and two bad lines)
- units move between zone anchors in the viewer; shipped orders
  remove their totes; orders/throughput/WIP/alerts update on the
  shared `shift` timeline
- the P0 Blender mesh loads as the floor the units move over
- (P2) motion derived from events only — dwell at anchors, straight-
  line seams in transit, shipped units leaving the floor; no
  fabricated paths
- (P2.5) the source seam: file drop and SQLite stand-in produce
  byte-identical canonical logs; the cursor is kind-aware with
  replacement guards; `--from-snapshot` starts the viewer at current
  state and replays only the tail (motion paths still come from the
  full history)
- (P3) the ERP tab is a 2×2: throughput + WIP time series on top,
  current-state WIP bars and a static factory-flow graph below —
  bar values only from `state.wip()` (bar order is the identity;
  0.47 BarChart has no per-bar labels), graph nodes + edges in one
  `rr.log` call, `static=True` (topology is structure, not data) —
  rendered through a static 3D projection (`erp/flow_3d` →
  `Spatial3DView`) because 0.47's GraphView collapses recorded
  positions under any named timeline (probes + fix: MISSION)
- (P4) the AI layer is derived, never authoritative: the anomaly scan
  (process-knowledge topology checks + dwell-cohort statistics + ts
  ordering) finds exactly one real anomaly in the fixture —
  TOTE-00419's 45-min cold-store dwell, 3.2× the cohort median; every
  finding, answer and recommendation cites the events it derives
  from, unknowns get an explicit "no evidence in the log", and
  recommendations are ADVISORY — human approves, nothing is executed

## Out of scope (later steps)

- vision-derived unit ids, detection overlays (P1′) — DTS slot 1
  perception; hybrid-model input for the anomaly layer [13]
- a real ERP poller (DB view / API) — the connector seam is proven
  with file drop + SQLite; a poller is one more connector, the
  adapter untouched
- P4 refinements deferred: bigram sequence-novelty detection (needs
  production volume — at fixture scale every bigram is novel), the LLM
  intent seam (the template parser is the interface; an LLM plugs in
  later, no network), closed-loop control (explicitly out — advisory
  only, human approves), stage-span instrumentation for finer dwell
  attribution

See `MISSION.md` for the plan, verified numbers and success criteria.
