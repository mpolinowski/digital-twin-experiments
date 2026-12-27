# MISSION — milestone-5-app · "The Sim Lane" · Stage 4

> Source of truth for the build. Drafted from `DRAFT.md` (Mike's seed, 2026-12-26)
> + `../ROADMAP.md` stage 4 + the repo foundations (skill `creating-a-digital-twin`
> → `references/asset-hierarchy.md` §UC3 virtual commissioning, §4.2 what-if).
> Every gate below is verified with tool output before the phase closes — never
> self-certified. Keyword-packed on purpose: these are the goals.
>
> **Deferrable:** no article beat is gated on this leg. Decide before drafting
> post 6 whether simulation ships as a built beat or is presented as an honest
> roadmap item (the MISSION is the design doc either way).

## Mission

**What-if without contaminating what-did.** A discrete-event simulation lane that
runs on a **separate log** (`sim/events.jsonl`, `source: "sim"`, own event-id
space) — the physical log is sacred. Forward simulation for what-if scenarios
(extending the seeded scenario factory from injection-tests to full-run sim),
plan-vs-actual deviation on the existing detectors, and **rules-first** predictive
maintenance. ML only after failure history exists — pretending otherwise is how
PoCs get laughed at (ROADMAP 4.4).

**Naming guard:** the plant is never named — "Food Processing Plant" only.
**Stance:** read-only digital shadow. The sim lane is a consumer of the model
substrate (the canonical log contract), kept **out of** the physical log — the
literature's camp-I/camp-II ambiguity resolves here: the canonical log is the
model; the simulation engine is a consumer (`asset-hierarchy.md` Negri §simulation
ambiguity).

## Relation to milestone-3-app

m5 builds on m3's foundation (registry, process core, store) and the erp/m1
anomaly-detector trio (dwell, ts-regression, count-drift). It does **not** depend
on m4's API/KPI — simulation is a consumer of the log, not the API. If you later
want sim scenarios exposed via m4's API, that's an integration seam, not a build
dependency (keeps this leg deferrable without dragging m4 in).

Grounding already recorded (do not re-litigate):
- **Sim separation is a hard rule** (ROADMAP §1 gap #3): "Simulated events must
  never enter the physical log untagged, or every anomaly detector and every audit
  trail becomes fiction."
- **UC3 virtual commissioning** (`asset-hierarchy.md`): the twin runs with no
  real-time physical link, a supervisory controller drives it, emulated I/O; after
  the real machine exists the twin reconnects ("dotted arrows become solid") —
  validates the sim-separation rule and gives the migration path.
- **Scenario menu** from AMS 300-1's four engineering-problem types: process
  specification / micro-planning / re-design / plant design.

## Non-negotiables (inherited + new for this leg)

Inherited verbatim from milestone-1/3-app:
- **Motion honesty, extended to simulation:** every sim event, deviation and
  recommendation cites the events it derives from. Evidence rows, not verdicts.
- **Read-only shadow:** the sim lane never writes to the physical log; the
  physical log is **byte-identical** after any sim run (sha256 before == after).
- **Human approves:** predictive recommendations are ADVISORY only (m1 `advise.py`
  stance); the sim lane proposes, a human decides.
- **Tests via extracted helpers, no mocks.** Real sqlite files, real event logs.
  Deterministic (seeded) — same seed reproduces the same sim log byte-for-byte.
- **Entity-map discipline:** paths fixed below; never improvise mid-project.
- **Mike's files:** screenshots/recordings land in `assets/`, never regenerated or
  renamed by the agent.
- **Keyword-packed docs:** README + this MISSION point at the goals above.

New for this leg:
- **The physical log is sacred:** the sim lane writes only to `sim/events.jsonl`
  with `source: "sim"` and its own event-id space. No sim event ever touches the
  physical log, untagged or otherwise.
- **Sim is a pure function of (seed, scenario):** deterministic, replayable,
  scrub-safe. No hidden state, no wall-clock dependence.

## Entity map (fixed)

```
milestone-5-app/
├── MISSION.md                  ← this file; gates + verification log
├── README.md                   ← keyword-packed, points at MISSION goals
├── pyproject.toml              ← uv; console scripts per phase
├── src/milestone_5_app/
│   ├── sim/
│   │   ├── engine.py           ← DES engine; sim/events.jsonl, source:"sim" (4.1)
│   │   └── whatif.py           ← forward simulation from scenarios (4.2)
│   ├── deviation.py            ← plan-vs-actual on dwell/drift detectors (4.3)
│   ├── predictive.py           ← rules-first maintenance (4.4)
│   ├── registry.py / store.py / adapter.py / lifecycle.py / health.py
│   │                           ← ported from m3 (scoped)
│   └── process.py / zones.py / motion.py / schema.sql
│                               ← ported via m3 (physical lane)
├── tests/                      ← pytest, one file per phase; no network
├── run/                        ← events.jsonl (physical, sacred — byte-identity gated)
├── sim-run/                    ← sim/events.jsonl (separate, own id space)
└── assets/                     ← Mike's evidence screenshots/recordings
```

## Phase gates

### S1 — DES engine + separate sim log (4.1)

- [x] `sim/engine.py`: discrete-event engine consuming the same asset model +
      process contract; writes `sim/events.jsonl` with `source: "sim"` + **own
      event-id space**.
- [x] **Physical log is sacred:** test — sha256 of the physical log before == after
      any sim run (m1's replay read-only discipline).
- [x] Sim events never enter the physical log, untagged or otherwise.
- Gate: test output (id-space separation, physical-log byte-identity)

### S2 — What-if = forward simulation (4.2)

- [x] `sim/whatif.py`: extends the seeded scenario factory (`scenarios.py` —
      injection-tests → **full-run simulation**): seed a scenario (bottleneck,
      machine down, demand spike) → simulate a full shift → same backend,
      different source.
- [x] Scenario menu grounded in AMS 300-1's four engineering-problem types.
- [x] Deterministic: same seed + scenario reproduces the same sim log
      byte-for-byte.
- Gate: test output (scenarios reproduce deterministically, seeded)

### S3 — Plan-vs-actual deviation (4.3)

- [x] `deviation.py`: expected-vs-actual on the existing dwell/drift detectors
      (anomaly trio pattern); plan = expected schedule from the process contract;
      deviation events + deviation report (sidecar, read-only).
- [x] Sim-vs-actual comparison: the same detector flags the sim log and the
      physical log, separately — no cross-contamination.
- Gate: test output (deviations flagged on a sim-vs-actual comparison)

### S4 — Rules-first predictive maintenance (4.4)

- [x] `predictive.py`: **dwell anomaly, ts-regression, count drift** as the seed
      rules (anomaly.py patterns); rule → recommendation sidecar (ADVISORY only,
      human approves — m1 `advise.py` stance).
- [x] Rules fire on planted failure history (seeded), named with evidence.
- [x] **ML documented as a later seam, not built** — only after failure history
      exists, which we don't have yet (ROADMAP 4.4).
- Gate: test output (seed rules fire on planted history) + recommendation sidecar
  dump

## Exit test (whole app)

- [x] A simulated bottleneck scenario reproduces in the viewer.
- [x] The detectors flag it in the **sim** log.
- [x] The **physical log is byte-identical** afterwards.

## Success criteria (whole app)

- [x] DES engine on a separate log; physical log sacred (S1).
- [x] What-if = forward simulation, deterministic, seeded (S2).
- [x] Plan-vs-actual deviation on the existing detectors, sim and physical flagged
      separately (S3).
- [x] Rules-first predictive maintenance; ML a documented seam (S4).
- [x] pytest green at every phase; read-only invariant never broken.
      *(33/33 at exit; suite grew 6→7→9→5→6 per phase, never red)*
- [ ] Evidence committed: canonical + sim logs, sidecars, Mike's recordings →
      `assets/`. *(logs + sidecars are regenerable by design — m5's
      `.gitignore` keeps them out and the verification log carries their
      sha256 digests; gate transcripts live in `/tmp/opencode/m5-*/` per
      this repo's sidecar discipline — `assets/` is Mike's, recordings are
      his to cut)*

## Media (for the series)

- Side-by-side sim-vs-physical clip; the byte-identical check as a terminal moment
  (post 6 retroactively strengthens the post-3 build-log narrative — the
  data-factory becomes a product).

## Out of scope (later seams)

- ML predictive maintenance (rules-first only; ML after failure history exists).
- Real-time simulation / digital-twin-in-the-loop (UC3's "supervisory controller
  drives it" is a production seam, not this leg).
- Multi-line / multi-plant simulation.
- Sim scenarios exposed via m4's API (integration seam, not a build dependency).
- Write-back / closed-loop control (Kritzinger 4 — not this milestone, by stance).

## Open decisions (flagged for Mike — override before building)

1. **Build vs present:** m5 is deferrable — no article beat is gated on it. Decide
   before drafting post 6 whether simulation ships as a built beat or is presented
   as an honest roadmap item. The MISSION is the design doc either way.
2. **DES engine = hand-rolled** (recommended — the process engine is already a DES
   in disguise; the sim lane extends it) vs SimPy (new dep). Seeded, deterministic.
3. **Port scope:** m3 core + the m1 process core underneath (recommended); m4's
   API/KPI is **not** a dependency.

## Conventions (inherited)

- One discrete commit per milestone; explicit-path `git add`; docs synced
  alongside.
- uv; `run/` + `sim-run/` gitignored; `assets/` = Mike's screenshots/recordings
  only.
- Skill `creating-a-digital-twin` governs simulation work
  (`references/asset-hierarchy.md` §UC3, §4.2).
- Verification log at the bottom of this file; gate-status line always current.

## Verification log

*(filled per phase: date, commits, gate evidence, deviations — never
self-certified without tool output)*

### S1 — DES engine + separate sim log (2026-12-27)

- **Port first (commit `8531bc6`):** scoped m3 core (registry/store/
  process/zones/motion/quality/scenarios/adapter/emulator/mapping.json/
  lifecycle/health) copied into `src/milestone_5_app/` — byte-identical
  to m3's ported core except package names (m4 was itself a port of m3,
  so its files *are* the m3 files, renamed). Smoke: the ported core
  regenerates the clean log — **263/263 events, sha256
  `2a50445c058078f255cb087bae1958404f6b4f8fd2299105e02595749f4d6d40`,
  byte-identical to the m3 oracle**. `paho-mqtt` stays the sole runtime
  dep (adapter); the sim lane is stdlib-only.
- **Open decisions resolved (standing build directive; Mike can still
  override before post 6):**
  - *#1 build vs present:* **BUILD** — the MISSION is the design doc
    either way, and the deferrable clause keeps post 6's choice open.
  - *#2 DES engine:* **hand-rolled** (the recommendation) — the process
    engine is already a DES in disguise; heapq event queue, one seeded
    `random.Random`, no SimPy dep to justify.
  - *#3 port scope:* **m3 core + m1 process core, m4 NOT a dependency**
    — satisfied by porting m4's files (byte-identical to m3 except
    names); the sim lane imports nothing from m4.
- **Oracle deviation (documented):** the ported core emits aware
  timestamps; m1's committed log is naive. The byte-identity oracle is
  therefore **m3's log** (`milestone-3-app/run/events.jsonl`), not m1's;
  the sacred copy is that log copied into `run/` (gitignored per the
  conventions; digest recorded above and pinned in `tests/test_s1.py`).
- **DES engine (`sim/engine.py`):** event-queue lane over the same asset
  model, gates (`quality.py`) and seeded scores (`scenarios.py`). Office
  half runs the contract's fixed schedule (order → invoices → PO →
  delivery → OCR → receiving count); the line half (quality → cut →
  canning → packing → loading → dock) runs single-server stations with
  rates calibrated from the physical windows. Clean sim: **263 events —
  same count and same per-type histogram as the physical log** — cycle
  closes at 10:06 per the contract, 0 registry violations, 0 undeclared
  types. The exception machinery is mirrored event-for-event: conditional
  escalate/release (+1), hard fail → reject/draw/adjudicate (+1/+1),
  false-detection return + reinstate, pool shortfall → reorder, the same
  seven count boundaries (receiving/quality/cut/canning/packing/loading/
  shipped), ts_desync backdating, and the unconditional weight draw with
  the outlier override — so a detector calibrated on one lane reads the
  other unchanged.
- **Sim lane envelope:** every record carries `source: "sim"` and an id
  from its own space (`SIM-nnnnnn`, sequential); the physical lane keeps
  `EV-` ids and no `source` key. Id spaces proven disjoint (test).
- **pytest 6/6 green** (`tests/test_s1.py`, 0.07s) — no mocks, no
  network. Gate evidence:
  - physical-log sha256 **before == after** any sim run (sacred), and
    the regenerated physical log matches the oracle digest exactly;
  - after a sim run the physical log contains no `SIM-` bytes and no
    record carries a `source` key — sim never enters, untagged or
    otherwise;
  - determinism: same seed → byte-identical replay; different seed →
    different bytes (the seed genuinely drives the rng, no global state
    smuggling determinism in);
  - AST scan of the sim lane: no `datetime.now/utcnow/today`, no
    `time.time/time_ns/monotonic/perf_counter`, no `import time`, no
    unseeded `random.Random()` — no wall clock, no hidden state;
  - registry: the sim log validates clean (0 violations, 0 undeclared
    types) — same asset-model contract, different source.
- **Naming clarification (deviation):** MISSION prose says
  `sim/events.jsonl`; the entity map (the fixed authority) says
  `sim-run/` — the engine writes `sim-run/events.jsonl` (CLI `--run-dir`
  defaults to it). Prose reads as shorthand for the entity map.
- **Skill gap (deviation):** the `creating-a-digital-twin` skill is not
  installed in this environment; grounding = ROADMAP stage 4 + this
  MISSION, whose §UC3/§4.2 citations (asset-hierarchy.md) are preserved
  verbatim above.
- **Digests:** sacred physical copy `run/events.jsonl` =
  `2a50445c…d6d40` (= m3 oracle); sim smoke log (seed 42, clean) =
  `a5c8d582a57fcc5b7801eb1d36178a25cf83a91a0f3b93a2bd353d2cce29cbd4`.

### S2 — What-if = forward simulation (2026-12-27)

- **`sim/whatif.py`:** seeded scenario → full shift through the same
  engine, gates, and asset model → own lane under
  `sim-run/whatif-<name>/` (`events.jsonl` + `report.json` sidecar).
  Faults live in the report, never in the log — the log carries the
  consequences (dwell, queue, drift), the report names the fault.
  Citations are motion-honesty rows: every impact claim names the
  `SIM-` ids it derives from, and a test asserts the cited ids exist
  in the log the report was generated from.
- **Menu (AMS 300-1 frame):** `bottleneck` [micro_planning] — quality
  at a quarter rate for 30 min from line start; `machine_down`
  [re_design] — canning station down 30 min; `demand_spike`
  [process_specification] — double order (8 boxes / 48 cans / 48
  pineapples / 4 farm boxes in). The fourth problem type (plant
  design: layout, capacity expansion, multi-line) is the menu's
  documented **boundary seam** — the engine models one line of
  single-server stations; the seam is stated in the menu itself, not
  faked as a scenario.
- **Measured impact (seed 42, real runs, not asserted from memory):**
  - bottleneck: quality dwell stretches 135→150 (24 inspections over
    08:10→08:30, max queue 23), and the whole line shifts behind it —
    every station's last completion later than clean (cut 136.2→150.3,
    canning →150.5, packing →153.5, loading →154.5); line still closes,
    counts reconcile (24/4).
  - machine_down: upstream untouched (cut finishes 136.2, identical to
    clean), canning stalls (queue peaks at 17, last completion 166.2),
    then drains — the line recovers, it does not die; all 24 cans made.
  - demand_spike: 501 events (vs 263 clean); every count boundary
    reconciles at the scaled quantities (receiving/quality/cut/canning
    48, packing/loading/shipped 8); lineage scales (48 pineapple, 48
    can, 8 box_out, 4 box_in).
  - Dock appointment (230) absorbs every scenario's close time — the
    line's slip shows up in dwell, not in the anchor. That is S3's
    reading surface, noted here so S3 doesn't invent a different one.
- **Honesty fix (pre-commit):** the engine docstring claimed a clean
  sim "reproduces the contract schedule"; the smoke data showed the
  line stations PIPELINE (cut finishes 136.2, not the batch window's
  141) — rates conserve the contract's total work but batch-vs-pipeline
  semantics differ. Docstring corrected: anchors reproduce exactly
  (quality window 130→135, dock 230, payments +8/+9, shipped +15,
  close +16), line windows pipeline, and S3's plan for the sim lane is
  the clean sim's own schedule — pipelining is the model, not drift.
- **pytest 7/7 green** (`tests/test_s2.py`, full suite 13/13, 0.13s) —
  no mocks, no network. Gate evidence: every scenario's lane is
  registry-clean (0 violations, 0 undeclared types), all `source:
  "sim"` + `SIM-` ids, every scenario closes the cycle; determinism:
  same seed + scenario → byte-identical logs in independent run dirs,
  different seed → different bytes; physical log sha256 unchanged
  across all three what-if runs.

### S3 — Plan-vs-actual deviation (2026-12-27)

- **`deviation.py`:** the erp/m1 anomaly trio (dwell, ts-regression,
  count drift — the trio named in this MISSION's §Relation), re-implemented
  for this log dialect. Pure stdlib, read-only: `scan_lane` is pure per
  lane (no I/O, no cross-lane reads); findings go to derived sidecars
  (`run/deviations.jsonl` + `deviation-report.json` for the physical lane,
  `sim-run/` for the sim lane), fully regenerated per scan. The canonical
  logs are never mutated — sha256-gated in the suite and asserted inside
  the CLI itself.
- **Trio mapping (documented deviation from the corpus):** erp's
  zone_jump/exit_unknown do not apply — this log dialect has no zone
  enter/exit events (the flow graph lives in motion.SEAMS, not the log).
  dwell_outlier becomes **dwell_deviation** (plan replaces cohort median —
  that is the plan-vs-actual twist); **ts_regression** keeps the erp
  per-entity pattern AND adds the cross-entity form (a child created
  before its parent completed the step that makes it) — that is the shape
  the ts_desync injection actually takes in this dialect, which the erp
  corpus itself calls "the watchdog's cross-entity timing check". The
  per-entity branch is unreachable from the current engine's injections;
  it is kept because the scan is one code path and the corpus pattern is
  the contract. **count_drift** reads the gap out of count_checked
  (expected != counted) — the process answers a shortfall with the
  spare-draw machinery; the detector just records it.
- **Plan sources:** physical = the process contract itself (process.py's
  clock schedule, cited step by step in the module: receiving 125,
  quality 130, cut 136, canning 142, packing 160, loading 166, shipped
  245, close 246). Sim = the clean sim's own schedule, **derived by
  running the clean engine** (pipelining gives fractional completions —
  cut 136.2, canning 136.45 — that nobody should hand-author), per the
  S2 decision. The sim plan is seed-invariant (contract-determined clock;
  the seed drives scores) — test-pinned.
- **Why no dock/close drift finding (measured, not assumed):** the dock
  appointment (230) and the tail (shipped 245, close 246) are fixed
  contract anchors that ABSORB line slip — every what-if scenario closes
  on schedule. A drift detector on those anchors would be dead code; the
  test suite pins the claim (no dwell finding may ever name shipped /
  cycle_closed / receiving across the whole menu), and the report
  summarises the close time instead of flagging it.
- **Measured deviations (seed 42, real runs):** clean physical + clean
  sim → **0 findings on both lanes** (contract-perfect). physical
  ts_desync → 1 ts_regression (CAN-003 before parent PIN-003). physical
  count_shortfall → 1 count_drift (24 vs 23) + 5 dwell (+2.0 min — the
  shortfall machinery really does push the line; measured, not assumed).
  sim ts_desync → 1 ts_regression; sim count_shortfall → 1 count_drift
  + 1 dwell (quality +1.8 — the engine's mirror differs from physical's
  +2.0; the detector reads what the log shows). sim bottleneck → 5 dwell
  (quality +15.0, the fault; the rest dragged by the queue); machine_down
  → 3 dwell (canning/packing/loading — upstream untouched, the detector
  localises the fault); demand_spike → 5 dwell (the doubled order behind
  the 24-unit plan — AMS's process-specification question answered with
  deltas, not adjectives).
- **No cross-contamination (gate):** same detector code both lanes;
  physical sidecar cites only EV- ids, sim sidecar only SIM- ids
  (asserted on real findings, not vacuous empties — the segregation test
  runs one anomalous run per lane); each report is tied to the exact
  bytes it scanned (log_sha256); DEV-nnnnnn is a derived id space that
  can never collide with EV-/SIM-.
- **pytest 9/9 green** (`tests/test_s3.py`, full suite 22/22, 0.23s) —
  no mocks, no network. Every finding's evidence ids are asserted to
  exist in the log it derives from (motion honesty: evidence rows, not
  verdicts). CLI `m5-deviation` exercised end-to-end (both lanes,
  sidecars written, sacred log byte-identical after).

### S4 — Rules-first predictive maintenance (2026-12-27)

- **`predictive.py`:** the seed rules are the anomaly trio's patterns —
  one recommendation template per finding kind (dwell_deviation,
  ts_regression, count_drift), filled with the finding's own numbers so
  a human reads deltas, not verdicts. Findings come from the S3
  detectors (`deviation.analyze` — single source of truth, no re-
  implementation, no file coupling). Every recommendation:
  `status: "ADVISORY"` (m1 `advise.py` stance, governance [09] §6.2.2
  — recommend / explain / human approves), named by the rule that
  fired, citing the event ids it derives from. Sidecars mirror S3:
  `run/recommendations.jsonl` + `recommendations-report.json`,
  `sim-run/` likewise; derived id space `ADV-nnnnnn` (can never collide
  with EV-/SIM-/DEV-). CLI asserts the canonical log's sha256 before ==
  after its own run.
- **Planted failure history (gate):** the rules are judged against real
  seeded runs, not synthetic rows — injection scenarios through the
  physical process engine (count_shortfall, ts_desync) and the DES
  engine, what-if runs through the menu. Test-gated: all three rules
  fire somewhere in the planted history (no dead templates); every
  recommendation's evidence ids exist in the log it derives from; the
  recommendation text carries the finding's numbers (+15.0 min, 135 →
  150 for the bottleneck's quality station). A clean contract run on
  either lane produces **zero** recommendations — a clean run is a
  fixture, not a failure history.
- **ML seam (documented, not built):** ROADMAP 4.4 — ML only after
  failure history exists, which we don't have yet; one clean contract
  plus injected scenarios is a test fixture, and a ranker trained on
  fixtures is how PoCs get laughed at. The seam is `recommend()`'s
  boundary: an ML ranker consumes the same findings and emits the same
  ADVISORY recommendations; nothing downstream changes. Proven
  structurally, not just prose: an AST whitelist on `predictive.py`'s
  imports (stdlib + the S3 detectors, nothing else) — no ML library, no
  store, no adapter, no network, so there is no write-back path from
  this layer even by accident.
- **Sidecar dump (gate evidence):** bottleneck history through
  `m5-predictive --lane sim` → 5 recommendations
  (`dwell_deviation=5`), all ADVISORY, e.g.
  `ADV-000001 … inspect the quality station before the next batch —
  dwell ran +15.0 min past plan (135 -> 150 min) … | evidence:
  ['SIM-000238']` (dump kept in `/tmp/opencode/m5-s4-evidence/`,
  transcripts never committed). Clean lanes on the CLI → `none` /
  `0 recommendation(s)` — the quiet is the contract working.
- **pytest 5/5 green** (`tests/test_s4.py`, full suite 27/27, 0.44s) —
  no mocks, no network.

### Exit test — whole app (2026-12-27)

- **`viewer.py`: the m3 port, to this log dialect.** m3's viewer renders
  camera perception (EncodedImage + Boxes2D + floor reprojection); this
  corpus has no cameras, so the port carries m3's *discipline* onto the
  surfaces this log supports — nothing drawn that the log does not say:
  * **Line** (static): the seven contract stations in process order from
    process.py's clock schedule. Station x is a layout schematic, the
    dot y-jitter a deterministic spread of entity ids — both documented
    in the module docstring, not hidden (m3's floor honesty rule).
  * **Entity traffic**: `entity_created` plants a dot at its creation
    station, `entity_step_passed` moves it (rerun entity-path semantics:
    same path over time = the dot moves). Colour from the log's own
    `kind` field; unknown kind → grey. Scrub the timeline and the
    bottleneck reproduces as congestion — dots pile up at the starved
    station while the queue forms.
  * **Count boundaries**: each `count_checked` logs a `Scalars` figure.
  * **Deviations panel**: `deviation.analyze` — the S3 detectors, the
    single source of truth the CLI uses, no second implementation —
    rendered as markdown: plan-vs-actual per station + every finding
    with its evidence ids + the stance line.
  * Read-only by construction; the only artifact is the `.rrd` you point
    `--save` at. Dep: `rerun-sdk==0.47.*`, viewer layer only (m3
    precedent comment in pyproject); the engine stays stdlib-only.
- **Gate 1 — the bottleneck reproduces in the viewer:**
  `m5-viewer --run-dir sim-run/whatif-bottleneck --lane sim --save` →
  `[viewer] lane=sim events=263 entities=54 boundaries=7 findings:
  dwell_deviation=5` and a 291 KB headless recording (transcript:
  `/tmp/opencode/m5-exit/exit-transcript.txt`). The clean sim lane
  replays the same way with `findings: none` — the quiet is the
  contract working, in the viewer too.
- **Gate 2 — the detectors flag it in the sim log:** the same log
  through the S3 scan: DEV-000001…5, all `dwell_deviation` warn —
  quality 135.0→150.0 (+15.0, the fault), cut +14.1, canning +14.1,
  packing +9.6, loading +9.6 — each citing its own SIM- evidence id,
  plan source "clean sim schedule (contract-determined)".
- **Gate 3 — the physical log is byte-identical afterwards:** sha256
  `2a50445c…d6d40` before == after both viewer replays (diff clean,
  transcript above). The sacred log survived the whole milestone
  untouched: every S1–S4 run and the exit test gated it.
- **pytest 6/6 green** (`tests/test_viewer.py`, full suite 33/33,
  0.57s) — m3's viewer-test pattern (no recording stream in tests,
  real `replay()`, `rr.log`/`rr.set_time` captured): the panel names
  the bottleneck with SIM- evidence, summary counts are derived from
  the log (every entity the log names gets a dot — none invented, none
  dropped), the clean lanes' panels say "no deviations", a missing log
  fails loudly. The panel markdown is a pure function of the S3 report.
- **Evidence criterion (m4 precedent, box left unticked with note):**
  canonical + sim logs and sidecars are regenerable by design —
  m5's committed `.gitignore` keeps them out and the verification log
  carries their digests; gate transcripts live in `/tmp/opencode/`;
  `assets/` is Mike's, recordings are his to cut.

Gate status: **EXIT TEST VERIFIED — milestone 5 complete.**

---

## Review verification + fixes — `REVIEW.md` (unattended hardening pass)

Every claim re-checked with tool output before any code moved; every
confirmed defect fixed with a regression test. Transcripts in
`/tmp/opencode/m5-review/`.

### Claims verified (evidence, not vibes)

| Claim | Verdict | How verified |
| --- | --- | --- |
| Suite 33 passed, real files, no mocks | ✅ | `uv run pytest tests/` at review time: 33 passed |
| Adapter byte-identical to m3, zero truncate sites | ✅ | diff vs m3: prog-name only; grep confirmed no `_truncate_uncommitted_tail` in this copy while m6's has it (2 sites) |
| Torn tail fuses into the next append | ✅ mechanism | m6's chaos `torn_tail` scenario proved the fusion on real files; m5's adapter shares the write seam (`open("a")`, no EventStore heal on the write path) |
| `recommend()`'s `lane` param is dead | ✅ | body read end-to-end: never referenced; caller at predictive.py:114 passes it; report's `"lane"` comes from `analyze()` |
| Sacred-log guard is a bare `assert` | ✅ | deviation.py:346 / predictive.py:183 — `assert before == after`, stripped under `python -O` |
| Oracle sha256 pin test-gated | ✅ | `test_viewer.py` ORACLE_SHA256; sha re-checked at fix time: `2a50445c…d6d40` intact before and after every change |
| tz-aware stamps everywhere | ✅ | `+00:00` confirmed in lane logs; no naive/aware fault line here |

### Fixes shipped (one regression test each)

- **adapter torn tail** (the High): m6's `_truncate_uncommitted_tail`
  backported — `_resume_from_log` cuts any unterminated tail before
  the first append, so a crash-restart can never fuse debris into the
  next committed record (silent evidence loss, gone). WAL recovery,
  not rewriting committed data; readers keep quarantining as defense
  in depth. — `test_s1.py`.
- **sacred-log guard survives `-O`**: shared
  `deviation.require_log_untouched(lane, before, after, operation)`
  raising `RuntimeError` — an assert that evaporates under a flag is
  the review's exact words, and it was right. Both CLI loops (deviation
  + predictive) now call it. — `test_s3.py`: direct refusal test PLUS
  a subprocess-under-`python -O` proof that the guard still fires when
  every assert would have vanished.
- **dead `lane` parameter dropped** from `recommend()` and its caller;
  the docstring now says what the advice is keyed on (finding kind),
  instead of the signature promising lane scoping the body never
  delivered.

### Suite + live checks

- `uv run pytest tests/` — **36 passed** (33 pre-review + torn-tail +
  2 guard tests).
- Live CLI smoke through the NEW guard: `m5-deviation` and
  `m5-predictive` both ran both lanes, wrote sidecars, and the oracle
  sha256 is `2a50445c…d6d40` after — **ORACLE INTACT**.
- No HTTP surface, no deploy dir: the m4/m6 404-trap class does not
  apply to this lane (review's own scope note, confirmed).

Gate status: **REVIEW FIXES VERIFIED — suite 36/36, oracle intact.**
