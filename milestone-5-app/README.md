# milestone-5-app — The Sim Lane

**Status: built and verified.** All four gates (S1–S4) plus the exit test and
the REVIEW verification pass, each with tool-output evidence in
[MISSION.md](MISSION.md). Suite: **36 passed** (`uv run pytest tests/ -q`, no
network, no mocks). Evidence artifacts regenerate under `run/` and `sim-run/`
(gitignored).

**What-if without contaminating what-did.** A discrete-event simulation
lane that runs on a separate log (`sim-run/events.jsonl`,
`source: "sim"`, its own `SIM-` id space): forward simulation of
what-if scenarios (bottleneck, machine down, demand spike) over the same
asset model and process contract as the physical lane, plan-vs-actual
deviation on the existing dwell/drift detectors, and rules-first
predictive maintenance — dwell anomalies, ts-regression, count drift —
with ML documented as a later seam, not built.

The physical log is sacred: the sim lane never writes to it, and its
sha256 is identical before == after any sim run (test-gated, digest
pinned). Sim is a pure function of (seed, scenario) — deterministic,
byte-for-byte replayable, scrub-safe, no wall clock anywhere in the
lane. Predictive recommendations are ADVISORY only; a human approves.
The scenario menu is grounded in AMS 300-1's four engineering-problem
types; the detector trio comes from the erp/m1 anomaly corpus.

Everything here honours the milestone-1/3/4 discipline: the canonical
log is append-only and never mutated, the sim lane is a **consumer** of
the log contract (never its author — the canonical log is the model, the
engine is the consumer), tests use no mocks and no network, and the
ported core (registry/store/adapter/lifecycle/health/process) arrives
from milestone-3-app unchanged except package names — the ported suite
is the contract against drift. The plant is never named: **Food
Processing Plant** only.

**Gates, evidence, and deviations live in [MISSION.md](MISSION.md)** —
that file is the build spec and the verification log; this README points
at its goals, it does not restate them.

## Roadmap fit

Covers [ROADMAP](../ROADMAP.md) **Stage 4** — exact mapping, no deviations:

| ROADMAP item | Gate | Where |
|---|---|---|
| 4.1 discrete-event sim on a separate log | S1 | `sim/engine.py` — `source: "sim"`, `SIM-` id space, physical log sha256-gated sacred |
| 4.2 what-if = forward simulation | S2 | `sim/whatif.py` — AMS 300-1-grounded menu; faults live in the report, not the log |
| 4.3 plan-vs-actual deviation | S3 | `deviation.py` — dwell / ts-regression / count-drift, per-lane sidecars, no cross-contamination |
| 4.4 rules-first predictive maintenance | S4 | `predictive.py` — seed rules fire on planted history; ADVISORY-only sidecars; ML a documented seam (AST-proven) |

Exit test: the sim bottleneck **reproduces in the viewer** as congestion +
dwell findings citing `SIM-` rows, and the physical log comes out
byte-identical.

## Dependencies

Two (rationale commented in `pyproject.toml`):

- `paho-mqtt>=2,<3` — ported: the adapter's MQTT shell. The sim lane itself
  is **stdlib-only** — simulation is pure functions of (seed, scenario), no
  network, no wall clock.
- `rerun-sdk==0.47.*` — **viewer layer only** (exit test). Nothing in the sim
  lane imports rerun; the engine stays stdlib-only.

## Quickstart

    uv sync --group dev
    uv run pytest tests/            # 36 passed — no network, no mocks

    uv run milestone-5-app          # physical lane: one cycle, sacred log
    uv run m5-sim                   # sim lane: clean baseline -> sim-run/
    uv run m5-whatif                # forward sim: bottleneck / machine down / demand spike
    uv run m5-deviation             # plan-vs-actual on the dwell/drift detectors
    uv run m5-predictive            # rules-first recommendations (ADVISORY)
    uv run m5-viewer --run-dir sim-run --lane sim   # replay a lane in Rerun (--save = headless record)
    uv run m5-health                # ported: the health doc

## Architecture

Two lanes, one contract. The physical lane (`run/`) writes the canonical
log; the sim lane (`sim-run/`) consumes the same log *contract* and writes
only its own `source: "sim"` events in its own `SIM-` id space. Derived
output (deviations, recommendations) goes to per-lane sidecars — a sim
finding never cites a physical row and vice versa.

### Modules

| Module | Role |
|---|---|
| `sim/engine.py` | Discrete-event simulation engine — the sim lane (S1): separate log, own id space, physical log untouched |
| `sim/whatif.py` | Forward simulation for what-if scenarios (S2): faults in the report, not the log; deterministic replay |
| `deviation.py` | Plan-vs-actual deviation (S3, ROADMAP 4.3): the erp/m1 anomaly trio, adapted — dwell, ts-regression, count drift |
| `predictive.py` | Rules-first predictive maintenance (S4): seed rules on planted history; ADVISORY-only; ML a documented seam |
| `viewer.py` | Replay a lane's log into Rerun (exit test — whole app) |
| `adapter.py`, `emulator.py`, `lifecycle.py`, `health.py`, `process.py`, `quality.py`, `scenarios.py`, `store.py`, `registry.py`, `motion.py`, `zones.py` | Ported m3/m4 core, unchanged except package names — the physical lane stays byte-identical to the m3 oracle |

## Evidence

`run/` and `sim-run/` artifacts are gitignored — they regenerate from the
commands above; the recorded verification lives in [MISSION.md](MISSION.md).

| Artifact | Shape | What it shows |
|---|---|---|
| `run/events.jsonl` | 263 events / 66,519 B | The physical lane — **byte-identical to the m3 oracle** (same digest the sha256 gate pins) |
| `sim-run/events.jsonl` | sim baseline | The clean sim baseline — `source: "sim"`, `SIM-` ids only |
| `sim-run/whatif-{bottleneck,machine_down,demand_spike}/` | events.jsonl + report.json each | Forward-sim runs: the fault lives in the report, the log stays clean |
| `sim-run/deviations.jsonl` + `deviation-report.json` | per-lane sidecar | Plan-vs-actual on the anomaly trio |
| `sim-run/recommendations.jsonl` + `recommendations-report.json` | ADVISORY sidecar | Rules-first recommendations — a human approves, always |

## Screenshots

The viewer replaying the `whatif-bottleneck` what-if on the sim lane:

```bash
uv run m5-viewer --run-dir sim-run/whatif-bottleneck --lane sim
```

Scrub the timeline and the fault plays out — quality starves, the queue
builds, and the Deviations panel names every slip, each finding citing the
`SIM-` rows it derives from.

![The line at rest — seven contract stations, the twin's stage](assets/milestone-5-line_01.png)

*07:12 — the stage: seven contract stations (receiving → quality → cut →
canning → packing → loading → dock), the line just initialized, nothing
queued. The fault has not bitten yet (it starts at 08:10).*

![The bottleneck bites — units stack where quality is starved](assets/milestone-5-line_05.png)

*08:31 — quality runs at a quarter rate inside the fault window (08:10–08:40);
entity dots stack up as the queue cannot clear. The first dwell deviation
fires at 08:30 — this is the congestion the exit test asks for.*

![The twin names it — five dwell deviations, each citing its evidence rows](assets/milestone-5-deviation_01.png)

*End of timeline — the Deviations panel: plan-vs-actual (quality
**135.0 → 150.0, +15.0 min**) and five `dwell_deviation` findings, each
citing the `SIM-` evidence rows it came from (`SIM-000238`, `SIM-000241`,
`SIM-000245`, `SIM-000255`, `SIM-000258`). A read-only shadow — the twin
names the evidence; a human decides what it means.*

The sacred-log gate — physical `run/events.jsonl` sha256 identical before and
after every sim run — is test-gated and digest-pinned rather than screenshotted;
see [Conventions](#conventions) and [Tests](#tests).

## Conventions

- The physical log is sacred: sha256 before == after, test-gated, digest pinned.
- Sim is a pure function of (seed, scenario): deterministic, byte-for-byte
  replayable, no wall clock anywhere in the lane.
- `SIM-` ids and `source: "sim"` are mandatory — a sim row is always nameable.
- Faults go in reports, never in logs; recommendations are ADVISORY only.
- No mocks, no network in tests; real files, real digests.
- The plant is never named: **Food Processing Plant** only.
- Mike's screenshots: `assets/`, as-is.

## Tests

`test_s1` … `test_s4` + `test_viewer` — one file per gate plus the exit test.

    uv run pytest tests/ -q    # 36 passed
