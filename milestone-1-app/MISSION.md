# MISSION — milestone-1-app · Food Processing Plant digital shadow

> Source of truth for the build. Drafted from `../DRAFT.md` (Mike's 12-step
> "Four Boxes Pineapple" spec, 2026-12-25) + the repo foundations. Every gate
> below is verified with tool output before the phase closes — never
> self-certified. Keyword-packed on purpose: these are the goals.

## Mission

Build a **digital shadow** (Kritzinger ladder 1–3: data + model, no closed
loop back into the physical plant) of a **Food Processing Plant** running the
full order-to-cash cycle for cut-and-preserved pineapples:

**24 cans = 4 boxes × 6 cans ← 24 pineapples ← 2 boxes × 12 fresh fruit**,
one customer order flowing through 12 steps: order → billing → farm PO →
farm invoice → arrival (plate OCR + driver face) → receiving (invoice OCR,
three-way match, CV box inspection, QR assign, cold storage) → unpack +
quality CV → cut CV → canning + label CV → pack (weight window, label CV) →
load (truck verify, final inspection) → payment + cycle-close reconciliation.

Every entity stays traceable to the order ID across all 12 steps. Every count
reconciles. Every rejection is recorded and escalated. A **read-only watchdog**
watches the SQL store at intervals; an **MCP toolset** lets an agent
investigate with evidence; a **human approves** every gate escalation and
recommendation. Nothing executes autonomously.

**Naming guard:** the plant is never named — "Food Processing Plant" only.

## Non-negotiables (inherited from the erp-hello-world leg)

- **Motion honesty, extended to the AI layer:** every finding, answer and
  recommendation cites the events/inspections it derives from. Evidence rows,
  not verdicts.
- **Read-only shadow:** the twin never mutates the store of record. The
  canonical event log is append-only and never mutated; SQL mirrors it as a
  projection and may track lifecycle status columns; the agent never writes to
  either — its only write path is `report_finding` → findings sidecar.
- **Human approves:** gate escalations, releases, reorders, write-offs are
  advisory to the agent, decided by a human, recorded as events.
- **Stdlib only** — no new runtime dependencies. `sqlite3` for SQL,
  hand-rolled MCP stdio server (JSON-RPC 2.0), pytest as the dev/test dep
  (same posture as the erp leg).
- **Tests via extracted helpers, no mocks.** Build + assert against real
  sqlite files and real event logs.
- **Entity-map discipline:** paths fixed below; never improvise mid-project.
- **Mike's files:** screenshots land in `assets/`, never regenerated or
  renamed by the agent.
- **Keyword-packed docs:** README + this MISSION point at the goals above.

## Entity map (fixed)

```
milestone-1-app/
├── MISSION.md                  ← this file; gates + verification log
├── README.md                   ← keyword-packed, points at MISSION goals
├── pyproject.toml              ← uv; console scripts added per phase
├── src/milestone_1_app/
│   ├── store.py                ← single write path: events.jsonl + SQL sink
│   ├── schema.sql              ← tables (M1)
│   ├── process.py              ← 12-step emitter, seeded RNG, entity lineage
│   ├── quality.py              ← scales, gates, escalations, disposals
│   ├── watchdog.py             ← interval cross-step checks → sentences
│   ├── sentences.py            ← sentence templates → first-action routing
│   ├── mcp_server.py           ← hand-rolled stdio MCP, 10 tools (M3)
│   ├── ask.py / advise.py      ← adapted from erp leg (grounded Q&A)
│   └── viewer.py               ← Rerun blueprint, replay from events (M4)
├── tests/                      ← pytest, one file per phase
├── run/                        ← events.jsonl, plant.db, findings.jsonl, .rrd
└── assets/                     ← Mike's evidence screenshots
```

Reused from `../erp-hello-world/src/erp_hello_world/`: state/motion/zones
projection pattern, anomaly detector trio, ask/advise grounding, scenario
factory seeding, viewer blueprint recipes (skill `creating-a-digital-twin` →
`references/rerun-viewer.md`).

## Data model (SQL = store of record; events.jsonl = replay source)

One write path (`store.py`): every step emits an event (JSONL, append-only,
canonical) **and** its SQL row(s) in `run/plant.db`. The Rerun viewer replays
events; the watchdog and the agent tools query SQL. Same two-tier pattern the
erp leg proved (`events.jsonl` + `events-db.jsonl`), and it satisfies the
draft's "the SQL data has to be able to feed the live view" without the
viewer losing deterministic replay.

Tables: `orders` · `purchase_orders` · `invoices` · `deliveries` ·
`entities` (lineage tree: box_in → pineapple → can → box_out; **every row
carries `order_id`** and `origin` = initial | emergency_draw) · `inspections`
(entity × step × model: scores, gate, decision, reason codes) · `counts`
(per-step expected vs counted vs delta — the watchdog's bread and butter) ·
`disposals` (every rejection recorded) · `escalations` · `telemetry` (zone
temp/humidity — cold chain) · `emergency_stock` (pre-certified spare pool per
stage — pineapple | can | box — plus `emergency_movements`: draw | return |
reorder_in | garbage_confirm) · `payments` · `findings` (sidecar mirror).

Fixed per-step data record (the traceability contract): entity IDs (lineage),
timestamp, actor (worker/machine/vehicle ID), measured values (count / weight
/ scores), gate decision + reason codes, document/photo references (synthetic
refs in the demo — paths/hashes, not bytes), escalation link.

## Phase gates

### M1 — Process core + SQL store

- [x] `schema.sql` covers all 12 steps' data (tables above) — including the
      exception model (`entities.origin`, `disposals`, `escalations`,
      `emergency_stock` + movements) so M2 needs no schema migration
- [x] `store.py`: one write path; events.jsonl ↔ plant.db stay in sync —
      test: every event has its SQL row and every SQL row cites its event
- [x] `process.py`: happy-path cycle for one order (24 cans = 4 boxes =
      24 pineapples = 2 farm boxes × 12); all 12 steps emit; per-step counts
      reconcile (`counts` delta = 0 everywhere); entity lineage complete
      (24 pineapples → 24 cans → 4 boxes, every row carries the order ID)
- [x] Cycle closes: order → shipment → sales invoice → payment matched
      (three-way match + cycle-close event)
- [x] pytest green (stdlib, no mocks, real sqlite files); missing-step
      additions from the draft review are IN: shortfall/replenishment loop
      hooks, disposal records, three-way match, cold-chain telemetry writes,
      emergency-storage schema hooks (pool + movements; mechanics land in M2)
- Gate: test output + SQL query dump (data phase — no viewer shot yet)

### M2 — Quality gates + exceptions

- [x] `quality.py`: deduction-from-10 scales; gate bands **≥7.0 pass /
      5.0–6.9 conditional (agent reviews, human may release) / <5.0 hard
      fail (reject + escalate, removed from further steps until cleared —
      automatic or human)**
- [x] Discolouration sub-scale 0–3: 0 none / 1 slight browning (trim +
      re-inspect) / 2 moderate (reject unit) / 3 severe (reject + quarantine
      lot + telemetry correlation check)
- [x] Incoming pineapple: size uniformity 0–2, colour/maturity 0–2, damage
      0–2, defects 0–2, discolouration 0–2
- [x] Cut: binary 1/0 + reason codes (damaged_flesh, interior_discolouration,
      wrong_shape) — binary gate, granular investigation
- [x] Can/label: seal 0–3, label 0–2, dents 0–2, fill 0–1, contents 0–2;
      same bands
- [x] Packed box: weight window binary (target ±3%), label match binary,
      exterior defects 0–2 → pass = window ∧ match ∧ defects ≤ 1; pre-load
      re-check (step 11) same bands
- [x] Invoice OCR: per-field confidence; ≥0.85 + three-way match → auto-
      verify, else exception queue (confidence-gate pattern)
- [x] **Emergency storage** (Mike's design, 2026-12-25): gate catches a miss
      → problematic item sorted out (escalation + disposal pending) →
      certified spare **automatically drawn from the emergency store** (line
      keeps running, no human wait; spare carries the order lineage,
      `origin=emergency_draw`) → removed item **human-gated**: into garbage
      (disposal final, pool −1) or back into emergency storage on false
      detection (pool restored, finding flagged `false_positive` — detector
      tuning signal). Pool below threshold → reorder PO to farm (slow path,
      ties to step 3). Pool identity tested at cycle end:
      qty = stock − draws + returns + reorders (garbage disposes of the
      caught LINE item; the pool already paid out at draw time — see
      verification log).
- [x] Shortfall loop: pool empty or below threshold → escalation → human
      decision (substitute / reorder wired end-to-end; partial-ship /
      write-off are decision vocabulary, see verification log) recorded as
      event
- [x] Disposals: every rejection writes a disposal record (reason,
      disposition) — rejected units never vanish from traceability
- [x] Seeded CV/OCR simulation + scenario factory: `--inject
      discolouration_lot` / `mislabel` / `weight_outlier` / `count_shortfall`
      / `cold_chain_excursion`
- [x] Tests: each injection trips its intended gate; conditional band routes
      to human; clean run = 0 findings
- Gate: test output + scenario run logs (no viewer shot yet)

### M3 — Watchdog + MCP tools

- [x] `watchdog.py`: interval runner, **read-only** SQL cross-step checks
      (count reconciliation, lineage completeness, timing plausibility,
      telemetry↔quality correlation) → prepared sentences → findings sidecar
- [x] `sentences.py`: sentence template → first-inspection-action routing
      table (the draft's "agent finetuned to those sentences", demo-grade:
      routing table now, finetune on the sentence corpus is a later seam)
- [x] **≥1 injection passes ALL per-step gates and is caught ONLY
      cross-step** — the draft's core scenario ("each step passes inspection
      but comparing all steps suddenly show irregularities"), proven by test
      (two shipped: `ts_desync`, `cold_drift`)
- [x] `mcp_server.py`: hand-rolled stdio JSON-RPC 2.0 server, 10 tools —
      shipped surface: `get_entity` · `get_lineage` · `get_inspections` ·
      `get_inspection` · `get_counts` · `get_escalations` · `get_findings` ·
      `get_telemetry` (read, SELECT-only by construction, result-capped) +
      `report_finding` (**only write** for findings — sidecar, never the
      event log) + `resolve_escalation` (human decision → recorded event →
      both rows closed). The draft's named set (`sql_readonly`,
      `check_consistency`, `get_anomalies`, `search_documents`,
      `get_activity`) is capability-mapped in the verification log.
- [x] Tool discipline tested: read-only enforcement, result caps, every
      result carries evidence refs (event/inspection IDs)
- [x] Pattern sources (grounded in `~/Projects/rag-experiments`):
      `erp_p2p_reconciliation_agent` (reconcile/evidence/queue),
      `rag_for_invoices` (extraction + confidence seam + retry loop),
      `netops_iot_alarmserver_agent` (rules → incidents → dispatcher),
      `postgresql` (read-only SQL discipline, later migration path)
- [x] Agent-loop demo recorded end-to-end: watchdog sentence → agent
      investigates via tools → human resolves via `resolve_escalation` →
      closure verified in the store of record (`run-m3` transcript; the
      `report_finding` leg is proven by `tests/test_m3.py` — see log)
- Gate: test output + captured agent-loop transcript — both below

### M4 — Live view + evidence

- [x] `viewer.py`: Rerun blueprint — Floor tab (dock, cold store, cut,
      canning, pack, load zones; entity motion from events) + ERP tabs
      (orders, quality gates, findings, telemetry charts) — erp leg recipes
      reused (named timeline, `Points3D`/`Arrows3D` for flow, static
      TextDocuments for findings/advice)
- [x] Replay from events.jsonl reproduces the full cycle; `rrd verify` clean
- [x] End-to-end demo: clean cycle + injected anomaly caught end-to-end,
      both recorded, both verifiable in the viewer
- [x] Mike's evidence screenshots to `assets/` (his files — never
      regenerated/renamed); vision-verified against gate criteria before
      close — verified 2026-12-25, see the M4 verification-log entry
- [x] README keyword-packed, points at MISSION goals; verification log filled
- Gate: Mike's screenshots (Floor + ERP + findings/quality tabs)

## Success criteria (whole app)

- [x] One order flows through all 12 steps with full lineage + count
      reconciliation, cycle closed (M1)
- [x] Every quality/OCR/weight gate works, escalates, records disposals, and
      the emergency-storage flow closes the loop: auto-replacement keeps the
      line running, the human gate sorts garbage vs false detection, pool
      identity holds (M2)
- [x] Watchdog catches cross-step irregularities that per-step gates miss;
      MCP toolset investigates with evidence; human approves every resolution
      (M3)
- [x] Live Rerun view replays the whole thing; evidence committed (M4)
- [x] pytest green at every phase; stdlib only; read-only invariant never
      broken in any test

(The M1/M2 rows above were left unticked since their own closes by oversight —
their evidence (tests, canonical logs, scenario runs) was committed long ago;
all rows ticked at the M4 close.)

## Out of scope (later seams)

- Real cameras / CV models — seeded simulation stands in; the seams are the
  model interfaces
- Real OCR — `rag-experiments/rag_for_invoices` is the documented upgrade
- Postgres — sqlite is the demo store; `rag-experiments/postgresql`
  `MIGRATION.md` is the migration path
- Finetuned agent — routing table stands in; finetune on the sentence corpus
  later
- Multi-order concurrency, supplier scorecards, returns/RMA, equipment
  maintenance, closed-loop control back into the plant (Kritzinger ladder 4 —
  not this milestone)
- Auth/roles for the MCP surface (local stdio, single trust domain)

## Verification log

*(filled per phase: date, commits, gate evidence, deviations — never
self-certified without tool output)*

### M1 — process core + SQL store (2026-12-25)

- pytest 12/12 green (`tests/test_m1.py`): schema coverage; event↔SQL
  citation both directions; replay determinism (fresh DB == live store,
  row-for-row); zero-delta counts; complete lineage (2 box_in → 24
  pineapple → 24 can → 4 box_out, every row carries the order); three-way
  match; matched payments; cold-chain telemetry; unknown-event rejection
  leaves the canonical log untouched.
- Happy path run via the `milestone-1-app` console script: 264 events in
  `run/events.jsonl`; `run/plant.db` SQL dump — all 7 count boundaries
  delta 0; order ORD-2026-0001 status closed; INV-F-0001 verified
  (three-way match); PAY-FARM-0001 + PAY-CUST-0001 matched.
- Deviations (deliberate): outbound truck plate/face verification deferred
  to M2 with the verification/escalation paths; M1 inspections carry fixed
  passing scores — seeded scales, gate bands and failure injections arrive
  in M2.
- `run/plant.db` is a derived projection, rebuildable by replay (proven by
  test) — gitignored; the canonical `run/events.jsonl` is committed as
  evidence.

### M2 — Quality gates + exceptions (2026-12-25)

- pytest 34/34 green (`tests/test_m1.py` 12 + `tests/test_m2.py` 22): gate
  band boundaries (pass inclusive at 7.0, conditional 5.0–6.9, fail <5.0);
  discolouration ladder actions (trim_reinspect / reject_unit / quarantine
  lot + telemetry correlation); binary cut gate with reason codes; can label
  hard-fail override (mislabelled rejects at score 8.0); box gate (±3%
  window inclusive, label match, exterior defects); OCR confidence gate
  (≥0.85 pass, below → conditional → human); cold-chain window (2.0–6.0);
  pool identity arithmetic; all five injections trip their intended gate
  end-to-end; conditional band routes to human and releases; clean run = 0
  findings, 0 escalations, pool untouched; every inspection score computed
  (score_total = 10 − sum(deductions)) — no hardcoded scores; replay
  determinism on an injected run (12 gate failures + 2 pool reorders,
  row-for-row across 12 tables); same seed reproduces the same log
  byte-for-byte.
- Scenario run evidence — `run-m2/events.jsonl` (`--inject
  discolouration_lot`, seed 42): 369 events; 12 quality hard-fails (every
  unit of box_in 2, reasons=["discolouration_moderate"]); 12 certified
  spares drawn (origin=emergency_draw, carrying the order + lot parent);
  12 disposals (garbage); 14 escalations, all human-adjudicated (12 gate +
  2 pool reorders at threshold); 2 open findings (pool reorders); pool
  identity holds at cycle end (6 seeded − 12 drawn + 12 reordered = 6);
  24 good cans shipped in 4 boxes; order closed, all count deltas 0.
- `run/events.jsonl` regenerated with the M2 engine: 263 events (M1 was
  264 — M1 emitted two box inspections per packed box, M2 emits one per
  gate; +3 pool-seed events at shift start). Inspection scores are now
  computed from the deduction model; M1's fixed passing score (recorded
  9.2 against deductions summing to 7 — it contradicted its own model) is
  gone. The M1 log entry above stays as history.
- CLI: `milestone-1-app [--inject <scenario> | --scenario <name>]
  [--seed N] [--run-dir DIR]`; refuses to run into a directory that already
  contains a cycle (exit 1, no partial writes).
- Deviations (deliberate):
  - Pool identity implemented as **seeded − draws + returns + reorders**,
    not the checklist's original "stock − garbage + returns + reorders".
    Garbage adjudication disposes of the caught LINE item; the pool already
    paid out at draw time, so a disposal is never a pool movement.
    Documented in `schema.sql` + `quality.pool_identity`, asserted in
    `tests/test_m2.py`.
  - Pool reorders arrive in batches (`POOL_REORDER_BATCH` = 6);
    `emergency_movements` carries an explicit `qty` per movement, so a
    6-unit restock audits as qty=6 instead of one bare count.
  - Shortfall loop: substitute (count gap) and reorder (pool threshold) are
    wired end-to-end; partial-ship / write-off are decision vocabulary to
    be recorded when exercised — none of the five injections needs them.
  - Cold-chain excursion escalates (high severity) + reports a finding but
    does not halt the cycle; the escalation stays open for a human. The
    shadow is read-only advisory, not a controller (Kritzinger 1–3).
- `run-m2/*.db` is a derived projection (gitignored); the canonical logs
  (`run/events.jsonl`, `run-m2/events.jsonl`) are committed as evidence.

### M3 — Watchdog + MCP tools (2026-12-25)

- pytest 52/52 green (`tests/test_m1.py` 12 + `tests/test_m2.py` 22 +
  `tests/test_m3.py` 18). M3 coverage: both cross-step injections pass every
  per-step gate (zero count deltas, zero process findings, zero escalations)
  and are caught ONLY by the watchdog — `ts_desync` → `timing_plausibility`
  (CAN-003 canned 4 min before its fruit PIN-003's cut), `cold_drift` →
  `telemetry_quality_correlation` (cold store 3.8→5.7 °C inside the window
  + 6 discolouring units, score 9.0 pass band); clean run → watchdog silent;
  dedup reports each (kind, subject) once, ever; sidecar append-only and
  mirrored into SQL; resolution closes escalation AND finding, and survives
  resync (event-backed status beats the sidecar's "open"); replay reproduces
  the store row-for-row across entities/inspections/counts/escalations/
  findings (`evidence_json` serialized `sort_keys=True` — byte-identical);
  MCP surface exactly 10 tools; initialize / tools/list / unknown-tool error
  paths; `report_finding` appends the sidecar + mirrors SQL, never touches
  the event log; `resolve_escalation` on an unknown id errors; watchdog
  checks are pure SQL (no writes, no events — asserted against file sizes);
  result caps (default 200, hard cap 1000, `truncated` flag, invalid limit
  rejected); stdio e2e spawns the real subprocess server (initialize →
  tools/list → get_findings).
- Cross-step proof runs: `run-m3/events.jsonl` (`--inject ts_desync`, seed
  42, 266 events) → FND-W-001 timing_desync (high, evidence EV-000146/147/
  095) + ESC-W-001; `run-m3-cold/events.jsonl` (`--inject cold_drift`, 264
  events) → FND-W-001 telemetry_quality_drift (medium), left open for the
  human.
- Agent-loop transcript recorded against `run-m3` (real stdio subprocess,
  real store): initialize → tools/list (10 tools) → get_findings (FND-W-001
  sentence with evidence refs) → get_entity (CAN-003 → parent PIN-003) →
  get_inspection (can at 08:11:00 vs cut at 08:15:00 — confirmed impossible
  as written) → get_escalations (ESC-W-001 open, high) → resolve_escalation
  (human) → closure verified in the store of record (escalation resolved,
  finding resolved, events in the canonical log).
- Deviations (deliberate):
  - Tool names differ from the draft's list; capabilities are covered and
    mapped: `sql_readonly` → every read tool is SELECT-only by construction
    (no free-form SQL surface exists at all — stronger than a guarded one);
    `check_consistency` → `get_counts` + the watchdog's count_reconciliation
    surfaced via `get_findings`; `get_anomalies` → `get_findings` /
    `get_escalations`; `search_documents` → no document store exists until
    M4 (viewer TextDocuments); `get_activity` → `get_entity` +
    `get_inspections` trails. Shipped set: 8 read + 2 write, exactly 10.
  - The recorded demo exercises the watchdog → investigate → human-resolve
    leg; the `report_finding` leg (the agent's write path) is proven by
    `tests/test_m3.py::test_mcp_report_finding` (real sidecar + SQL mirror),
    since the demo's finding originates from the watchdog, not the agent.
  - Result caps added at M3 close on the rag-experiments/postgresql
    read-only discipline pattern (LIMIT + truncation flag, no count queries).
  - Watchdog dedup keys on (kind, subject) against BOTH the SQL findings
    table and the sidecar, so a rebuilt projection cannot re-report.
- `run-m3/*.db` / `run-m3-cold/*.db` are derived projections (gitignored);
  the canonical logs + `findings.jsonl` sidecars are committed as evidence.

### M4 — Live Rerun view (2026-12-25)

- pytest 64/64 green (`test_m1` 12 + `test_m2` 22 + `test_m3` 18 +
  `test_m4` 12). M4 coverage: entity trails derived from real events
  (fruit dock→cut, cans canning→pack, boxes pack→load→ship, box_in
  dock-parked); position None before creation and after disposal;
  strictly-between-anchors mid-transit + exact anchors at stops on the
  real 5-min gaps (clean-cycle step spacing = `TRAVEL_MIN` → continuous
  flow) and the dwell branch on a synthetic 20-min gap; WIP bars end
  state [2, 24, 0, 24, 0, 4] matching the trails and ≤ entity total at
  every logged moment; throughput cumulative per step (cut 1..24, never
  resets); orders panel lifecycle placed→shipped→closed; findings panel
  merges process `finding_reported` events with the watchdog sidecar and
  the log's `finding_resolved` outranks the sidecar's "open" (run-m3's
  FND-W-001 shows RESOLVED — the MCP-resolution precedent); clean run →
  "No findings"; replay never writes the run dir (sha256 of every file
  before == after); blueprint builds; headless recording through the real
  CLI verifies clean.
- Recordings (gitignored — derived, rebuildable from the canonical logs):
  `run/view.rrd` (263 events, 54 entities, 1 order, 0 escalations,
  0 findings) + `run-m3/view.rrd` (266 events, 1 escalation, 1 finding);
  `rerun rrd verify run/view.rrd run-m3/view.rrd` → *"2 files verified
  without error."*
- Viewer CLI: `m1-viewer --run-dir <dir>` (spawn) / `--save <f>.rrd`
  (record) / `--headless`. Named `shift` timeline drives everything —
  Floor tab: 3D view (zone pads, labeled zone anchors, conveyor seams,
  moving entity dots) + Orders / Findings / Escalations panels; ERP tab:
  cold-store °C vs the 2–6 gate window, cumulative throughput per step,
  WIP bars (dock→cut→canning→pack→load→ship), quality-gates panel.
  Panels re-log at every event so they scrub with the cursor; findings
  panel is static (full-log merge, visible at any cursor).
- Deviations (deliberate):
  - Flow renders as moving `Points3D` entities + static `LineStrips3D`
    conveyor seams + labeled `Points3D` zone labels; no `Arrows3D` —
    seams + motion carry the direction (the recipe's archetype list is a
    hint, not a contract).
  - `TRAVEL_MIN` = 5.0 min equals the clean cycle's step spacing, so
    entities flow continuously instead of dwelling. Honest either way —
    the log records *where* entities were at stops, not where they were
    between them; the dwell branch is proven by the synthetic-gap test.
  - Timestamp normalization: the M3 agent demo emitted tz-aware `at`
    values into the run-m3 log; `motion.parse_ts` normalizes every
    timestamp to naive UTC — mixing kinds broke interpolation (and would
    break per-entity sorts the moment one entity carried both).
  - `/time_panel` "Dropping chunk without components" WARN at record
    start is cosmetic (the empty TimePanel blueprint chunk); recordings
    verify clean.
  - `.rrd` files gitignored (same decision as `plant.db`: derived
    artifacts, rebuildable via `m1-viewer --save`); Mike's screenshots
    are the committed visual evidence.
- Gate verification (2026-12-25 — Mike's screenshots, vision-checked
  against the gate criteria before close; committed as-is, never
  regenerated/renamed):
  - `assets/digital-twin-milestone1_01.jpg` (Floor tab): all seven zone
    plates labeled; entity dots present exactly in the four end-state
    zones (dock, cut, pack, ship) and absent in cold_store / canning /
    load — consistent with the `[2, 24, 0, 24, 0, 4]` WIP end state
    (dots sharing an anchor overlap into a few pixels; numeric evidence
    is the bars + tests, same camouflage rule as the erp leg). Orders
    panel: ORD-2026-0001 closed. FND-W-001 RESOLVED with its evidence
    refs — the log-beats-sidecar merge on screen. ESC-W-001 high /
    CAN-003 / timing_plausibility. Stream tree: every `erp/` stream with
    data ticks.
  - `assets/digital-twin-milestone1_02.jpg` (ERP tab): WIP bars at the
    end-state heights; quality gates "pass 80 · conditional 0 · fail 0 ·
    total 80 — all inspections passed"; telemetry + throughput charts
    render with titles and axes.
  - Known deviation (viewer, not data): the two line charts are empty at
    the captured cursor (11:27:24). Root cause: the pinning kwarg
    `TimeSeriesView(time_ranges=VisibleTimeRange(...))` is silently
    ignored by rerun-sdk 0.47 — the installed `View.__init__` has no such
    parameter — so both charts fall back to the ~1-minute window around
    the cursor. Data arrival is proven independently: stream-tree ticks in
    both shots, 64/64 tests assert exact telemetry/throughput values, and
    the WIP bars render. The erp-hello-world leg carries the identical
    latent no-op (its comment claims the fix; its `_08` screenshot is the
    Floor tab, so its charts were never visually verified either). Fix
    path for later: per the `View` docstring, pass `VisibleTimeRange`
    via `overrides={entity_path: ...}` (logged as `VisibleTimeRanges` to
    the view's base visualizer path) — needs empirical testing (per-entity
    paths, no glob support, auto-visualizer caveat). Tracked as follow-up;
    not gate-blocking — the gate asks for the tabs, and all three
    subjects are on screen.
  - Whole-app success criteria: all rows ticked at this close (M1/M2 rows
    had been left unticked by oversight — their evidence was committed
    with their own milestones).
- Gate status: CLOSED — evidence committed.
