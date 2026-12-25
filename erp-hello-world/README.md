# ERP Hello World (P1–P3)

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

## Quick start

```bash
uv sync

uv run erp-fake       # 1. write the simulated ERP export (run/erp-export.txt)
uv run erp-adapter    # 2. normalize -> canonical log (run/events.jsonl)
uv run erp-hello-world          # 3. replay into the Rerun viewer
uv run erp-hello-world --save run/erp.rrd   # …or record only

uv run pytest         # 42 tests

# P2.5 — alternate source + fast start
uv run erp-fake --target sqlite   # populate run/erp.db (SQLite stand-in)
uv run erp-adapter --source sqlite --cursor run/cursor-sqlite.json
uv run erp-snapshot               # run/snapshot.json (state + last ts)
uv run erp-hello-world --from-snapshot   # start at current state, replay only the tail
```

The adapter is idempotent: re-running it against an unchanged source
adds nothing (kind-aware cursor in `run/cursor.json` — byte offset for
file drops, rowid for SQLite; a kind mismatch refuses with the `--fresh`
hint, and legacy `{"offset"}` cursors migrate). Replaced the export
file? `uv run erp-adapter --fresh`.

![ERP Hello World](./assets/erp-hello-world_01.jpg)

![ERP Hello World](./assets/erp-hello-world_02.jpg)

![P2 gate — three totes mid-seam at 09:12:15](./assets/erp-hello-world_03.jpg)

![P2 gate — ERP panels still populated after the motion change](./assets/erp-hello-world_04.jpg)

![P2.5 gate — snapshot-started viewer at 11:20](./assets/erp-hello-world_05.jpg)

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
  `rr.log` call, `static=True` (topology is structure, not data)

## Out of scope (later steps)

- vision-derived unit ids, detection overlays (P1′) — DTS slot 1
  perception; hybrid-model input for the anomaly layer [13]
- a real ERP poller (DB view / API) — the connector seam is proven
  with file drop + SQLite; a poller is one more connector, the
  adapter untouched
- P4 AI layer (goals from the DigiTwin digests): unsupervised anomaly
  detection on the event stream (food-plant precedent [04]),
  RAG-grounded "ask the factory" queries with event citations
  [09] §6.1, synthetic scenarios from the Blender scene (DT as data
  factory) [02], human-governed agentic recommendations [17], [24]

See `MISSION.md` for the plan, verified numbers and success criteria.