"""milestone-3-app — The Honest Listener.

Scoped port of the milestone-1 plant core (process, store, zones, motion)
plus the m3 ingestion stack: MQTT adapter, source lifecycle, health, and
camera-as-sensor perception.

L1 entry point — run one canonical shift through the ported cycle and print
the reconciliation summary. Before the run is declared done, the log is
validated against the declared asset model (``registry.py``): a cycle that
violates the model is a broken cycle, not a shipped one.

    milestone-3-app                      # clean cycle
    milestone-3-app --inject mislabel    # seeded anomaly at the canning gate
    m3-registry --dump                   # the declared asset model as JSON
    m3-registry --validate run/events.jsonl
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
        prog="milestone-3-app",
        description="Run one order-to-cash cycle through the plant digital "
                    "shadow and print the reconciliation summary.")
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

    # L1 contract: everything the ported core emits must satisfy the declared
    # asset model. Validate before declaring the shift done — the log is the
    # source of truth, the registry is the contract it must honour.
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