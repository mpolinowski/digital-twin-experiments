"""milestone-5-app — The Sim Lane (Stage 4).

**What-if without contaminating what-did.** A discrete-event simulation
lane runs on a separate log (``sim-run/events.jsonl``, ``source: "sim"``,
its own event-id space) while the physical log stays sacred — byte-identical
before == after any sim run, sha256-gated. Forward simulation for what-if
scenarios (the seeded scenario factory extended from injection-tests to
full-run sim), plan-vs-actual deviation on the existing detectors, and
rules-first predictive maintenance. ML only after failure history exists.

The ported core (registry, store, adapter, lifecycle, health, process,
zones, motion, quality, scenarios) arrives from milestone-3/4-app
unchanged except package/probe names — the physical lane's contract
against drift is that a clean run regenerates the committed log
byte-for-byte. Everything sim-specific is genuinely new and lives in
``sim/``, ``deviation.py`` and ``predictive.py``.

Stance: read-only digital shadow. The sim lane is a consumer of the model
substrate (the canonical log contract), kept out of the physical log —
the canonical log is the model; the simulation engine is a consumer.

Data-factory entry point (the physical lane, ported):

    milestone-5-app                       # clean cycle -> run/
    milestone-5-app --scenario mislabel   # seeded anomaly
    m5-registry --dump                    # the declared asset model as JSON
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import registry, scenarios
from .process import run_cycle
from .store import Store


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="milestone-5-app",
        description="Run one order-to-cash cycle through the plant digital "
                    "shadow and print the reconciliation summary. The "
                    "physical log; the sim lane lives in sim/ and whatif.py.")
    parser.add_argument(
        "--inject", choices=scenarios.INJECTIONS + scenarios.CROSS_STEP_INJECTIONS,
        default=None,
        help="run with an injected anomaly (seeded failure injection)")
    parser.add_argument(
        "--scenario", choices=scenarios.ALL_SCENARIOS, default=None,
        help="run a named scenario (clean by default; includes the test seams)")
    parser.add_argument("--seed", type=int, default=42,
                        help="rng seed for the CV/OCR simulation (default 42)")
    parser.add_argument("--run-dir", default="run",
                        help="where plant.db + events.jsonl land (default: run)")
    args = parser.parse_args(argv)

    scenario = args.inject or args.scenario or "clean"
    run_dir = Path(args.run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    store = Store(run_dir / "plant.db", run_dir / "events.jsonl")

    # A cycle writes one order per run; refuse to collide with an existing one.
    if store.query("SELECT COUNT(*) AS n FROM orders")[0]["n"] > 0:
        store.close()
        raise SystemExit(
            f"{run_dir} already contains a cycle — use a fresh --run-dir.")

    summary = run_cycle(store, scenario=scenario, seed=args.seed)

    # The physical lane's contract: everything the ported core emits must
    # satisfy the declared asset model. Validate before declaring the shift
    # done — the log is the source of truth, the registry is the contract.
    report = registry.validate_log(store.events_path)
    summary["registry_version"] = registry.REGISTRY_VERSION
    summary["registry_violations"] = report["violations"]
    store.close()
    if report["violations"] or report["undeclared_types"]:
        raise SystemExit(
            f"registry violations in {store.events_path}: "
            f"{report['violations'][:5] or report['undeclared_types']}")
    print(json.dumps(summary, indent=2, sort_keys=True))


__all__ = ["main", "run_cycle", "Store", "registry", "scenarios"]