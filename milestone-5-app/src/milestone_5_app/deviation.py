"""Plan-vs-actual deviation — the erp/m1 anomaly trio, adapted (S3, 4.3).

**Expected-vs-actual on the existing detectors.** The anomaly trio from
the erp/m1 corpus is dwell, ts-regression, and count drift; this module
runs all three against the log contract, each lane against its own
plan. Pure stdlib, read-only: findings go to derived sidecars
(``run/deviations.jsonl`` + ``deviation-report.json`` for the physical
lane, ``sim-run/`` for the sim lane) and the canonical log is never
mutated — sha256-gated, same discipline as the anomaly corpus.

The trio, mapped to this log dialect
------------------------------------
dwell_deviation   a station's count boundary completes later than the
                  plan's contract window. Plan source differs per lane:
                  the physical plan is the process contract itself
                  (process.py's clock schedule, cited below); the sim
                  plan is the clean sim's own schedule (derived by
                  running the clean engine — pipelining is the model,
                  not drift; S2 verification log).
ts_regression     entity timestamps go backwards in log order (the erp
                  pattern, kept verbatim) OR a child entity is created
                  before its parent completed the step that makes it —
                  the cross-entity form the ts_desync injection
                  actually takes in this dialect (the erp corpus calls
                  it "the watchdog's cross-entity timing check"). The
                  per-entity branch is unreachable from the current
                  engine's injections; it is kept because the scan is
                  one code path and the corpus pattern is the contract.
count_drift       a count boundary's counted != expected — the plan
                  said N, the log counted M. The process answers a
                  shortfall with the spare-draw machinery; this
                  detector just reads the gap out of the log.

Why no dock/close drift finding: the dock appointment (230) and the
tail (+15 shipped, +16 close) are fixed contract anchors that ABSORB
line slip — S2 measured every what-if scenario closing on schedule. A
drift detector on those anchors would be dead code; the report
summarises the close time instead of flagging it.

Motion honesty: every finding cites the events it derives from
(``evidence`` — EV-/SIM- ids, never verdicts without rows). Findings
carry their own derived id space (``DEV-nnnnnn``, per lane scan) so
reports and tests can cite findings; DEV- can never collide with the
canonical EV-/SIM- spaces.

No cross-contamination: ``scan_lane`` is pure per lane — same detector
code, lane-specific plan, lane-specific sidecar. The physical sidecar
only ever cites EV- ids, the sim sidecar only SIM- ids (test-gated).
"""
from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from .process import BASE_TIME

EPS_MIN = 1e-6          # float-noise guard; contract windows are exact

# --- the plan (expected schedule from the process contract) ------------------
# Minutes from BASE_TIME, process.py's clock schedule, step by step:
#   receiving count 125 (_step_receiving), quality 130 (set), cut 136
#   (advance 5 + 1), canning 142 (advance 5 + 1), packing 160 (3 min/box
#   x 4 + 1), loading 166 (advance 5 + 1), shipped 245 (set), close 246.
CONTRACT_PLAN_MIN: dict[str, float] = {
    "receiving": 125.0, "quality": 130.0, "cut": 136.0, "canning": 142.0,
    "packing": 160.0, "loading": 166.0, "shipped": 245.0,
    "cycle_closed": 246.0,
}
CONTRACT_PLAN_SOURCE = "process contract (process.py clock schedule)"


@dataclass(frozen=True)
class Finding:
    deviation_id: str
    lane: str               # physical | sim
    kind: str               # dwell_deviation | ts_regression | count_drift
    severity: str           # warn = act on it; info = watch it
    at: str                 # iso of the actual the finding derives from
    subject: str            # station step, entity id, or count boundary
    expected: float | None  # plan minutes (dwell) or expected count
    actual: float | None    # actual minutes (dwell) or counted
    delta: float | None     # actual - expected (dwell/count)
    detail: str
    evidence: tuple         # the exact event ids the finding derives from


def _t(ts: str) -> datetime:
    return datetime.fromisoformat(ts)


def _minutes(ts: str) -> float:
    return (_t(ts) - BASE_TIME).total_seconds() / 60.0


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def require_log_untouched(lane: str, before: str, after: str,
                          operation: str) -> None:
    """The sacred-log guard: the canonical log must be bit-identical
    before and after a sidecar write.

    Raises RuntimeError, not AssertionError: asserts are stripped under
    ``python -O``, and this guard is the ONLY thing enforcing the
    invariant that makes the sha256 pinning meaningful. A guard that
    evaporates under a flag is a guard that will one day be relied upon
    and not there.
    """
    if before != after:
        raise RuntimeError(
            f"{lane} log mutated during {operation} — sidecar writes must "
            f"never touch the canonical log")


def _records(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines()]


# --- the sim plan: the clean sim's own schedule ------------------------------
def sim_plan(seed: int = 42) -> dict[str, float]:
    """Expected schedule for the sim lane = the clean sim's schedule.

    Derived by running the clean engine, not hand-written: pipelining
    produces fractional completions (cut 136.2) that no one should
    hand-author. The clean schedule is contract-determined (station
    rates come from the contract's windows), not seed-determined — the
    seed drives scores, not the clock; test_s3 pins that.
    """
    from .sim.engine import SimEngine   # local: keeps import light

    engine = SimEngine(seed=seed, scenario="clean")
    events = engine.run()
    return _actuals(events)


def physical_plan() -> dict[str, float]:
    """Expected schedule for the physical lane = the contract itself."""
    return dict(CONTRACT_PLAN_MIN)


# --- actuals from a log -------------------------------------------------------
def _actuals(events: list[dict]) -> dict[str, float]:
    """Completion minutes per contract boundary, from the log itself."""
    out: dict[str, float] = {}
    for ev in events:
        if ev["type"] == "count_checked":
            out[ev["payload"]["step"]] = _minutes(ev["at"])
        elif ev["type"] == "cycle_closed":
            out["cycle_closed"] = _minutes(ev["at"])
    return out


# --- detector 1: dwell (plan-vs-actual) ---------------------------------------
def scan_dwell(events: list[dict], plan: dict[str, float],
               lane: str) -> list[Finding]:
    actuals = _actuals(events)
    findings: list[Finding] = []
    for step in plan:
        if step not in actuals:
            continue    # boundary never reached: a cycle that didn't
                        # close is a health problem, not a deviation
        delta = actuals[step] - plan[step]
        if delta > EPS_MIN:
            ev_id = next(e["event_id"] for e in events
                         if (e["type"] == "count_checked"
                             and e["payload"]["step"] == step)
                         or (e["type"] == "cycle_closed"
                             and step == "cycle_closed"))
            at = next(e["at"] for e in events if e["event_id"] == ev_id)
            findings.append(Finding(
                deviation_id="", lane=lane, kind="dwell_deviation",
                severity="warn", at=at, subject=step,
                expected=plan[step], actual=actuals[step], delta=delta,
                detail=(f"{step} completed at {actuals[step]:.1f} min "
                        f"vs plan {plan[step]:.1f} — {delta:.1f} min "
                        f"behind the {('process contract' if lane == 'physical' else 'clean sim')} schedule"),
                evidence=(ev_id,),
            ))
    return findings


# --- detector 2: ts-regression (ordering) -------------------------------------
def scan_ts_regression(events: list[dict], lane: str) -> list[Finding]:
    findings: list[Finding] = []

    # (a) per-entity timestamps must not go backwards in log order
    #     (the erp pattern, verbatim).
    last: dict[str, dict] = {}
    for ev in events:
        eid = ev["payload"].get("entity_id")
        if not eid:
            continue
        prev = last.get(eid)
        if prev is not None and ev["at"] < prev["at"]:
            findings.append(Finding(
                deviation_id="", lane=lane, kind="ts_regression",
                severity="info", at=ev["at"], subject=eid,
                expected=None, actual=None, delta=None,
                detail=(f"{eid} event at {ev['at']} precedes its previous "
                        f"event ({prev['at']}) — feed ordering broken"),
                evidence=(prev["event_id"], ev["event_id"]),
            ))
        if prev is None or ev["at"] > prev["at"]:
            last[eid] = ev

    # (b) cross-entity: a child must not be created before its parent
    #     completed the step that makes it. This is the shape the
    #     ts_desync injection takes in this dialect (the canning feed's
    #     clock lags the cut station).
    parent_last: dict[str, dict] = {}    # parent id -> last event seen
    violations: list[tuple[dict, dict]] = []
    for ev in events:
        if ev["type"] == "entity_created":
            parent_id = ev["payload"].get("parent_id")
            if parent_id:
                prev = parent_last.get(parent_id)
                created = ev["payload"].get("created_at", ev["at"])
                if prev is not None and _t(created) < _t(prev["at"]):
                    violations.append((prev, ev))
        eid = ev["payload"].get("entity_id")
        if eid:
            cur = parent_last.get(eid)
            if cur is None or ev["at"] > cur["at"]:
                parent_last[eid] = ev
    for parent_ev, child_ev in violations:
        child = child_ev["payload"]["entity_id"]
        parent = child_ev["payload"]["parent_id"]
        findings.append(Finding(
            deviation_id="", lane=lane, kind="ts_regression",
            severity="info", at=child_ev["at"], subject=child,
            expected=None, actual=None, delta=None,
            detail=(f"{child} created at {child_ev['payload'].get('created_at')} "
                    f"before its parent {parent} completed at "
                    f"{parent_ev['at']} ({parent_ev['type']}) — the "
                    f"cross-entity timing the ts_desync injection leaves "
                    f"in the log"),
            evidence=(parent_ev["event_id"], child_ev["event_id"]),
        ))
    return findings


# --- detector 3: count drift (plan-vs-actual counts) ---------------------------
def scan_count_drift(events: list[dict], lane: str) -> list[Finding]:
    findings: list[Finding] = []
    for ev in events:
        if ev["type"] != "count_checked":
            continue
        p = ev["payload"]
        if p["expected"] != p["counted"]:
            findings.append(Finding(
                deviation_id="", lane=lane, kind="count_drift",
                severity="warn", at=ev["at"],
                subject=p["step"], expected=float(p["expected"]),
                actual=float(p["counted"]),
                delta=float(p["counted"] - p["expected"]),
                detail=(f"{p['step']} counted {p['counted']} of "
                        f"{p['expected']} expected — the log carries the "
                        f"shortfall; the process answers it with the "
                        f"spare-draw machinery"),
                evidence=(ev["event_id"],),
            ))
    return findings


# --- the lane scan (one code path for both lanes) ------------------------------
def scan_lane(events: list[dict], plan: dict[str, float],
              lane: str) -> list[Finding]:
    """The trio, in order, over one lane's log. Pure: no I/O, no
    cross-lane reads — the physical scan never sees the sim log."""
    findings = (scan_dwell(events, plan, lane)
                + scan_ts_regression(events, lane)
                + scan_count_drift(events, lane))
    for i, f in enumerate(findings, start=1):
        findings[i - 1] = Finding(**{**asdict(f),
                                     "deviation_id": f"DEV-{i:06d}"})
    return findings


def analyze(log_path: Path, lane: str, plan: dict[str, float]) -> dict:
    """Scan one lane's log and build its report (no writes here)."""
    events = _records(log_path)
    findings = scan_lane(events, plan, lane)
    by_kind: dict[str, int] = {}
    for f in findings:
        by_kind[f.kind] = by_kind.get(f.kind, 0) + 1
    actuals = _actuals(events)
    return {
        "lane": lane,
        "scanned_log": str(log_path),
        "log_sha256": _sha256(log_path),
        "plan": plan,
        "plan_source": (CONTRACT_PLAN_SOURCE if lane == "physical"
                        else "clean sim schedule (contract-determined)"),
        "actuals_min": {k: round(v, 2) for k, v in sorted(actuals.items())},
        "deltas_min": {f.subject: round(f.delta, 2) for f in findings
                       if f.kind == "dwell_deviation"},
        "by_kind": by_kind,
        "findings": [asdict(f) for f in findings],
        "stance": ("plan-vs-actual is a read-only shadow: findings cite "
                   "the events they derive from — evidence rows, not "
                   "verdicts; a human decides what they mean."),
    }


def write_sidecars(out_dir: Path, report: dict) -> tuple[Path, Path]:
    """Fully regenerate the lane's sidecar log + report (derived files;
    the canonical log is never touched)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    log_path = out_dir / "deviations.jsonl"
    lines = [json.dumps(f, sort_keys=True) for f in report["findings"]]
    log_path.write_text("\n".join(lines) + ("\n" if lines else ""))
    report_path = out_dir / "deviation-report.json"
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True)
                           + "\n")
    return log_path, report_path


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="m5-deviation",
        description="Plan-vs-actual deviation on the anomaly trio "
                    "(dwell / ts-regression / count drift). Scans the "
                    "physical log against the process contract and the "
                    "sim log against the clean sim's schedule — same "
                    "detector, separate sidecars, no cross-contamination. "
                    "Read-only: canonical logs are never mutated.")
    parser.add_argument("--lane", choices=("physical", "sim", "both"),
                        default="both", help="which lane to scan")
    parser.add_argument("--run-dir", default=".",
                        help="project root holding run/ and sim-run/")
    parser.add_argument("--seed", type=int, default=42,
                        help="seed for deriving the sim plan (default 42)")
    args = parser.parse_args(argv)

    root = Path(args.run_dir)
    lanes = []
    if args.lane in ("physical", "both"):
        lanes.append(("physical", root / "run" / "events.jsonl",
                      physical_plan(), root / "run"))
    if args.lane in ("sim", "both"):
        sim_log = root / "sim-run" / "events.jsonl"
        if not sim_log.exists():
            if args.lane == "sim":
                parser.error(f"no sim log at {sim_log} — run m5-sim first")
            # --lane both: a missing sim lane is skipped, not fatal
        else:
            lanes.append(("sim", sim_log, sim_plan(seed=args.seed),
                          root / "sim-run"))

    for lane, log_path, plan, out_dir in lanes:
        if not log_path.exists():
            print(f"{lane}: no log at {log_path} — skipped")
            continue
        before = _sha256(log_path)
        report = analyze(log_path, lane, plan)
        sidecar, report_path = write_sidecars(out_dir, report)
        after = _sha256(log_path)
        require_log_untouched(lane, before, after, "sidecar write")
        kinds = ", ".join(f"{k}={v}" for k, v in
                          sorted(report["by_kind"].items())) or "none"
        print(f"{lane}: {kinds} -> {sidecar} + {report_path}")


__all__ = ["Finding", "CONTRACT_PLAN_MIN", "physical_plan", "sim_plan",
           "scan_lane", "analyze", "write_sidecars", "main"]
