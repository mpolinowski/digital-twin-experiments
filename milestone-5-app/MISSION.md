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

- [ ] `sim/engine.py`: discrete-event engine consuming the same asset model +
      process contract; writes `sim/events.jsonl` with `source: "sim"` + **own
      event-id space**.
- [ ] **Physical log is sacred:** test — sha256 of the physical log before == after
      any sim run (m1's replay read-only discipline).
- [ ] Sim events never enter the physical log, untagged or otherwise.
- Gate: test output (id-space separation, physical-log byte-identity)

### S2 — What-if = forward simulation (4.2)

- [ ] `sim/whatif.py`: extends the seeded scenario factory (`scenarios.py` —
      injection-tests → **full-run simulation**): seed a scenario (bottleneck,
      machine down, demand spike) → simulate a full shift → same backend,
      different source.
- [ ] Scenario menu grounded in AMS 300-1's four engineering-problem types.
- [ ] Deterministic: same seed + scenario reproduces the same sim log
      byte-for-byte.
- Gate: test output (scenarios reproduce deterministically, seeded)

### S3 — Plan-vs-actual deviation (4.3)

- [ ] `deviation.py`: expected-vs-actual on the existing dwell/drift detectors
      (anomaly trio pattern); plan = expected schedule from the process contract;
      deviation events + deviation report (sidecar, read-only).
- [ ] Sim-vs-actual comparison: the same detector flags the sim log and the
      physical log, separately — no cross-contamination.
- Gate: test output (deviations flagged on a sim-vs-actual comparison)

### S4 — Rules-first predictive maintenance (4.4)

- [ ] `predictive.py`: **dwell anomaly, ts-regression, count drift** as the seed
      rules (anomaly.py patterns); rule → recommendation sidecar (ADVISORY only,
      human approves — m1 `advise.py` stance).
- [ ] Rules fire on planted failure history (seeded), named with evidence.
- [ ] **ML documented as a later seam, not built** — only after failure history
      exists, which we don't have yet (ROADMAP 4.4).
- Gate: test output (seed rules fire on planted history) + recommendation sidecar
  dump

## Exit test (whole app)

- [ ] A simulated bottleneck scenario reproduces in the viewer.
- [ ] The detectors flag it in the **sim** log.
- [ ] The **physical log is byte-identical** afterwards.

## Success criteria (whole app)

- [ ] DES engine on a separate log; physical log sacred (S1).
- [ ] What-if = forward simulation, deterministic, seeded (S2).
- [ ] Plan-vs-actual deviation on the existing detectors, sim and physical flagged
      separately (S3).
- [ ] Rules-first predictive maintenance; ML a documented seam (S4).
- [ ] pytest green at every phase; read-only invariant never broken.
- [ ] Evidence committed: canonical + sim logs, sidecars, Mike's recordings →
      `assets/`.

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

Gate status: **OPEN** — awaiting S1 (and the build-vs-present decision).
