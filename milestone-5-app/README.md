# milestone-5-app — The Sim Lane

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

    uv sync --group dev
    uv run pytest tests/            # no network, no mocks
    uv run milestone-5-app          # physical lane: one cycle, sacred log
    uv run m5-sim                   # sim lane: clean baseline -> sim-run/
    uv run m5-whatif                # forward sim: bottleneck / machine down / demand spike
    uv run m5-deviation             # plan-vs-actual on the dwell/drift detectors
    uv run m5-predictive            # rules-first recommendations (ADVISORY)
    uv run m5-viewer --run-dir sim-run --lane sim   # replay a lane in Rerun (--save = headless record)