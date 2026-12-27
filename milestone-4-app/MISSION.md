# MISSION — milestone-4-app · "One Twin, Many Consumers" · Stage 3

> Source of truth for the build. Drafted from `DRAFT.md` (Mike's seed, 2026-12-26)
> + `../ROADMAP.md` stage 3 + the repo foundations (skill `creating-a-digital-twin`
> → `references/asset-hierarchy.md`, `ingestion-standards.md`). Every gate below is
> verified with tool output before the phase closes — never self-certified.
> Keyword-packed on purpose: these are the goals.

## Mission

The operational layer on top of the honest listener: **hierarchy, state, KPIs, and
an API that knows how to say no.** ISA-95 hierarchy as data, machine state machines
with guards, an alarms + KPI service beside the log, a versioned read-only
MCP/HTTP surface with RBAC as policy-as-data, and containers with a one-command dev
stack. The exit test is a **second consumer** that consumes the same API without
touching internals — and an unauthorized caller denied by policy.

**Naming guard:** the plant is never named — "Food Processing Plant" only.
**Stance:** read-only digital shadow (Kritzinger 1–3). The MCP surface is read-only
**by design**: agents get context, never a command path. "The twin never writes
back" as an API contract — milestone-6-app closes the loop on audit, this leg
proves there is no write path to reach.

## Relation to milestone-3-app

m4 builds on m3's foundation: the formal asset model (registry), the ingestion
seam, the lifecycle/health layer. It **ports m3's core scoped** (registry, store,
adapter, lifecycle, health + the ported process core underneath) so the leg is
self-contained and testable — same "port, not redesign" discipline as m2 N1, with
the ported suite as the contract against drift. The operational layer (hierarchy,
state machines, KPI, API, containers) is genuinely new.

Grounding already recorded (do not re-litigate):
- **ISA-95 / IEC 62264-2** is the standards bridge for the hierarchy (the IEC twin
  of ISA-95 — `asset-hierarchy.md` §3.3). NIST AMS 300-1's functional models are
  the reference; note AMS 300-1 never mentions ISA-95 — any mapping is our
  inference, not the paper's.
- **Ditto: policy-as-data RBAC** — authorization as data (per-subject allow/deny),
  enforced at the edge, not hardcoded in handlers (`../ROADMAP.md` §3 table).
- **Negri's data-model argument** validates the registry investment: lifecycle
  phases consume operational information "stored in a unique data source" —
  independent confirmation of append-only JSONL as single source of truth with
  read-only projections.

## Non-negotiables (inherited + new for this leg)

Inherited verbatim from milestone-1-app / milestone-3-app:
- **Motion honesty, extended to the API:** every KPI, alarm and API result cites
  the events it derives from. Evidence rows, not verdicts. Result caps + evidence
  refs (m1 MCP discipline).
- **Read-only shadow:** the canonical event log is append-only and never mutated;
  the API has **no write path**; the KPI service is a sidecar beside the log, like
  the findings sidecar.
- **Human approves:** alarms route to prepared sentences → findings sidecar →
  ADVISORY recommendations; a human decides (m1 `advise.py` stance).
- **Tests via extracted helpers, no mocks.** Real sqlite files, real event logs.
  No network in tests.
- **Entity-map discipline:** paths fixed below; never improvise mid-project.
- **Mike's files:** screenshots/recordings land in `assets/`, never regenerated or
  renamed by the agent.
- **Keyword-packed docs:** README + this MISSION point at the goals above.

New for this leg:
- **Hierarchy is data, not code:** `hierarchy.json` is the contract; the registry
  keys asset ids to hierarchy paths; an unresolved event is a **loud failure**, not
  a silent drop.
- **Derived state is a pure fold of events:** machine state, KPIs, alarms are all
  pure functions of (events, t) — scrub-safe, no drift, no accumulated state (the
  discipline m2's panels proved).
- **Policy-as-data, enforced at the edge:** RBAC lives in `policies.json`, checked
  at the API boundary — not in handler code. An unauthorized caller is denied by
  **policy**, provable by a policy test, not by a handler test.

## Entity map (fixed)

```
milestone-4-app/
├── MISSION.md                  ← this file; gates + verification log
├── README.md                   ← keyword-packed, points at MISSION goals
├── pyproject.toml              ← uv; console scripts per phase
├── src/milestone_4_app/
│   ├── hierarchy.py            ← ISA-95 levels as data (3.1)
│   ├── hierarchy.json          ← the hierarchy contract (data, not code)
│   ├── statemachine.py         ← machine states + guarded transitions (3.2)
│   ├── kpi.py                  ← OEE, cycle time, WIP age, gate pass rates (3.3)
│   ├── alarms.py               ← severity → sentence → findings sidecar (3.3)
│   ├── api/
│   │   ├── server.py           ← stdlib http.server, versioned /v1/ routes (3.4)
│   │   ├── mcp_server.py       ← stdio JSON-RPC, read-only by construction (3.4)
│   │   └── policies.json       ← RBAC as policy-as-data (Ditto pattern) (3.4)
│   ├── consumer.py             ← second-consumer CLI (exit-test proof) (3.5)
│   ├── registry.py / store.py / adapter.py / lifecycle.py / health.py
│   │                           ← ported from m3 (scoped)
│   └── process.py / zones.py / motion.py / schema.sql
│                               ← ported via m3 (scoped)
├── tests/                      ← pytest, one file per phase; no network
├── run/                        ← events.jsonl, plant.db, kpi.jsonl, findings.jsonl
├── deploy/                     ← Dockerfile(s), compose (3.5)
└── assets/                     ← Mike's evidence screenshots/recordings
```

## Phase gates

### C1 — ISA-95 hierarchy as data (3.1)

- [x] `hierarchy.json`: formal levels **enterprise → site → area → work-center →
      machine** as data, not code (IEC 62264-2 bridge; `asset-hierarchy.md`).
- [x] Registry (ported from m3 L1) keys asset ids to hierarchy paths.
- [x] **Every event resolves to a hierarchy path** — test: 100% of the ported
      m3/m1 events resolve; unresolved = loud failure, not silent drop.
- Gate: test output (resolution over the real log) + hierarchy dump

### C2 — Machine state machines (3.2)

- [x] `statemachine.py`: states + transitions **as events with guards** (equipment
      state vocabulary: up-and-busy-on-job-x / down-pre-planned / down-remedial —
      AMS 300-1 dynamic flows).
- [x] **No drift:** derived state = pure fold of events; test: fold at every event
      ts == event-derived state, over the real log.
- [x] Guards: illegal transitions are **rejected as events** (recorded, not silently
      applied).
- Gate: test output

### C3 — Alarms + KPI service (3.3)

- [x] `kpi.py`: **OEE** (availability × performance × quality), **cycle time**,
      **WIP age**, **gate pass rates** — derived, read-only, sidecar beside the
      log (findings-sidecar pattern). Pure function of (events, t) — scrub-safe,
      asserted like m2's panels.
- [x] `alarms.py`: severity → prepared sentence (watchdog `sentences.py` pattern)
      → findings sidecar; ADVISORY only, human approves (m1 `advise.py` stance).
- [x] KPI values asserted against the real committed log (not synthetic).
- Gate: test output (KPI values vs real log) + sidecar dump

### C4 — Versioned API + policy-as-data RBAC (3.4)

- [x] `api/`: HTTP (stdlib `http.server`) + MCP (stdio JSON-RPC, ported from m1's
      10-tool discipline) surface, **versioned `/v1/`**. Authn: token at the edge.
- [x] **RBAC as policy-as-data** (`policies.json` — Ditto per-subject allow/deny):
      enforced at the edge, not in handlers.
- [x] **MCP surface read-only by design:** no write path exists. Tests: MCP client
      cannot reach a write path (there isn't one); unauthorized caller denied by
      **policy** (policy test, not handler test); result caps + evidence refs
      (m1 MCP discipline: SELECT-only by construction, result-capped, every result
      carries evidence refs).
- Gate: test output (policy denials, versioning, read-only proof) + curl transcript
  against a live server

### C5 — Containers + one-command dev stack (3.5)

- [ ] `deploy/`: Dockerfile (`python:3.14-slim` base), compose: **broker
      (mosquitto) + twin + consumer**. Config separated from code (env + config
      files). `docker compose up` → running stack.
- [ ] **ROADMAP 3.5 names "viewer" in the compose** — this leg ships broker+twin+
      consumer (the CLI consumer is the API-contract proof); viewer
      containerization (Rerun web-serve) is a documented seam, not this leg's gate.
- [x] **Second-consumer demo:** `consumer.py` (CLI) consumes the same v1 API
      without touching internals — the exit test.
- [x] **Denied-caller moment:** an unauthorized caller is denied by policy, with
      the denial recorded — the demo beat for post 6.
- Gate: compose-up transcript + consumer output + denied-caller transcript

## Exit test (whole app)

- [x] A second consumer (CLI) consumes the same API without touching app
      internals. *(AST proof + live `consumer-report.txt`, C5)*
- [x] An unauthorized caller gets denied **by policy** (not by handler code).
      *(403 quoting `policies.json`, `denied-caller.txt`, C4+C5)*
- [x] An MCP client cannot reach a write path — there isn't one.
      *(write-shaped names answer `unknown tool`, `test_c4.py`, C4)*

## Success criteria (whole app)

- [x] Hierarchy is data; every event resolves to a path; unresolved is loud (C1).
- [x] Machine state machines: transitions as guarded events; no drift (C2).
- [x] KPIs + alarms derived, read-only, sidecar, scrub-safe, asserted against the
      real log (C3).
- [x] Versioned read-only API; RBAC as policy-as-data enforced at the edge (C4).
- [x] One-command dev stack; second consumer + denied caller proven (C5).
- [x] pytest green at every phase; read-only invariant never broken.
      *(82/82 at C5; suite grew 12→17→16→26→11 per phase, never red)*
- [ ] Evidence committed: canonical logs, transcripts, Mike's recordings →
      `assets/`. *(canonical log committed; gate transcripts live in
      `/tmp/opencode/m4-c*/` per this repo's sidecar discipline —
      `assets/` is Mike's, recordings are his to cut)*

## Media (for the series)

- Second-consumer demo + denied-caller moment (post 6 — closer; the operational
  checklist beats: hierarchy, KPI, authn/RBAC).

## Out of scope (later seams)

- Dashboard consumer (CLI proves the contract first; m2's Babylon app could be the
  dashboard consumer later — that's a port project, don't start there).
- Kubernetes / production orchestration (compose is the dev stack; k8s is a
  production seam for milestone-6-app).
- Real edge devices / OPC UA federation (the adapter seam is ready; the devices
  aren't here).
- Write-back / actuation (Kritzinger 4 — not this milestone, by stance).
- ML predictive maintenance (rules-first only; milestone-5-app 4.4).

## Open decisions (flagged for Mike — override before building)

1. **Second consumer = CLI** (recommended first) vs dashboard. CLI proves the
   contract without UI debt; the dashboard is a later consumer, not the proof.
2. **API framework = stdlib `http.server`** (recommended, matches m1's hand-rolled
   MCP posture) vs FastAPI/uvicorn (new deps).
3. **Port scope:** m3 core (registry/store/adapter/lifecycle/health) + the m1
   process core underneath (recommended) — self-contained leg, ported suite =
   contract.

## Conventions (inherited)

- One discrete commit per milestone; explicit-path `git add`; docs synced
  alongside.
- uv; `run/` gitignored; `assets/` = Mike's screenshots/recordings only.
- Skill `creating-a-digital-twin` governs hierarchy + API work
  (`references/asset-hierarchy.md`, `ingestion-standards.md`).
- Verification log at the bottom of this file; gate-status line always current.

## Verification log

*(filled per phase: date, commits, gate evidence, deviations — never
self-certified without tool output)*

### C1 — ISA-95 hierarchy as data (2026-12-27)

- **Port first:** scoped m3 core (registry/store/process/zones/motion/
  quality/scenarios/adapter/mapping.json/lifecycle/health/emulator)
  copied into `src/milestone_4_app/`, package refs renamed, prog names
  `m3-*` → `m4-*`. Smoke: the ported core regenerates the committed m1
  log — 263/263 events, identical modulo the documented naive-vs-aware
  timestamp form m3 L1 normalized. `paho-mqtt>=2,<3` joins as the sole
  runtime dep (adapter); the operational layer is stdlib-only.
- **pytest 12/12 green** (`tests/test_c1.py`, 0.03s): no mocks, no
  network. Positive proofs run over the REAL committed logs; negative
  proofs are synthetic by necessity — you cannot fabricate a broken
  chain of custody out of honest data.
- **Resolution over the real logs (gate evidence):**
  `m4-hierarchy check` → `consistent: true`, 12 nodes across all five
  ISA-95 levels (1 enterprise, 1 site, 3 areas, 6 work-centers, 1
  machine), 0 problems; step union derived from placements matches the
  ported floor vocabulary exactly (`check_consistency` fails on drift
  in either direction).
  `m4-hierarchy resolve --events ../milestone-1-app/run/events.jsonl`
  → **263/263 resolved, 0 unresolved**, exit 0; by_basis: entity 238,
  document 17, step 6, entity-list 1, boundary 1. Every resolved path
  roots at ENT-1 and terminates at a declared node.
  `m4-hierarchy resolve --events ../milestone-3-app/run/ingest.jsonl`
  → **11/11 resolved**, all `machine` basis at
  `ENT-1/SITE-1/AREA-PROC/WC-CUT/CAM-224` — the camera attaches as
  itself.
- **Loud-failure proofs:** dangling reference, reference to an entity
  created LATER (causal fold — the index knows only log-prefix state),
  undeclared step (`grilling`), shipment spanning two docks, and three
  broken-contract shapes (duplicate id, skipped ISA-95 rung, no root)
  all fail loudly: `Unresolved` with reason / `HierarchyError`. CLI
  `resolve` exits 1 on any unresolved event (tested), 0 when clean.
- **Decisions (documented, MISSION open-decisions style):**
  - *Registry ↔ hierarchy:* the ported registry keys asset ids to kinds
    (byte-identical to m3); the hierarchy CONTRACT keys kinds+steps to
    nodes. Putting path knowledge inside registry.py would hard-code
    the tree into model code — against "hierarchy is data, not code".
    The combined asset-id → path mapping is proven by the resolution
    report, which is the honest reading of the C1 checkbox.
  - *Subject first:* an event's path hangs on the entity whose state it
    changes (`entity_id` > `can_id` > `box_out_id` > `source_entity_id`
    > `parent_id`); every reference field is still checked, chain of
    custody included.
  - *Position = last step:* flow entities hang at the work-center of
    their last passed step (created step if none) — the process-segment
    view over the equipment skeleton.
  - *Documents are not equipment:* orders/invoices/pool/telemetry
    resolve to the site; inventing a position would be fabrication.
  - *Boundary steps declared in data:* the shipped count (EV-000262,
    `step: "shipped"`) has no work-center — zones.py already declares
    `shipped` never maps (floor exit). `hierarchy.json` declares
    `boundary_steps: {shipped → SITE-1}`; the data answers, the code
    stays strict (undeclared steps still fail loud).
  - *Shipments leave one dock:* `order_shipped`'s box_out_ids must all
    resolve to the same work-center, else unresolved.
- **Deviation (logged, standing precedent from m3):** skill
  `creating-a-digital-twin` is not installed in this environment;
  grounding is ROADMAP stage 3 + MISSION + `references/` as quoted in
  MISSION. Hierarchy work follows the IEC 62264-2 bridge as specified.

### C2 — Machine state machines (2026-12-27)

- **pytest 29/29 green** (C1 12 + C2 17, 0.09s): no mocks, no network.
- **Vocabulary as data** (`m4-state vocab`): 4 states (idle / up_and_busy /
  down_pre_planned / down_remedial — AMS 300-1 equipment flows, the job
  rendered as `up-and-busy-on-job-ORD-2026-0001`), 7 transitions, 3 named
  guards (`always`, `job_matches`, `reason_present`). Machines are the
  six work-centers **read from hierarchy.json** — `machines_in` is the
  only source; an undeclared machine is a loud rejection.
- **Fold over the real committed log** (`m4-state fold`): 170 machine
  events derived, 12 applied (6 busy + 6 idle), **0 rejections, exit 0**.
  Busy windows asserted against a HAND-DERIVED oracle (first material
  event at a step → the floor's own `count_checked` for that step), not
  against the code under test: WC-RECV 07:12→08:05, WC-QUAL 08:10→08:10,
  WC-CUT 08:15→08:16, WC-CANN 08:21→08:22, WC-PACK 08:27→08:40,
  WC-LOAD 08:45→08:46; every machine idle at `cycle_closed`.
- **No-drift proof (the gate's headline):** the log folded prefix by
  prefix — for every k, `derive(records[:k])` is a prefix of the batch
  derivation, each prefix fold's history is a prefix of the batch
  history (append-only: the twin never rewrites the past), and the
  prefix state equals the batch state at that ts. Rejections are
  append-only too. The fold is pure and deterministic (same events in,
  byte-identical fold out).
- **Guards — illegal transitions rejected as recorded events:** job
  conflict (start on a busy/different job), completion with the wrong
  job (`job_matches` guard), count at an idle center, fault on an idle
  center, planned stop without reason (`reason_present`), cycle-closed
  against a different-order job, and undeclared machines — all rejected
  with reason + evidence refs (`line`/`event_id`), state untouched.
  Repetition of an already-true fact (same job arriving twice) is a
  no-op, not a rejection; `cycle_closed` on an idle center is likewise
  idempotent (a settled fact repeated, not an anomaly).
- **Mapping rules (declared, one per event type):** `entity_created` /
  `entity_step_passed` at step X → `job_started` (job = entity's order,
  chain of custody via the entity index); `entity_packed` → `job_started`
  where the box_out stands (no hard-coded step name); `count_checked` →
  `job_completed` (the floor's own batch boundary); `gate != pass` →
  `fault_declared`; `entity_rejected/disposed` → `remedial_complete`;
  `cycle_closed` → `order_cycle_closed` at every center. Declared
  boundary steps (`shipped`) derive nothing; undeclared steps, unknown
  entities, and unknown kinds raise `StateError` — refused, exit 1.
- **Honest absences (logged):** the committed log carries no planned
  stops, no gate failures, no rejections (clean shift) — so the real-log
  fold never enters a down state. The vocabulary declares them anyway;
  synthetic streams exercise every path, and the twin derives only what
  the log records.
- **Additive hierarchy changes (C1 surface, tested):** `step_center_map`
  promoted public (one derivation, two consumers — hierarchy resolve and
  state fold cannot drift apart); `EntityRow.order_id` for job lineage.
  C1 suite re-run green after the change.

### C3 — Alarms + KPI service (2026-12-27)

- **pytest 45/45 green** (C1 12 + C2 17 + C3 16, 0.13s): no mocks, no
  network; every KPI figure asserted against the REAL committed log
  against hand-derived oracles (timestamps cited from the log itself),
  never against the code under test.
- **`kpi.py` — pure folds of (events, t), no clock reads.** Declared
  definitions, each citing the floor's own records:
  - **Cycle time**: per step = first material event → the floor's own
    `count_checked` (receiving 53, quality 0, cut 1, canning 1, packing
    13, loading 1, shipped 15 min — boundary window opens at
    `order_shipped`); order level: production 158 min (07:12→09:50),
    order cycle 174 min (07:12→10:06).
  - **WIP age**: declared per-kind completion rules (box_in at quality
    count, pineapple at cut count, can at packing count, box_out at
    `order_shipped`, fallback cycle_closed); rejected/disposed = scrap,
    excluded. Hand-derived checkpoints over the log: 2 @08:05 → 24
    @08:10 → 25 @08:28 (box_outs are created SEQUENTIALLY 08:27/08:30/
    08:33/08:36 — the log's own record) → **peak 28 @08:36** → 4 @08:40
    → 0 @09:50. Synthetic scrap test exercises the exclusion rule.
  - **Gate pass rates**: 80/80 overall; per step quality 24/24, cut
    24/24, canning 24/24, packing 4/4, loading 4/4 — all 1.0.
  - **OEE** = availability × performance × quality = **1.0 × 1.0 × 1.0
    = 1.0** on the clean shift. Availability from the C2 fold (no second
    state derivation — no drift): 158-min window, 0 downtime.
    Performance = counted/expected over every `count_checked` (108/108)
    — the log declares NO takt time, so the honest substitute is the
    floor's own batch declaration, declared in the docstring; a future
    log with a declared takt replaces this term. Quality = 80/80.
    Per-center availability: 1.0 everywhere the fold has a window;
    WC-QUAL is **null + "zero-width window at log granularity"** — the
    twin reports null, it never rounds a zero into a one. Downtime
    mechanics tested on a synthetic fault (08:20 down, 09:30 ship):
    downtime 70/150 min, availability 0.5333, and the failed gate is
    counted honestly — OEE 0.0, no laundering.
  - Scope guard: a second order id or an empty log is a loud `KpiError`.
- **KPI sidecar** (`run/kpi.jsonl`, gitignored — transcript is the
  evidence): append-only, `KPI-001`-style max-per-prefix ids (kpi.py
  carries its own numbering — store.py is byte-pinned and its
  `next_sidecar_id` knows `finding_id` keys only). Test hashes the
  canonical log before/after: **the log is never modified** by a
  derived-state write.
- **`alarms.py` — severity → prepared sentence → findings sidecar.**
  Five checks, every one a pure fold: gate_failed (high),
  count_mismatch (high), wip_age_exceeded (medium, declared 120-min
  limit), machine_down (down_remedial high / down_pre_planned low),
  fold_rejection (high — the log and the twin disagree). Sentence
  templates follow the m1 `sentences.py` pattern: kind → (severity,
  template, first-action) table, deterministic composition, every
  sentence ends with its evidence refs.
- **ADVISORY only, human approves** (m1 `advise.py` stance): findings
  carry `status: "advisory"` + a prepared first action; the twin never
  applies anything, never rewrites a sidecar record, and the canonical
  log is not the twin's to write. Dedup by (kind, subject): the
  gate-failure cascade (1 flipped gate → gate_failed + machine_down +
  48 fold rejections) tells ONE story in 3 findings, and a second pass
  reports nothing new.
- **Real log scans clean**: 0 violations, exit 0 — the clean shift's
  honest record. CLI exit discipline: kpi 0 clean / 1 refused; alarms
  0 clean / 1 findings-reported (advisory, loud) / 2 refused.
- **Sidecar dumps** (gate evidence): `m4-kpi compute --out run/kpi.jsonl`
  → KPI-001 with OEE 1.0/1.0/1.0/1.0; `m4-alarms scan` over a synthetic
  single-gate-failure log → FND-AL-001..003, each with severity,
  embedded evidence refs, first action, advisory status.
- **Additive C2 surface change**: `statemachine.flow_kinds` promoted
  public (kpi derives WIP eligibility off the same declaration — one
  derivation, two consumers, the `step_center_map` precedent). C1+C2
  suites re-run green.

### C4 — Versioned API + policy-as-data RBAC (2026-12-27)

- **pytest 71/71 green** (C1 12 + C2 17 + C3 16 + C4 26, 0.17s): no
  mocks, no network, no sockets in tests — `dispatch()` and
  `handle_message()` are pure functions the tests drive directly. The
  live-server wiring is the gate's curl transcript, not pytest.
- **`api/server.py` — the edge's brain, shared by both surfaces.** Pure
  readers over (records, tree): health, hierarchy, entities, entity,
  lineage, machines (C2 fold), events, kpis (C3 fold), alarms (scan),
  findings (sidecar read), telemetry. HTTP routes mirror the ten MCP
  tools one-to-one; **one derivation, two surfaces, no drift** — the MCP
  handlers ARE the HTTP readers, imported, not reimplemented.
- **Authn at the edge, or nothing**: `Authorization: Bearer` → subject
  via the token map (`M4_API_TOKENS` / `--tokens`); no tokens
  configured = the server refuses to start; no unauthenticated route —
  not even health (curl proof: missing token AND bad token both 401,
  before routing).
- **RBAC as policy-as-data, enforced at the edge**: `policies.json`
  (default deny; ops full-read, analytics broad-allow minus findings,
  contractor narrow allow events/health/telemetry, auditor broad-allow
  minus kpis). `authorize(policies, subject, action)` is the whole
  decision — segment-wise prefix match, deny wins, unknown subject
  default-deny — and it runs in `dispatch()`/`handle_message()` BEFORE
  any handler. The policy matrix test asserts authorize() for 4 subjects
  × 10 actions with **no handler involved**; the sentinel test proves a
  denied caller's handler never executes (monkeypatched handler would
  explode — it doesn't). Denials cite the policy in their detail
  ("deny wins" / "grants nothing" / "default deny") — fixable in data,
  not code.
- **Read-only proven three independent ways** (the gate's headline):
  1. *schema* — all ten tools are `get_*`; write-shaped names
     (`report_finding`, `emit_event`, `delete_events`, …) land on
     "unknown tool — this surface is read-only by design".
  2. *code* — no handler contains a write; the alarms route scans and
     returns violations, the findings route reads the sidecar, and the
     test asserts the surface wrote NOTHING (findings file absent
     after a scan).
  3. *policy* — no subject holds any `write*` grant (test greps the
     file); non-GET is 405 at the edge, and the dynamic
     `/v1/entities/<id>` route enforces the same policy (contractor
     denied, not a bypass).
- **Versioning**: `/v2/kpis`, unversioned `/kpis`, `/v1x/...` → 404
  ("the twin's surface is /v1/... only"); live-server proof included.
- **m1 MCP discipline ported intact**: DEFAULT_LIMIT 200 / MAX_LIMIT
  1000 (limit=2 → truncated true; limit=99999 → clamped to 1000;
  limit=0 → 400), evidence refs on every fold result (263 events, log
  path, as_of), the -32700/-32600/-32601/-32603 wire net (garbage input
  test: bad JSON, non-object JSON, unknown method, notification — four
  in, four lines out or silence, loop alive), result payloads JSON.
- **KPI honesty preserved at the surface**: `/v1/kpis` answers OEE 1.0,
  gates 80/80, production 158 min off the REAL committed log (C3
  oracles asserted through HTTP); `as_of` takes the fold prefix (WIP 25
  @08:28, WC-CUT busy @08:16 — C2/C3 oracles through the same routes);
  a broken log is 500 "refused", never a half-folded number.
- **Two relationships kept apart** (caught during smoke, fixed): lineage
  parent = `entity_created.parent_id` (box_in → pin → can, depth 3,
  box_outs are roots of the packing relation); container =
  `entity_packed` (`packed_into`). Conflating them would put BOXOUT-1
  in CAN-001's ancestry — which the log never claims. The surface reads
  what the log says.
- **MCP handshake ungated, data gated** (m1 precedent): initialize +
  tools/list answer for any session (what the server IS); every
  `tools/call` is policy-checked (anonymous subject denied all ten);
  CLI refuses a subjectless session instead of serving a denied stub.
- **Gate evidence**: `/tmp/opencode/m4-c4/curl-transcript.txt` — 11
  checks against the LIVE server on 127.0.0.1:8799: 401 (no token),
  401 (bad token), 200 health, 200 kpis (OEE 1.0, gates 80/80,
  evidence 263), 403 contractor→kpis (narrow allow, policy cited), 200
  contractor→events (its allow), 405 POST, 404 unversioned, 403
  analytics→findings (deny wins) + 200 analytics→kpis, MCP contractor
  (initialize ok, get_kpis denied, report_finding unknown tool), MCP
  ops (OEE 1.0, tools/list = 10 reads).
- **Note**: the C3 gate-status line had landed mid-file (between C1 and
  C2) in `bd519c8`; removed here and kept at the file's end, where the
  status belongs.

Gate status: **C4 VERIFIED** — awaiting C5.

---

## C5 verification — containers + dev stack + second consumer

- **Suite**: 82/82 green (`uv run pytest tests/`), including 11 new C5
  tests (`tests/test_c5.py`): consumer stdlib-only imports proven by
  AST (the exit test's core claim — the CLI imports **no** milestone
  module), `format_report` a pure fold of the real committed log's
  payloads (OEE 1.0, gates 80/80, production 158/order 174 min, the
  cold-store readings 3.8/4.1/3.9, evidence refs quoted), malformed
  payloads refuse loudly, 401/403 map to the denied type (exit 1, policy
  quoted), unreachable base maps to transport (exit 2, never a hang),
  compose audited as yaml data (three services, canonical log mounted
  `:ro`, derived state the only writable corner), no secrets in any
  committed file, env template covers every policy subject.
- **Stack** (`deploy/`): `Dockerfile` (twin — `python:3.14-slim`, pip
  from PyPI, runs as `nobody`), `broker.Dockerfile` (mosquitto 2.0.21
  from Debian trixie), `mosquitto.conf` (mounted, not baked),
  `compose.yaml` (broker → twin → consumer, health-gated),
  `.env.example` (tokens are config, never code; `.env` gitignored).
  Consumer **reuses the twin image** — one build, two roles.
- **Deviation (documented)**: the gate names `eclipse-mosquitto:2`, but
  Docker Hub is unreachable from this machine (registry-1.docker.io
  times out; PyPI and Debian repos do not). The broker image is built
  from the locally cached `python:3.14-slim` with Debian's own mosquitto
  package — same broker, same protocol, same config contract; only the
  packaging differs. The twin base resolves from the local cache too
  (same tag upstream would serve).
- **Gate evidence** (`/tmp/opencode/m4-c5/`):
  - `compose-up.txt` — full `down` → `up -d --wait` → `ps` transcript:
    broker healthy, twin healthy (its healthcheck authenticates like any
    other caller — no unauthenticated route exists, health included),
    consumer one-shot **exited (0)**.
  - `consumer-report.txt` — the second consumer's shift report, folded
    from four `/v1/` endpoints and matching the committed C3 oracle
    exactly (OEE 1.0, gates 80/80, 158/174 min, WIP 0 at close, 0
    violations, cold-store telemetry, evidence 263 events).
  - `denied-caller.txt` — the demo beat: contractor token →
    `GET /v1/kpis` → **HTTP 403** quoting `policies.json` (same caller,
    `GET /v1/events` → 200, so it's the policy, not the port); consumer
    CLI with the contractor token → exit 1, denial on stderr; the twin's
    access log records both 403s. Denial happened at the edge, by data —
    no handler code was involved.
- **Design note — what "twin" runs**: the compose `twin` service is the
  API surface over the canonical log (the C4 edge), not the live
  adapter. The adapter's `--live` path needs a real camera and is an
  evidence-run tool by design; a dev stack that pretended to ingest
  would be theatre. The broker rides in the stack because the wire
  contract is real and testable against it (host-side
  emulator→broker→adapter feed), but nothing in the default `up` claims
  to ingest. Honest stack, honest claims.

Gate status: **C5 VERIFIED — milestone 4 complete.**

---

## Review verification + fixes — `REVIEW.md` (unattended hardening pass)

Every claim in `REVIEW.md` re-checked with tool output before any code
moved; every confirmed defect fixed with a regression test. Transcripts
in `/tmp/opencode/m4-review/`.

### Claims verified (evidence, not vibes)

| Claim | Verdict | How verified |
| --- | --- | --- |
| Suite green (was 82 tests pre-review) | ✅ | `uv run pytest tests/` at review time: 82 passed |
| Adapter inherited from m3, torn tail and all | ✅ | diff vs m3: prog-name only; m3's `_truncate_uncommitted_tail` backported from m6's `adapter.py` (2 call sites + def, byte-identical modulo prog name); regression test appended to `test_c1.py` |
| 404 trap: one fieldless record → every endpoint `404 'at'` | ✅ reproduced LIVE pre-fix | probe: `/v1/health` → `404 {"detail": "'at'"}` — the log's rot blamed on the caller's path |
| `compare_digest` absent from both token paths | ✅ | grep: `authenticate` used `token == supplied` dict walk |
| `as_of`/`since` compared as raw strings | ✅ | `rec["at"] <= as_of` in `_prefix`/`read_events`; `"…T06:00:00+01:00"` sorts after `"…T05:30:00"` as text but is earlier as an instant |
| Log snapshot frozen at startup (staleness) | ✅ | `TwinAPI.__init__` read once; append invisible without restart |
| compose binds `0.0.0.0` (anonymous broker) | ✅ | `ports: "18883:1883"` / `"8799:8799"` — no bind address; mosquitto `allow_anonymous true` |
| `wip_at` raw stamp comparison | ✅ | `created > t` / `done <= t` in `kpi.py` — TypeError on a mixed naive/aware pair, a lie when formats diverge |
| `.env.example`/compose gates (test_c5) | ✅ still green after loopback edits | compose text is token-neutral; `.env` remains gitignored; subjects unchanged |

### Fixes shipped (one regression test each)

- **adapter torn tail**: m6's `_truncate_uncommitted_tail` backported
  (kills the half-written final line before the log is trusted) —
  `test_c1.py`.
- **record contract at load** (`server.py` `_read_log`): every record
  must carry non-empty-string `event_id`/`type`/`at`, `at` must parse
  ISO-8601; refusal names the offending **line and field**
  (`events.jsonl:2: … 'at' must be a non-empty string`). Missing
  `payload` is tolerated (handlers default it). Empty-log refusal
  message preserved byte-for-byte. `store.py` untouched — sacred m1
  lineage. — `test_c4.py` (2 tests).
- **404 → 500 second lock** (`dispatch`): `except KeyError` placed
  BEFORE `except LookupError` (KeyError subclasses LookupError — the
  order is load-bearing): a record that slips through load breaks a
  read → 500 "record broke the contract", never a 404 blaming the
  caller. — covered by the load-refusal path tests.
- **time params are instants**: `_parse_time_arg` refuses garbage with
  a 400 naming the offender (`since must be an ISO-8601 timestamp —
  got 'last tuesday'`); `_prefix`/`read_events`/`read_telemetry` parse
  both sides and compare instants; naive stamps normalize to UTC.
  Design deviation from the review's letter: instead of
  `as_of_ts`/`since_ts` dispatch keys (a second source of truth), the
  readers parse the raw params internally — HTTP, MCP and direct
  callers all get the same treatment, and `args` keeps the raw strings
  for the JSON echo. Telemetry rows whose own `ts` is unparseable are
  quarantined under a `since` filter, never guessed at. — `test_c4.py`
  (3 tests).
- **the log is alive** (`_stat_log`/`_refresh_if_log_changed`): the
  edge re-reads the log on any mtime/size change, first line of
  `dispatch()`. A rotten append keeps the **last good snapshot** on
  duty and announces the refusal on stderr (once per change) — dirt is
  data, not a takedown. `mcp_server.py` inherits this automatically. —
  `test_c4.py` (2 tests).
- **constant-time tokens**: `authenticate` walks the token table with
  `hmac.compare_digest` (parser guarantees unique tokens → at most one
  match; same result, no prefix oracle). — existing auth tests unchanged
  and green.
- **kpi stamps are instants** (`kpi.py`): `_ts` normalizes naive→UTC;
  `wip_at` parses the cutoff once and compares instants. Same exposure
  in the CLIs: an unparseable log stamp now surfaces as a loud refusal
  (exit 2 alarms / exit 1 kpi), not a bare traceback — `ValueError`
  added to both `main` refusal tuples (this is what `test_c3`'s
  broken-log CLI test was screaming about).
- **compose hardening**: broker + API binds now `127.0.0.1:` (anonymous
  broker acceptable ONLY behind the loopback bind — noted in
  `mosquitto.conf`, the two decisions stand or fall together); mount
  coupling documented at the `volumes:` entry (the `../../` path, not
  the image, is the contract).

### Suite + probes

- `uv run pytest tests/` — **90 passed** (82 pre-review + 8 regression:
  adapter truncate, 2 contract, 3 time, 2 liveness).
- Probe transcript (`/tmp/opencode/m4-review/probe-transcript.txt`):
  the pre-fix 404 trap is now a named line+field refusal at load;
  garbage `since`/`as_of` → 400 with the offender quoted; append visible
  on the next request without restart.
- test_c5 compose gates re-run inside the suite: green.
- Sacred artifacts: `milestone-1-app/run/events.jsonl` untouched (the
  fixes read it; nothing wrote it).

Gate status: **REVIEW FIXES VERIFIED — suite 90/90, probes green.**
