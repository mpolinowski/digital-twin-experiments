"""Cross-step watchdog (M3): the only detector that sees across entities,
steps and tables.

Pattern source: netops_iot_alarmserver_agent (checks -> incidents -> sentences)
and erp_p2p_reconciliation_agent (evidence-first anomalies; hard caps).

Every per-step gate in the process is single-entity and single-step, so an
injection that keeps each step internally consistent walks straight through
(see scenarios.CROSS_STEP_INJECTIONS). The watchdog is where that stops:

- ``count_reconciliation``      counts boundaries vs. what the lineage says
- ``lineage_completeness``      orphan parents, incomplete shipped boxes
- ``timing_plausibility``       can-before-cut desyncs, out-of-order steps
- ``telemetry_quality_correlation``
                                cold-store warming <-> quality drift

Checks are READ-ONLY: pure SQL over the store of record, no writes, no event
emission (MISSION: the watchdog never mutates the process state). What it
does write is the findings sidecar — the agent's append-only report path —
and the matching escalation events that page a human.

Dedup: a violation is reported at most once per (kind, subject) pair, ever —
a resolved finding stays resolved (the acknowledged case is closed; if the
same violation reappears after resolution, that is a NEW incident and gets a
new finding only when the dedup record is cleared, which the demo never does).
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from . import quality, sentences
from .process import CANS_PER_BOX
from .store import iter_jsonl

# Correlation thresholds (documented constants, not magic numbers):
#   warming  = last reading at least WARM_RISE_MIN_C above the first, while
#              the whole window stays inside the cold-chain band.
#   drift    = at least DRIFT_UNIT_MIN quality units show sub-scale >= 1.
WARM_RISE_MIN_C = 1.0
DRIFT_UNIT_MIN = 3

# Canonical process step order for the timing check (lower = earlier).
STEP_ORDER = {
    "receiving": 1, "unpack": 2, "quality": 3, "cut": 4,
    "canning": 5, "packing": 6, "loading": 7, "shipped": 8,
}

_STEP_RANK_SQL = (
    "CASE step " + " ".join(f"WHEN '{s}' THEN {r}"
                            for s, r in STEP_ORDER.items()) + " ELSE 99 END"
)


# --------------------------------------------------------------------------
# checks — each returns a list of violation dicts:
#   {"kind", "subject", "check", "severity", "fields", "evidence"}
# evidence carries {"event_ids": [...], "inspection_ids": [...]} so every
# sentence is traceable to the log (MISSION: evidence refs, always).
# --------------------------------------------------------------------------

def check_counts(store) -> list[dict]:
    """Count boundaries that did not reconcile (delta != 0)."""
    violations = []
    rows = store.query(
        "SELECT step, order_id, expected, counted, delta, checked_at, event_id"
        " FROM counts WHERE counted != expected ORDER BY step, order_id"
    )
    for r in rows:
        violations.append({
            "kind": "count_gap",
            "subject": f"{r['order_id']}@{r['step']}",
            "check": "count_reconciliation",
            "severity": "high",
            "fields": {"step": r["step"], "order_id": r["order_id"],
                       "expected": r["expected"], "counted": r["counted"],
                       "delta": r["delta"]},
            "evidence": {"event_ids": [r["event_id"]], "inspection_ids": []},
        })
    return violations


def check_lineage(store) -> list[dict]:
    """Orphan parents and shipped boxes that left incomplete."""
    violations = []
    rows = store.query(
        "SELECT e.entity_id, e.kind, e.order_id, e.parent_id, e.event_id"
        " FROM entities e LEFT JOIN entities p ON e.parent_id = p.entity_id"
        " WHERE e.parent_id IS NOT NULL AND p.entity_id IS NULL"
        " ORDER BY e.entity_id"
    )
    for r in rows:
        violations.append({
            "kind": "lineage_orphan",
            "subject": r["entity_id"],
            "check": "lineage_completeness",
            "severity": "high",
            "fields": {"entity_id": r["entity_id"], "kind": r["kind"],
                       "parent_id": r["parent_id"]},
            "evidence": {"event_ids": [r["event_id"]], "inspection_ids": []},
        })
    rows = store.query(
        "SELECT b.entity_id AS box_id, b.event_id AS box_event,"
        "       COUNT(c.entity_id) AS packed"
        " FROM entities b"
        " LEFT JOIN entities c ON c.packed_into = b.entity_id"
        " WHERE b.kind = 'box_out' AND b.status = 'shipped'"
        " GROUP BY b.entity_id, b.event_id"
        " HAVING packed != ? ORDER BY b.entity_id",
        (CANS_PER_BOX,),
    )
    for r in rows:
        violations.append({
            "kind": "lineage_box_incomplete",
            "subject": r["box_id"],
            "check": "lineage_completeness",
            "severity": "high",
            "fields": {"box_id": r["box_id"], "packed": r["packed"],
                       "required": CANS_PER_BOX},
            "evidence": {"event_ids": [r["box_event"]], "inspection_ids": []},
        })
    return violations


def check_timing(store) -> list[dict]:
    """Cross-entity timing: a can cannot be canned before its fruit was cut,
    and no entity may record a later step before an earlier one."""
    violations = []
    rows = store.query(
        "SELECT c.entity_id AS can_id, c.parent_id AS parent_id,"
        "       c.event_id AS can_event, c.created_at AS can_created,"
        "       ai.inspection_id AS can_insp, ai.inspected_at AS can_at,"
        "       ai.event_id AS can_insp_event,"
        "       ci.inspection_id AS cut_insp, ci.inspected_at AS cut_at,"
        "       ci.event_id AS cut_insp_event"
        " FROM entities c"
        " JOIN entities p ON p.entity_id = c.parent_id"
        " JOIN inspections ci ON ci.entity_id = c.parent_id AND ci.step = 'cut'"
        " JOIN inspections ai ON ai.entity_id = c.entity_id"
        "      AND ai.step = 'canning'"
        " WHERE ai.inspected_at < ci.inspected_at OR c.created_at < ci.inspected_at"
        " ORDER BY c.entity_id"
    )
    for r in rows:
        # Positive = how many minutes the can precedes its fruit's cut.
        offset_min = _minutes_between(r["cut_at"], r["can_at"])
        violations.append({
            "kind": "timing_desync",
            "subject": r["can_id"],
            "check": "timing_plausibility",
            "severity": "high",
            "fields": {"can_id": r["can_id"], "can_at": r["can_at"],
                       "offset_min": offset_min, "parent_id": r["parent_id"],
                       "cut_at": r["cut_at"]},
            "evidence": {
                "event_ids": [r["can_event"], r["can_insp_event"],
                              r["cut_insp_event"]],
                "inspection_ids": [r["can_insp"], r["cut_insp"]],
            },
        })
    rows = store.query(
        "SELECT a.entity_id, a.step AS earlier_step, a.inspected_at AS earlier_at,"
        "       b.step AS later_step, b.inspected_at AS later_at,"
        "       a.event_id AS ev_a, b.event_id AS ev_b,"
        "       a.inspection_id AS insp_a, b.inspection_id AS insp_b"
        f" FROM inspections a JOIN inspections b ON a.entity_id = b.entity_id"
        f" WHERE ({_STEP_RANK_SQL.replace('step', 'a.step')})"
        f" < ({_STEP_RANK_SQL.replace('step', 'b.step')})"
        "   AND b.inspected_at < a.inspected_at"
        " ORDER BY a.entity_id, a.step, b.step"
    )
    for r in rows:
        violations.append({
            "kind": "timing_step_order",
            "subject": r["entity_id"],
            "check": "timing_plausibility",
            "severity": "high",
            "fields": {"entity_id": r["entity_id"],
                       "earlier_step": r["earlier_step"],
                       "earlier_at": r["earlier_at"],
                       "later_step": r["later_step"],
                       "later_at": r["later_at"]},
            "evidence": {"event_ids": [r["ev_a"], r["ev_b"]],
                         "inspection_ids": [r["insp_a"], r["insp_b"]]},
        })
    return violations


def check_telemetry_quality(store) -> list[dict]:
    """Cold-store warming that stays inside the window while quality drifts.

    The per-step excursion gate only fires OUTSIDE 2.0-6.0 C. A slow warm
    inside the window is invisible to it — but it correlates with browning.
    That correlation is this check's whole job.
    """
    readings = [
        (r["ts"], r["value"], r["event_id"])
        for r in store.query(
            "SELECT ts, value, event_id FROM telemetry"
            " WHERE zone = 'cold_store' AND metric = 'temp_c'"
            " ORDER BY ts"
        )
    ]
    if len(readings) < 2:
        return []
    first_ts, first_c, _ = readings[0]
    last_ts, last_c, _ = readings[-1]
    peak = max(v for _, v, _ in readings)
    warming = (last_c - first_c >= WARM_RISE_MIN_C
               and peak <= quality.COLD_CHAIN_MAX_C)
    if not warming:
        return []
    drift = [
        (r["entity_id"], r["inspection_id"], r["event_id"],
         json.loads(r["scores_json"] or "{}").get("discolouration", 0))
        for r in store.query(
            "SELECT entity_id, inspection_id, event_id, scores_json"
            " FROM inspections WHERE step = 'quality'"
            " ORDER BY entity_id"
        )
        if json.loads(r["scores_json"] or "{}").get("discolouration", 0) >= 1
    ]
    if len(drift) < DRIFT_UNIT_MIN:
        return []
    return [{
        "kind": "telemetry_quality_drift",
        "subject": "cold_store",
        "check": "telemetry_quality_correlation",
        "severity": "medium",
        "fields": {"first_c": first_c, "last_c": last_c,
                   "rise_c": round(last_c - first_c, 2),
                   "drift_count": len(drift),
                   "drift_units": [d[0] for d in drift],
                   "first_at": first_ts, "last_at": last_ts},
        "evidence": {
            "event_ids": [ev for _, _, ev in readings]
                         + [d[2] for d in drift],
            "inspection_ids": [d[1] for d in drift],
        },
    }]


CHECKS = (
    check_counts,
    check_lineage,
    check_timing,
    check_telemetry_quality,
)


def _minutes_between(later_iso: str, earlier_iso: str) -> float:
    """Minutes from `earlier_iso` to `later_iso` (negative = before)."""
    later = datetime.fromisoformat(later_iso)
    earlier = datetime.fromisoformat(earlier_iso)
    return round((later - earlier).total_seconds() / 60.0, 1)


# --------------------------------------------------------------------------
# scan -> findings sidecar -> escalations
# --------------------------------------------------------------------------

def _read_sidecar(path: Path) -> list[dict]:
    # Torn-tail tolerant: the watchdog must survive the crash debris its own
    # appends can leave behind (Store quarantines a torn tail on open; this
    # covers every window around it).
    return [rec for _, rec in iter_jsonl(path)]


def _id_number(value: object, prefix: str) -> int:
    """Numeric suffix of a ``PREFIX-###`` id, or 0 for anything else."""
    if isinstance(value, str) and value.startswith(f"{prefix}-"):
        tail = value[len(prefix) + 1:]
        if tail.isdigit():
            return int(tail)
    return 0


def _next_watchdog_number(store) -> str:
    """The next collision-free FND-W/ESC-W suffix: max existing number + 1.

    The old scheme — ``len(sidecar) + 1 + len(created)`` — double-counts:
    the sidecar grows as the pass appends, and a SECOND pass restarts the
    count over the now-larger file, colliding with ids the first pass
    already issued. The collision lands on escalations' PRIMARY KEY: the
    sidecar append succeeds, the escalation_opened projector dies mid-emit,
    and the canonical log is left carrying an event the projection never
    got — which poisons replay(), the documented recovery path, forever.
    Max over BOTH id families (the sidecar AND the escalations table) is
    collision-free by construction: the new suffix exceeds every FND-W and
    ESC-W number that exists anywhere, and keeps the FND/ESC pairing the
    committed evidence established.
    """
    best = 0
    for _, rec in iter_jsonl(store.findings_path):
        best = max(best, _id_number(rec.get("finding_id"), "FND-W"))
    for r in store.query("SELECT escalation_id, finding_id FROM escalations"):
        best = max(best,
                   _id_number(r["escalation_id"], "ESC-W"),
                   _id_number(r["finding_id"], "FND-W"))
    return f"{best + 1:03d}"


def _known_dedup_keys(store) -> set[str]:
    """(kind, subject) pairs already reported — in SQL or in the sidecar.

    A resolved finding stays reported: the acknowledged case is closed and
    the same violation will not page a human twice.
    """
    keys: set[str] = set()
    for r in store.query("SELECT evidence_json FROM findings"):
        try:
            ev = json.loads(r["evidence_json"] or "{}")
        except json.JSONDecodeError:
            continue
        if ev.get("dedup_key"):
            keys.add(ev["dedup_key"])
    for rec in _read_sidecar(store.findings_path):
        key = rec.get("evidence", {}).get("dedup_key")
        if key:
            keys.add(key)
    return keys


def scan_violations(store) -> list[dict]:
    """Run every check in fixed order; deterministic for a given database."""
    violations: list[dict] = []
    for check in CHECKS:
        violations.extend(check(store))
    return violations


def scan_once(store, *, now: datetime | None = None) -> list[dict]:
    """One watchdog pass: detect -> report new findings -> page a human.

    Writes only to the findings sidecar (append) and the event log
    (escalation_opened), then mirrors the sidecar into SQL. Returns the
    findings created by this pass (violation fields + finding_id), [] if
    everything was already known.
    """
    known = _known_dedup_keys(store)
    created: list[dict] = []
    seen: set[str] = set()
    stamp = (now or datetime.now(timezone.utc)).isoformat(timespec="seconds")
    for v in scan_violations(store):
        key = f"{v['kind']}:{v['subject']}"
        if key in known or key in seen:
            continue
        seen.add(key)
        try:
            suffix = _next_watchdog_number(store)
            finding_id = f"FND-W-{suffix}"
            escalation_id = f"ESC-W-{suffix}"
            sentence, (tool, action) = sentences.compose(v)
            severity = sentences.severity_of(v)
            record = {
                "finding_id": finding_id,
                "source": "watchdog",
                "sentence": sentence,
                "evidence": {
                    **v.get("evidence", {}),
                    "check": v["check"],
                    "dedup_key": key,
                    "fields": v.get("fields", {}),
                    "first_action": {"tool": tool, "query": action},
                },
                "reported_at": stamp,
                "status": "open",
            }
            _append_sidecar(store.findings_path, record)
            # Page a human: the escalation is an EVENT (canonical log); the
            # finding lives in the sidecar. The link is escalations.finding_id.
            store.emit(
                "escalation_opened",
                {
                    "escalation_id": escalation_id,
                    "entity_id": v["subject"],
                    "step": v["check"],
                    "severity": severity,
                    "finding_id": finding_id,
                    "opened_at": stamp,
                },
                at=stamp,
            )
            created.append({**v, "finding_id": finding_id,
                            "escalation_id": escalation_id,
                            "sentence": sentence})
        except Exception as exc:
            # The watchdog is the safety net — it must not be the thing
            # that falls over. One violation that cannot be reported is
            # warned about loudly and skipped; the rest of this pass, and
            # every later pass, proceeds. (The dedup key was already seen,
            # so this violation will not be retried within the run — the
            # warning is the operator's cue to look.)
            print(f"watchdog: failed to report {key}: {exc}", file=sys.stderr)
    if created:
        store.sync_findings()
    return created


def _append_sidecar(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as fh:
        fh.write(json.dumps(record, sort_keys=True) + "\n")


def run_watchdog(store, *, interval_s: float = 300.0,
                 max_scans: int | None = None,
                 on_scan=None) -> list[dict]:
    """Interval runner: scan, report, sleep, repeat.

    ``max_scans`` bounds the loop (tests/demo pass a number; None runs until
    interrupted). ``on_scan(findings)`` fires after every pass — the demo
    and any operator logging hook onto it.
    """
    results: list[dict] = []
    scans = 0
    while True:
        try:
            findings = scan_once(store)
        except Exception as exc:
            # Same discipline one level up: a pass that dies before the
            # per-violation guard (DB trouble, a check that raises) is
            # warned about and retried next interval — the daemon outlives
            # its bad days instead of taking the shift down with it.
            print(f"watchdog: scan pass failed, retrying next interval: {exc}",
                  file=sys.stderr)
            findings = []
        results.extend(findings)
        scans += 1
        if on_scan is not None:
            on_scan(findings)
        if max_scans is not None and scans >= max_scans:
            return results
        time.sleep(interval_s)


def main(argv: list[str] | None = None) -> None:
    """CLI: scan an existing run directory once (no loop)."""
    import argparse
    from .store import Store

    ap = argparse.ArgumentParser(
        prog="watchdog",
        description="Run the cross-step watchdog once over a run directory.",
    )
    ap.add_argument("--run-dir", default="run-m3",
                    help="directory holding plant.db + events.jsonl + findings.jsonl")
    ap.add_argument("--interval", type=float, default=None,
                    help="loop every N seconds instead of scanning once")
    args = ap.parse_args(argv)

    run_dir = Path(args.run_dir)
    store = Store(run_dir / "plant.db", run_dir / "events.jsonl")
    try:
        if args.interval is not None:
            findings = run_watchdog(store, interval_s=args.interval)
        else:
            findings = scan_once(store)
        if not findings:
            print("watchdog: no new findings")
        for f in findings:
            print(f"watchdog: {f['finding_id']} [{f['severity']}] {f['kind']}"
                  f" -> {f['escalation_id']}")
            print(f"  {f['sentence']}")
    finally:
        store.close()


if __name__ == "__main__":
    main()