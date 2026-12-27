"""Forward simulation for what-if scenarios (S2, MISSION 4.2).

**What-if = forward simulation, not prediction.** The seeded scenario
factory (``scenarios.py``) grew injections for the detector tests; this
module grows them into full-run simulation: seed a scenario (bottleneck,
machine down, demand spike) -> simulate a full shift through the same
engine, the same backend gates, the same asset model -> different source,
same log contract. The physical log is never opened; each scenario
writes its own lane under ``sim-run/whatif-<name>/`` (log + report).

The menu is grounded in AMS 300-1's four engineering-problem types —
process specification / micro-planning / re-design / plant design.
Three map to runnable scenarios; the fourth (plant design: line layout,
capacity expansion, multi-line) is the menu's boundary — the engine
models one line of single-server stations, and multi-line simulation is
out of scope (MISSION). The seam is documented, not faked.

Determinism: every run is a pure function of (seed, scenario, faults,
order) — same seed + scenario reproduces the same log byte-for-byte
(test-gated). Reports cite the events they derive from (motion honesty):
the impact section names the SIM- ids that show it. Faults live in the
report, never in the log — the log carries the consequences.
"""
from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

from .engine import (LINE_START_MIN, Fault, OrderSpec, SimEngine,
                     write_sim_log)

# --- AMS 300-1's four engineering-problem types (the menu's frame) ----------
AMS_PROBLEM_TYPES = {
    "process_specification": (
        "Can the specified process meet the demand — as specified, "
        "without re-specification?"),
    "micro_planning": (
        "Where does capacity bind, and what does the queue tell the "
        "scheduler?"),
    "re_design": (
        "What happens to flow when a resource is lost — redundancy, "
        "buffering, maintenance?"),
    "plant_design": (
        "Line layout, capacity expansion, multi-line — the engine "
        "models one line of single-server stations; this type is the "
        "menu's boundary, documented as a seam (MISSION: out of scope), "
        "not faked as a scenario."),
}


@dataclass(frozen=True)
class WhatIf:
    """One what-if scenario: a named preset of faults + order spec."""
    key: str
    label: str
    ams_problem_type: str
    question: str
    faults: tuple[Fault, ...]
    order: OrderSpec | None = None   # None -> the contract's order


# --- the menu (the gate's three scenarios, AMS-grounded) ---------------------
SCENARIOS: dict[str, WhatIf] = {
    "bottleneck": WhatIf(
        key="bottleneck",
        label="Inspection bottleneck — quality station at a quarter "
              "rate for 30 min from line start (CAM-224-style)",
        ams_problem_type="micro_planning",
        question="Where does capacity bind when inspection slows — and "
                 "how long does the queue grow while it does?",
        faults=(Fault("quality", "slow", LINE_START_MIN,
                      LINE_START_MIN + 30.0, factor=0.25),),
    ),
    "machine_down": WhatIf(
        key="machine_down",
        label="Label applicator down — canning station stopped for "
              "30 min, from just after line start",
        ams_problem_type="re_design",
        question="What happens to flow when a station is lost for half "
                 "an hour — buffering, queue, recovery?",
        faults=(Fault("canning", "down", LINE_START_MIN + 2.0,
                      LINE_START_MIN + 32.0),),
    ),
    "demand_spike": WhatIf(
        key="demand_spike",
        label="Demand spike — double the order (8 boxes out, 48 cans, "
              "48 pineapples, 4 farm boxes in)",
        ams_problem_type="process_specification",
        question="Can the specified process meet double demand — as "
                 "specified, without re-specification?",
        faults=(),
        order=OrderSpec(qty_boxes_out=8),
    ),
}


# --- citations (motion honesty: the report names the events it reads) --------
def _first_last(events: list[dict], pred) -> list[dict]:
    hits = [e for e in events if pred(e)]
    if not hits:
        return []
    return [hits[0]] if len(hits) == 1 else [hits[0], hits[-1]]


def _citations(key: str, events: list[dict]) -> list[dict]:
    """The SIM- ids that show this scenario's impact — the report's
    evidence rows, not verdicts."""
    def insp(step):
        return lambda e: (e["type"] == "inspection_recorded"
                          and e["payload"].get("step") == step)

    def count(step):
        return lambda e: (e["type"] == "count_checked"
                          and e["payload"].get("step") == step)

    rows: list[dict] = []
    if key == "bottleneck":
        rows += [{"event_id": e["event_id"], "type": e["type"],
                  "shows": "quality inspection inside the fault window "
                           "(dwell stretched)"}
                 for e in _first_last(events, insp("quality"))]
    elif key == "machine_down":
        rows += [{"event_id": e["event_id"], "type": e["type"],
                  "shows": "canning inspection across the outage "
                           "(queue grew, then drained)"}
                 for e in _first_last(events, insp("canning"))]
    elif key == "demand_spike":
        rows += [{"event_id": e["event_id"], "type": e["type"],
                  "shows": "the order that scaled the chain"}
                 for e in events if e["type"] == "order_placed"]
    rows += [{"event_id": e["event_id"], "type": e["type"],
              "shows": "count boundary reconciling the scaled/shifted "
                       "line"}
             for e in _first_last(events, count("canning"))]
    rows += [{"event_id": e["event_id"], "type": e["type"],
              "shows": "cycle close — the anchor the dock appointment "
                       "measured against"}
             for e in events if e["type"] == "cycle_closed"]
    return rows


# --- run + report ------------------------------------------------------------
def run_scenario(key: str, *, seed: int, run_dir: str | Path,
                 scenario_root: str = "sim-run") -> dict:
    """Run one what-if scenario end-to-end: full shift, own lane,
    report sidecar citing the events it derives from."""
    spec = SCENARIOS[key]
    engine = SimEngine(seed=seed, scenario="clean",
                       faults=spec.faults,
                       order=spec.order or OrderSpec())
    events = engine.run()
    summary = engine.summary()

    lane = Path(run_dir) / scenario_root / f"whatif-{key}"
    log_path = write_sim_log(events, lane / "events.jsonl")
    report = {
        "scenario": key,
        "label": spec.label,
        "ams_problem_type": spec.ams_problem_type,
        "question": spec.question,
        "seed": seed,
        "faults": [f.__dict__ for f in spec.faults],
        "order": summary["order"],
        "summary": summary,
        "citations": _citations(key, events),
        "log": str(log_path),
        "stance": "what-if is forward simulation; the log carries the "
                  "consequences, the report names the faults; a human "
                  "decides what they mean.",
    }
    (lane / "report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n")
    return report


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="m5-whatif",
        description="Forward simulation for what-if scenarios (AMS "
                    "300-1 grounded menu). Writes sim-run/whatif-<name>/"
                    "events.jsonl + report.json per scenario. The "
                    "physical log is never opened.")
    parser.add_argument("--scenario", choices=sorted(SCENARIOS),
                        help="run one scenario (default: all)")
    parser.add_argument("--all", action="store_true",
                        help="run every scenario in the menu")
    parser.add_argument("--seed", type=int, default=42,
                        help="rng seed (default 42; same seed + scenario "
                             "=> same bytes)")
    parser.add_argument("--run-dir", default=".",
                        help="project root holding sim-run/ (default: .)")
    parser.add_argument("--list", action="store_true",
                        help="print the menu and exit")
    args = parser.parse_args(argv)

    if args.list:
        for key, spec in SCENARIOS.items():
            print(f"{key:15s} [{spec.ams_problem_type}] {spec.label}")
        print("\nAMS 300-1 problem types (the menu's frame):")
        for name, meaning in AMS_PROBLEM_TYPES.items():
            print(f"  {name}: {meaning}")
        return

    keys = sorted(SCENARIOS) if (args.all or not args.scenario) \
        else [args.scenario]
    for key in keys:
        report = run_scenario(key, seed=args.seed, run_dir=args.run_dir)
        s = report["summary"]
        print(f"{key}: {s['events_logged']} events, "
              f"closed {s['cycle_closed_at']}, "
              f"exceptions {s['exceptions']['escalations_opened']} "
              f"esc / {s['exceptions']['disposals']} disp -> "
              f"{report['log']}")


__all__ = ["SCENARIOS", "AMS_PROBLEM_TYPES", "WhatIf", "run_scenario",
           "main"]