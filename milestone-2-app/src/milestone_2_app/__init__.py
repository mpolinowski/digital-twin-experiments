"""milestone-2-app — Food Processing Plant digital shadow.

CLI: run one order-to-cash cycle through the plant, optionally with an
injected anomaly (MISSION M2 seeded failure injections) and/or a watchdog
scan afterwards (M3 cross-step detection).

    milestone-2-app                      # clean cycle
    milestone-2-app --inject mislabel    # seeded anomaly at the canning gate
    milestone-2-app --inject discolouration_lot --seed 7 --run-dir run-m2
    milestone-2-app --inject ts_desync --run-dir run-m3 --scan
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import scenarios
from .process import run_cycle, run_happy_cycle
from .store import Store


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="milestone-2-app",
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
    parser.add_argument("--scan", action="store_true",
                        help="after the cycle, run one cross-step watchdog "
                             "scan (M3) and report new findings")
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
    if args.scan:
        from .watchdog import scan_once
        findings = scan_once(store)
        summary["watchdog_findings"] = [
            {"finding_id": f["finding_id"], "escalation_id": f["escalation_id"],
             "kind": f["kind"], "severity": f["severity"],
             "sentence": f["sentence"]}
            for f in findings
        ]
    store.close()
    print(json.dumps(summary, indent=2, sort_keys=True))


__all__ = ["main", "run_cycle", "run_happy_cycle", "Store", "scenarios"]