# MISSION — erp-hello-world (P1)

**Goal:** prove the ERP → canonical events → Rerun loop in isolation:
a simulated export drop, a normalizing adapter with an idempotent
cursor, and a viewer that replays the log as orders, moving totes and
throughput on one `shift` timeline — over the P0 Blender mesh when
available.

### Twin identity & goals (source-grounded)

Terminology from the DigiTwin corpus (`~/Downloads/DigiTwin`, digests
in `~/Downloads/DigiTwin/digests/` + the `creating-a-digital-twin`
skill; `[NN]` = source number):

- This repo builds the **P2V (physical-to-virtual) pipeline** +
  analytics layer of a **process twin** [23]. The system it produces is
  a **digital shadow** (Kritzinger ladder): automated P2V, no V2P by
  design.
- **Read-only is the security stance**: *the twin is a projection, not
  a control plane* — removes the manipulated-twin→physical-harm class;
  residual risk is event-stream integrity (signed/auditable events)
  [25], [12].
- The canonical JSONL + entity map is the **data contract** — the de
  facto interop standard (no universal DT standard or DT data model
  exists; OPC UA/MQTT at instrumentation, OpenUSD for scene
  interchange) [02], [17], [09] §8.5.
- Current maturity rung: **live-data twin**; horizon: **predictive
  twin** / AI-native factory (passive → intelligent → agentic) [17]:
  unsupervised anomaly detection on the event stream [04],
  RAG-grounded "ask the factory" with event citations [09] §6.1,
  synthetic scenarios from the Blender scene (DT as data factory) [02],
  human-governed agentic recommendations [09] §6.2, [17], [24].
- Goal discipline (Willcox): **data + models = value** — start small,
  prove value, scale big [06]. Every visual obeys the motion-honesty
  rule: values come only from state, nothing fabricated.

## Contracts

### Raw ERP export (`run/erp-export.txt`) — the seam

Pipe-delimited, one record per line, deliberately NOT the canonical
schema:

```
ts|TYPE|id|key=value...
```

Types: `ORDER`, `INTAKE`, `STAGE_IN`, `STAGE_OUT`, `PACKED`,
`SHIPPED`, `ALARM`. Positional id = order id for ORDER/SHIPPED,
unit id otherwise; `order=` kv links units to orders. `fake_erp.py`
is the placeholder for a real ERP poller (DB view / API / file drop);
swapping it must not touch the adapter.

### Canonical event log (`run/events.jsonl`) — append-only JSONL

The small vocabulary from `references/erp-events.md`:
`order.received`, `material.intake`, `unit.stage.enter`,
`unit.stage.exit`, `order.packed`, `order.shipped`, `alert.raised`.
Fields: `ts` (UTC ISO-8601), `event`, `unit_id`/`order_id`, `zone`,
`station`, `sku`, `meta`.

Rules enforced by the adapter:

- **Idempotent replay** — byte-offset cursor (`run/cursor.json`);
  re-running against an unchanged export adds nothing. Export file
  replaced by a shorter one → refuse with a `--fresh` hint (never
  silently duplicate).
- **Nothing dropped silently** — unknown type or malformed line →
  `alert.raised` with `meta.reason` + `meta.raw`.
- **ERP is the system of record** — the twin is a read-only
  projection; no write-back anywhere in this repo.

### Rerun entity map (viewer)

```
world/                    static: Z-up frame + Blender mesh (P0)
  conveyors/<conv_id>     LineStrips3D: the 4 seam centerlines (P2)
  floor/units             Points3D: every tote in flight (one entity,
                          re-logged per event; empty set = shipped totes
                          disappear — no Clear() needed)
erp/orders                TextDocument markdown, full refresh per event
erp/alerts                TextDocument markdown (adapter alerts + ALARM)
erp/throughput/<zone>     Scalars per stage.exit
erp/wip/<zone>            Scalars, units currently parked per zone
erp/wip_bars              BarChart: current WIP per zone, ZONES order (P3)
erp/flow                  GraphNodes+GraphEdges: flow data contract (P3)
erp/flow_3d               static 3D projection of `flow` — Flow panel (P3)
erp/anomalies             TextDocument: anomaly-scan findings (P4,
                          derived sidecar — never merged into the log)
erp/recommendations       TextDocument: ADVISORY recommendations (P4)
```

All operational entities on the `shift` timeline. Zone anchors come
from `zones.py` — same layout as the Blender scene, units park
opposite the machine (opaque-box pitfall) with deterministic jitter.

## Commands

```bash
uv sync
uv run erp-fake                              # write the export
uv run erp-adapter [--fresh]                 # normalize -> events.jsonl
uv run erp-hello-world                       # viewer
uv run erp-hello-world --save run/erp.rrd    # record only
uv run rerun run/erp.rrd                     # replay
uv run pytest
```

## Verified 2026-12-24

- `erp-fake` writes 22 raw lines; `erp-adapter` → 22 canonical events:
  19 operational + 3 `alert.raised` (1 ALARM, 1 unknown type,
  1 malformed; both bad lines keep `meta.raw`).
- Idempotent: second adapter run adds 0 (byte-offset cursor);
  shrunken export refuses with the `--fresh` hint (test-covered).
- `uv run pytest`: **14 passed**.
- Headless record `run/erp.rrd` (loads P0 `mesh.npz` as floor):
  orders=2, units_in_flight=1 (TOTE-00419 at process — end of shift),
  throughput={cold_store: 3, process: 2};
  `rerun rrd verify` → *1 file verified without error.*
- Projection matches the scenario: SO-88123 shipped (both totes gone
  from the floor), SO-88124 in production.

## Success criteria

- [x] `erp-fake` + `erp-adapter` produce a canonical log for the full
      scenario: all 22 lines accounted for — 19 operational events +
      3 alerts (1 ALARM, 1 unknown type, 1 malformed)
- [x] adapter is idempotent (second run adds 0) and refuses a shrunken
      export
- [x] `uv run pytest` green
- [x] viewer records `run/erp.rrd`, `rerun rrd verify` passes
- [x] Mike's screenshot — Floor tab: totes on the Blender floor, orders
      table, alerts table populated (vision-verified, 2026-12-24 17:24 shot)
- [x] Mike's screenshot — ERP tab: throughput + WIP plots populated
      (2026-12-24 18:00 shot; vision gate plus a series-level dump
      from events.jsonl: cold_store 1→2→3, process 1→2, WIP plateaus
      rise/fall to 0, process ends at 1)

## P2 — motion interpolation + connector seams

Scope: totes move between zone anchors instead of teleporting; conveyor
seams drawn as the paths they travel. Built inside erp-hello-world —
same twin, same rrd, same Blender floor. Real ERP connectors +
fast-start snapshots and the BarChart/flow views stay out of P2 (P2.5/P3).

- [x] `motion.py`: position(t) per unit — dwell at the zone anchor
      between events, linear interpolation along the seam path in
      transit; derived only from canonical ERP events, no fabricated
      motion data
- [x] Connector seams: `world/conveyors/<conv_id>` LineStrips3D
      centerlines joining the zone anchors (receiving → cold_store →
      process → pack → ship); unit paths follow them
- [x] Viewer logs interpolated positions on the `shift` timeline
      (sampled between events, not just at them); shipped units leave
      the floor, parked units stay at their last anchor
- [x] `uv run pytest` green — interpolation math: exact anchor
      positions at event times, midpoint in transit, monotonic
      progress, dwell + shipped behavior covered (26/26, ten of them
      new motion tests)
- [x] `run/erp.rrd` re-recorded, `rerun rrd verify` passes
- [x] Mike's screenshot: totes visibly on the seams mid-path, panels
      still populated — vision-verified against explicit criteria

Verification (2026-12-24 18:31 shot, `assets/erp-hello-world_03.jpg`):
Floor tab, cursor 09:12:15 — all four seam centerlines visible, three
tote dots strung along the receiving→cold_store seam at ~47% / ~17% /
~7% progress, matching the `motion.position_at` dump at 09:12 (00417
mid-seam, 00418/00419 clustered at the receiving end); orders table
populated (SO-88123, SO-88124 in production); no glitches. A zoomed
crop confirms three dots on the seam and that the pale boxes "on pads"
in the full frame are machine primitives, not totes. Mike confirmed
live: totes "are moving when running through the timeline". ERP panels
stay populated after the motion change (`assets/erp-hello-world_04.jpg`:
WIP five-zone legend, cursor 10:53, throughput flat at 3).

## P2.5 — real source + fast start (committed gate: 2026-12-24, pre-code)

Scope: prove the source seam — `fake_erp.py` is a stand-in for a real
ERP poller (DB view / API / file drop); swapping the source must not
touch the adapter — with a second source technology, fix the alert
fallback ts running backwards, and add a fast-start snapshot so the
viewer shows current state without replaying the whole shift.
BarChart/flow stays P3.

- [x] `connectors.py`: `FileDropConnector` (byte-offset cursor, today's
      behavior verbatim) + `SqliteDbConnector` (rowid cursor over an
      `erp_raw` stand-in table) behind one seam; the adapter core takes
      a connector, not a path — normalization logic untouched
- [x] `erp-fake --target sqlite` populates the DB stand-in
      (`run/erp.db`); `erp-adapter --source sqlite` produces the
      canonical log from it
- [x] equivalence: same scenario via file vs sqlite → identical
      canonical events (test)
- [x] idempotency + replacement guards on both connectors; the cursor
      records its kind and a kind mismatch refuses with the `--fresh`
      hint; legacy P1 `{"offset"}` cursors migrate (tests)
- [x] ts fix: the alert-fallback ts rides the last *emitted* ts, not the
      last successful one — the full-scenario canonical log is
      non-decreasing (the 11:05 fallback after the 11:20 FOO alert is
      the bug); regression test
- [x] `erp-snapshot`: State projection + consumed line count + last ts
      → `run/snapshot.json`; `erp-hello-world --from-snapshot` restores
      the state, logs it at the snapshot ts, replays only the tail;
      restored state == full-replay state at the same ts (test); motion
      paths are still built from the FULL history; the timeline starts
      at the snapshot ts — scrubbing before it shows nothing
      (documented limit)
- [x] `uv run pytest` green; full `run/erp.rrd` re-recorded (the
      malformed alert now sits at 11:20) + `rerun rrd verify` clean
- [x] Mike's gate: the snapshot-started viewer shows current state
      immediately — TOTE-00419 at process, SO-88123 shipped, 3 alerts,
      throughput 3/2 — and its `[view]` summary equals the full
      replay's

Verification (2026-12-24, gate shot `assets/erp-hello-world_05.jpg` +
terminal): automated — 36/36 pytest; file-drop vs sqlite canonical logs
byte-identical; sqlite re-run added 0 (rowid idempotency); the kind
guard refused the sqlite source against the file cursor (exit 1,
`--fresh` hint); legacy `{"offset"}` migrated to `{"kind": "file_drop",
"position": 1523}`; the malformed fallback alert rides 11:20 (log
monotonic, 3 `alert.raised`); the snapshot-start `[view]` summary is
identical to the full replay (`orders=2 units_in_flight=1 alerts=3
throughput={'cold_store': 3, 'process': 2}`); both `.rrd`s pass
`rerun rrd verify`. Visual — snapshot-started viewer, playhead 11:20:
SO-88123 shipped (2/2, due 2026-12-25), SO-88124 in production; all
three alerts listed (09:50 excursion 6.2 vs 4.0, 11:20 unknown type,
11:20 malformed — the ts fix visible); throughput entities present in
the stream tree; the single floor tote (TOTE-00419, process anchor
4.60/0.57/0.65 per the motion dump) renders as the small orange dot
half-hidden behind the process equipment cube — confirmed at pixel
level (a semicircular arc of the exact tote hue at the cube's left
edge, full-res crop).

## P3 — BarChart WIP + flow graph (committed gate: 2026-12-24, pre-code)

Scope: visualize what `state.py` already counts — no new ERP data, no
new deps. API facts confirmed against the installed 0.47 BEFORE this
gate: `rr.BarChart(values, *, color, abscissa, widths)` — NO per-bar
label field; `rr.GraphNodes(node_ids, *, positions, colors, labels,
show_labels, radii)`; `rr.GraphEdges(edges, *, graph_type)`;
`rrb.BarChartView` + `rrb.GraphView` both present (GraphView exposes
force-layout params — only tune them if the fixed positions drift).

- [x] **Flow topology** at `erp/flow` (the map's reserved path, recipe
      6): 5 zone nodes — `node_ids` in ZONES order, `positions` =
      floor-plan (x, depth) from ZONES, `labels` = zone ids with
      `show_labels=True`, `colors` = zone_rgb; one directed edge per
      `motion.SEAMS` (receiving→cold_store→process→pack→ship); nodes
      + edges in ONE `rr.log` call; `static=True` (topology is
      structure, not operational data — it must not scrub)
- [x] **WIP bar chart** at `erp/wip_bars`: one `rr.BarChart` per event
      tick (same always-log-all-zones discipline as the `erp/wip`
      scalars), `values = state.wip()` in ZONES order. 0.47 BarChart
      has no per-bar labels (verified above), so bar ORDER is the
      identity — receiving, cold_store, process, pack, ship — and
      that order goes in the view name. Values come ONLY from
      `state.wip()`; no fabricated counts (the motion-honesty rule
      extends to every P3 visual)
- [x] **ERP tab = 2×2**: top row Throughput + WIP (time series);
      bottom row WIP (bars) + Flow. Containers named (blank-tab
      pitfall), Floor tab unchanged, `send_blueprint` still
      force-applied
- [x] **Snapshot fast-start**: `_log_restored_state` logs the BarChart
      at the snapshot ts (the flow graph is static — logged once in
      `main()`); `--from-snapshot` shows current bars + flow
- [x] **Map extension**: `erp/wip_bars` added to the entity map in
      the creating-a-digital-twin skill's `references/rerun-viewer.md`
      (never improvise paths mid-project); `erp/stages/<unit_id>`
      stays unused
- [x] **Tests**: flow components = 5 nodes / 4 directed edges matching
      `motion.SEAMS` (build+assert via extracted helpers, no mocks);
      bar values == `state.wip()` in ZONES order at every event of
      the fixture log; existing suite (36) green; no new deps
- [x] **Live proof**: full re-record + `rerun rrd verify` clean;
      `[view]` summary UNCHANGED (P3 adds views, not state);
      snapshot-start summary == full replay summary
- [x] Mike's visual gate: ERP tab 2×2 renders — Flow shows the 5
      labeled zone nodes at floor-plan positions joined by the 4
      directed seams; at 11:20 the bars show process = 1 (TOTE-00419
      parked), every other zone 0. Screenshot to `assets/` (Mike's
      workflow — his files are never regenerated or renamed by me).
      **Closed 2026-12-25**: `assets/erp-hello-world_07.jpg` (Mike's
      corrected version) — all 5 nodes labeled + the 4 seams in the
      3D Flow panel, bars `[0, 0, 1, 0, 0]` at 11:20; `_06.jpg`
      (Floor tab: 2×2 blueprint tree + `erp/flow`/`erp/wip_bars`
      arrival) committed alongside

### Verification (2026-12-24, code commit f7ee0dc)

- **Flow**: `flow_components()` extracted — 5 nodes in ZONES order at
  floor-plan positions, zone-colored; 4 directed edges == `motion.SEAMS`.
  One `rr.log` call (nodes + edges as positional varargs — the tuple
  form raises `AttributeError` in 0.47), `static=True`. Recorded rrd
  confirms: `/erp/flow` = 1 row carrying `GraphNodes:*` + `GraphEdges:*`
  columns together.
- **Bars**: `wip_bar_values()` = `state.wip()` in ZONES order, nothing
  else; logged per event AND in `_log_restored_state` at the snapshot
  ts; zone-colored like the unit dots. Recorded rrd: `/erp/wip_bars`
  = 22 rows (one per event) with `BarChart:values` + `BarChart:color`.
- **Blueprint**: ERP tab = `Vertical(Horizontal(Throughput, WIP),
  Horizontal(WIP bars, Flow))`, all containers named; Floor tab and
  force-applied `send_blueprint` untouched. Bar order lives in the
  view name ("WIP (receiving→cold_store→process→pack→ship)") because
  0.47 BarChart has no per-bar label field.
- **Tests**: 42/42 (36 existing + 6 new in `tests/test_p3.py`), no new
  deps. Topology asserted via the extracted helper (no mocks); replay
  test decodes every captured `BarChart` through
  `as_component_batches()` and compares against `state.wip()` at each
  of the 22 fixture events; snapshot test pins the fast-start bars to
  `[0, 0, 1, 0, 0]` at 11:20 — the same state Mike's screenshot must
  show (process = 1, TOTE-00419 parked).
- **Live proof**: full re-record + snapshot-start both `rerun rrd
  verify` clean ("1 file verified without error"); `[view]` summary
  identical to P2.5 (`orders=2 units_in_flight=1 alerts=3
  throughput={'cold_store': 3, 'process': 2}`) and equal between full
  replay and snapshot start (tail = 0 events).
- **Skill map**: `references/rerun-viewer.md` — `erp/wip_bars` +
  `erp/wip/<zone_id>` added to the entity map (`erp/stages/<unit_id>`
  marked UNUSED); recipe 6 rewritten to the verified single-call
  pattern; new recipe 6b (BarChart); verification facts added (no
  per-bar labels, tuple-payload `AttributeError`, `$origin/**` includes
  the origin entity, `as_component_batches()` test-decoding technique).
- **Closed 2026-12-25**: Mike's visual gate passed — `_07.jpg`
  (corrected version) shows the 3D Flow panel rendering all 5
  labeled zone nodes + the 4 seams, bars `[0, 0, 1, 0, 0]` at 11:20.
  **P3 done** — all 8 criteria have evidence.

### P3 rendering fix (2026-12-25, Flow panel)

Mike's screenshot (and every headless repro) showed the Flow panel
collapsed to a single "ship" dot. Root cause isolated by a probe
battery (scratch: `graph_probe{2,3,4a,4b,5}.py` + screenshots):

- **0.47 viewer bug, named-timeline triggered**: a static GraphView
  carrying recorded `positions` collapses to the last node whenever
  ANY named timeline exists in the recording — even entities logged
  before any `set_time` call, even timelines never written to (v4a P1
  control, v5 S5). Not shift-specific, not order-specific, not
  payload-shape-specific (v5 S1–S6 all collapse). Clean recordings
  render the exact same data perfectly (v3 `h_pos`); recorded
  positions ARE honored when resolution succeeds (v4b p6 far-edge).
- **Force layout is immune** (v5 S2: 5 nodes + labels + edges under a
  named timeline) — but it abandons floor-plan positions, which this
  gate requires, so it is not the fix.
- **Fix — render the topology through a 3D projection.** `erp/flow`
  (GraphNodes + GraphEdges, ONE call, `static=True`) is UNCHANGED: it
  stays the data contract and the test target. New static `erp/flow_3d`
  renders what the eye sees: `nodes` = 5 zone-colored `Points3D` at
  (plan x, plan y, UNIT_Z) with zone-id labels (`show_labels=True`),
  `seams` = 4 `Arrows3D` along `motion.SEAMS` (neutral gray, like the
  conveyor lines). The Flow panel is
  `Spatial3DView(origin="erp/flow_3d")`. Static 3D renders fine under
  any timeline — the Floor tab (mesh + conveyors) is the in-product
  proof. If a future Rerun fixes the GraphView resolution, the panel
  can flip back to `GraphView(origin="erp/flow")` with no data change.
- **Bar color correction**: the 0.47 BarChart visualizer resolves
  `BarChart:color` via `get_mono_with_fallback` — mono, not per-bar.
  The logged per-zone color list renders as its first entry (receiving
  steel blue) on every bar; values are unaffected and correct. The
  gate criterion is values-only; per-bar coloring would need one
  BarChart entity per zone — later step, out of scope here.
- **Verification**: 44/44 tests (2 new: `flow_3d_components()`
  projection; static labeled nodes/seams capture-decode); full
  re-record + `rerun rrd verify` clean; `[view]` summary UNCHANGED;
  headless screenshot (ERP tab forced in a scratch recording) shows
  the Flow panel rendering 5 labeled zone nodes at floor-plan
  positions joined by the 4 seams under the "shift" timeline. Empty
  WIP bars at the 09:00 cursor are expected — all WIP is 0 at shift
  start; the gate reads at 11:20.

## P4 — AI layer (committed gate: 2026-12-25, pre-code)

Scope = the root README's AI-native ladder items 1, 2, 3, 6 (ladder 4
is P1′ vision; 5 deferred). Grounding rule, extending motion honesty
to the AI layer: **every finding, answer and recommendation cites the
events it derives from — the twin never states what the log does not
support** ([09] §6.1.1 RAG grounding; accountability [09] 368). No
new dependencies (stdlib only); no network (an LLM is a later
plug-in seam, not a dependency).

- [x] **Anomaly scan** (`anomaly.py`): over the canonical log —
  process-knowledge checks (zone jump vs `motion.SEAMS` adjacency;
  exit at a zone the unit never entered) + data checks (dwell beyond
  k× the per-zone cohort median — k = 3, floor 20 min, BOTH
  required; per-unit ts regression). Findings carry
  kind/severity/ts/unit/zone/detail + the evidence events. Written
  to the derived sidecar `run/anomalies.jsonl`; the canonical log is
  never mutated (hash-invariant test). Bigram sequence novelty
  DEFERRED: at 22 events every bigram is novel — it would fire on
  everything ([06] outlier gap applies to production logs with
  volume, not to fixtures).
- [x] **Data factory** (`scenarios.py`): seeded synthetic canonical
  streams from ZONES+SEAMS ([02] DT as data factory); injectable
  anomalies (dwell jam, misroute, phantom exit, ts regression);
  closed-loop test — every injected kind is caught, a clean stream
  yields zero findings. Same seed ⇒ identical stream.
- [x] **Grounded ask-the-factory** (`ask.py`, `erp-ask` CLI): typed
  queries — where / status / alerts / wip / anomalies / dwell; every
  claim carries citations (ts + event); unknown unit ⇒ explicit
  "no evidence in the log", never speculation. Grounding test: every
  citation in every answer resolves to a real log event. LLM intent
  parsing = the later seam (interface first, like the P2.5
  connector).
- [x] **Advisory recommendations** (`advise.py`, `erp-recommend`
  CLI): findings + state → recommendations with rationale +
  citations, every one marked ADVISORY — recommend / explain / human
  approves ([09] §6.2.2 intermediate autonomy); never executed, no
  write-back anywhere (read-only stance intact).
- [x] **Viewer**: `erp/anomalies` + `erp/recommendations`
  TextDocuments + Findings/Advice panels (entity map patched FIRST —
  skill rule); the scan runs after replay, on the full log;
  re-record + `rrd verify` clean; `[view]` summary unchanged;
  headless screenshot self-verified (vision) before any ask-for-shot.
- [x] **Tests**: build+assert via extracted helpers, no mocks; full
  suite green; read-only invariant (the scan leaves the canonical log
  byte-identical).
- [x] **Docs**: README P4 section mapped to the ladder items; MISSION
  verification log; skill entity map + any new pitfall recorded.

Expected on the real fixture: exactly 1 finding — TOTE-00419 dwelled
45 min at cold_store (3.2× the 14-min cohort median, above the
20-min floor); everything else clean. That finding is the demo:
cited, advisory, and it feeds the recommendation ("inspect the
cold-store chain for SO-88124"). The parked-at-process tote is NOT
flagged: it entered process at 11:05 — a 15-min in-progress dwell is
normal, and censoring it at log end would manufacture an anomaly
(motion honesty applies to the detector, too).

### Verification (2026-12-25, code commit c4aa35a)

- Tests: **85/85 green** (44 baseline + 41 P4); build+assert via
  extracted helpers, no mocks; read-only invariant: scan + sidecar
  leave the canonical log byte-identical.
- Fixture scan: **exactly 1 finding** — TOTE-00419 `dwell_outlier` @
  cold_store, 45 min vs 14-min cohort median (3.2×, above the 20-min
  floor); the in-progress 15-min process dwell correctly NOT flagged
  (censoring it at log end would manufacture an anomaly).
- Closed loop (seed 7): clean stream → 0 findings; each injection
  caught by its detector (dwell_jam → dwell_outlier, misroute →
  zone_jump, phantom_exit → exit_unknown, ts_regression →
  ts_regression); all four together → all four kinds; same seed ⇒
  byte-identical stream.
- Grounded ask: 11 questions parametrized — every citation in every
  answer resolves to a real log event; unknown unit/order ⇒ "no
  evidence in the log" with zero citations; CLI output prints the
  citations (ts + event + ref).
- Recommendations: 1 ADVISORY recommendation from the fixture finding,
  evidence resolves to real events (enter 10:15 → exit 11:00);
  markdown marks every line ADVISORY, "never executed".
- Viewer: re-recorded `run/erp.rrd` — `rrd verify`: 1 file verified
  without error; `[view]` summary unchanged (orders=2,
  units_in_flight=1, alerts=3, throughput cold_store=3 process=2);
  headless screenshot self-verified (vision): Findings panel shows
  the dwell_outlier table row, Advice panel shows the ADVISORY
  recommendation, STREAMS lists `erp/anomalies` + `erp/recommendations`.
  Static documents render at cursor 09:00:42 although the finding ts
  is 11:00 — the whole-log scan is timeline-independent, as designed.
- Sidecar: `run/anomalies.jsonl` — 1 finding with full evidence
  events; canonical log untouched.
- Official shot: `assets/erp-hello-world_08.jpg` (Mike, Floor tab @
  11:20) — Findings + Advice panels verified by vision: the
  dwell_outlier row and the ADVISORY recommendation with evidence
  line render beside Orders/Alerts; STREAMS lists `erp/anomalies` +
  `erp/recommendations`. P4 closed.

## Out of scope (later steps)

- vision unit ids / detection overlays (P1') — DTS slot 1 perception;
  hybrid-model input for the anomaly layer [13]
- edge weights / flow counts on the seams (`rr.GraphEdgeWeights` —
  0.47 signature unverified per the skill map), `erp/stages/<unit_id>`
  stage spans, animated/interactive flow
- AI-layer refinements deferred from P4: sequence-novelty detection
  (needs event volume), stage-span instrumentation for unobserved
  transit time, LLM intent seam for ask-the-factory (the interface
  is built; the model plugs in later), closed-loop control (explicitly
  out — advisory only [09] §6.2)