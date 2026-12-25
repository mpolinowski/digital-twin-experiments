"""P4 anomaly scan — unsupervised detection over the canonical log.

Hybrid by design ([13]: hybrid ML + process knowledge beats pure ML —
the only source here with measured numbers): process knowledge comes
from motion.SEAMS (the flow graph's topology), data checks from
dwell-cohort medians and per-unit timestamp ordering. Pure stdlib,
read-only: findings go to a derived sidecar (run/anomalies.jsonl) and
to viewer documents; the canonical log is never mutated.

Detectors
---------
zone_jump        a unit enters (or packs at) a zone that is not
                 seam-adjacent to its last departure zone
exit_unknown     a unit exits a zone it never entered or intaked
dwell_outlier    dwell > k x the per-zone cohort median AND > floor
                 (k = 3, floor = 20 min — both required; a censored
                 dwell counts only if it already passes both)
ts_regression    per-unit event timestamps go backwards in log order

Bigram sequence novelty is DEFERRED on purpose: at fixture volume
(22 events) every bigram is novel — the detector would fire on
everything. It belongs to production logs with volume ([06] outlier
gap). Motion honesty applies to the detector too: a tote that merely
entered a zone minutes ago is not "stuck" — censoring in-progress
dwells at log end would manufacture anomalies.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import statistics
from dataclasses import asdict, dataclass
from datetime import datetime

from .adapter import read_events
from .motion import SEAMS

SEAM_PAIRS = frozenset(SEAMS)
DWELL_K = 3.0
DWELL_FLOOR_MIN = 20.0


@dataclass(frozen=True)
class Finding:
    kind: str
    severity: str          # warn = act on it; info = watch it
    ts: str
    unit_id: str | None
    zone: str | None
    detail: str
    evidence: tuple        # the exact events the finding derives from


@dataclass(frozen=True)
class Dwell:
    unit_id: str
    zone: str
    minutes: float
    censored: bool         # still open at log end (in progress)
    arrival_ev: dict
    departure_ev: dict | None


def _t(ts: str) -> datetime:
    return datetime.fromisoformat(ts)


def _events_by_unit(events: list[dict]) -> dict[str, list[dict]]:
    by_unit: dict[str, list[dict]] = {}
    for ev in events:
        uid = ev.get("unit_id")
        if uid:
            by_unit.setdefault(uid, []).append(ev)
    return by_unit


# --- topology detectors (process knowledge) --------------------------------


def scan_topology(events: list[dict]) -> list[Finding]:
    """Zone jumps + phantom exits, judged against motion.SEAMS."""
    findings: list[Finding] = []
    for uid, evs in sorted(_events_by_unit(events).items()):
        present: set[str] = set()      # zones with presence (intake/enter)
        last_zone: str | None = None   # zone of the last departure
        last_ev: dict | None = None    # the departure event
        for ev in evs:
            kind, zone = ev["event"], ev.get("zone")
            if kind == "material.intake":
                present.add(zone)
                last_zone, last_ev = zone, ev
            elif kind == "unit.stage.enter":
                if (last_zone is not None and zone != last_zone
                        and (last_zone, zone) not in SEAM_PAIRS):
                    findings.append(Finding(
                        kind="zone_jump", severity="warn", ts=ev["ts"],
                        unit_id=uid, zone=zone,
                        detail=(f"{uid} entered {zone} from {last_zone} — "
                                f"not a seam transition"),
                        evidence=(last_ev, ev),
                    ))
                present.add(zone)
                last_zone, last_ev = zone, ev
            elif kind == "unit.stage.exit":
                if zone not in present:
                    findings.append(Finding(
                        kind="exit_unknown", severity="warn", ts=ev["ts"],
                        unit_id=uid, zone=zone,
                        detail=(f"{uid} exited {zone} but never entered "
                                f"or intaked there"),
                        evidence=(ev,),
                    ))
                else:
                    last_zone, last_ev = zone, ev
            elif kind == "order.packed":
                # packed arrives at pack by convention: the last departure
                # zone must be seam-adjacent to pack (process -> pack).
                if (last_zone is not None and zone != last_zone
                        and (last_zone, zone) not in SEAM_PAIRS):
                    findings.append(Finding(
                        kind="zone_jump", severity="warn", ts=ev["ts"],
                        unit_id=uid, zone=zone,
                        detail=(f"{uid} packed at {zone} after departing "
                                f"{last_zone} — not a seam transition"),
                        evidence=(last_ev, ev),
                    ))
    return findings


def scan_ts_regression(events: list[dict]) -> list[Finding]:
    """Per-unit timestamps must not go backwards in log order."""
    findings: list[Finding] = []
    last: dict[str, tuple[datetime, dict]] = {}
    for ev in events:
        uid = ev.get("unit_id")
        if not uid:
            continue
        t = _t(ev["ts"])
        prev = last.get(uid)
        if prev is not None and t < prev[0]:
            findings.append(Finding(
                kind="ts_regression", severity="info", ts=ev["ts"],
                unit_id=uid, zone=ev.get("zone"),
                detail=(f"{uid} event at {ev['ts']} precedes its previous "
                        f"event ({prev[1]['ts']}) — feed ordering broken"),
                evidence=(prev[1], ev),
            ))
        if prev is None or t > prev[0]:
            last[uid] = (t, ev)
    return findings


# --- dwell detector (data statistics) ---------------------------------------


def unit_dwells(events: list[dict]) -> list[Dwell]:
    """Arrival -> departure dwells per unit per zone.

    Arrival = intake or enter; departure = exit, any later arrival
    (the unit moved on or re-entered), packed (leaves pack for ship),
    or log end (censored — in progress, not a completed stay).
    """
    log_end = max(_t(ev["ts"]) for ev in events) if events else None
    dwells: list[Dwell] = []
    for uid, evs in sorted(_events_by_unit(events).items()):
        open_: dict[str, tuple[datetime, dict]] = {}
        for ev in evs:
            kind, zone = ev["event"], ev.get("zone")
            t = _t(ev["ts"])
            if kind in ("material.intake", "unit.stage.enter"):
                # any new arrival closes the dwell(s) still open
                for open_zone, (open_t, open_ev) in list(open_.items()):
                    dwells.append(Dwell(
                        uid, open_zone,
                        (t - open_t).total_seconds() / 60.0,
                        False, open_ev, ev))
                    del open_[open_zone]
                open_[zone] = (t, ev)
            elif kind in ("unit.stage.exit", "order.packed"):
                # packed = departure from pack (the tote leaves for ship)
                open_arr = open_.pop(zone, None)
                if open_arr is not None:
                    dwells.append(Dwell(
                        uid, zone,
                        (t - open_arr[0]).total_seconds() / 60.0,
                        False, open_arr[1], ev))
        if log_end is not None:
            for open_zone, (open_t, open_ev) in sorted(open_.items()):
                dwells.append(Dwell(
                    uid, open_zone,
                    (log_end - open_t).total_seconds() / 60.0,
                    True, open_ev, None))
    return dwells


def scan_dwell(events: list[dict]) -> list[Finding]:
    """Dwells beyond k x the per-zone cohort median AND above the floor.

    Censored dwells (in progress at log end) are excluded from the
    cohort — truncating them would bias the median down — and are
    flagged only if they already pass both thresholds.
    """
    dwells = unit_dwells(events)
    cohorts: dict[str, list[float]] = {}
    for d in dwells:
        if not d.censored:
            cohorts.setdefault(d.zone, []).append(d.minutes)
    findings: list[Finding] = []
    for d in dwells:
        cohort = cohorts.get(d.zone, [])
        if len(cohort) < 2:
            continue  # no meaningful cohort to compare against yet
        median = statistics.median(cohort)
        threshold = max(DWELL_K * median, DWELL_FLOOR_MIN)
        if d.minutes > threshold:
            findings.append(Finding(
                kind="dwell_outlier",
                severity="info" if d.censored else "warn",
                ts=(d.departure_ev or d.arrival_ev)["ts"],
                unit_id=d.unit_id, zone=d.zone,
                detail=(f"{d.unit_id} dwelled {d.minutes:.0f} min at "
                        f"{d.zone} vs cohort median {median:.0f} min"
                        + (" (still open at log end)" if d.censored else "")),
                evidence=((d.arrival_ev, d.departure_ev)
                          if d.departure_ev else (d.arrival_ev,)),
            ))
    return findings


def run_anomaly_scan(events: list[dict]) -> list[Finding]:
    """All detectors over one canonical log. Read-only: the caller
    decides where findings go (sidecar, viewer, recommendations)."""
    findings = (scan_topology(events)
                + scan_dwell(events)
                + scan_ts_regression(events))
    return sorted(findings, key=lambda f: (f.ts, f.kind))


# --- output -----------------------------------------------------------------


def findings_markdown(findings: list[Finding]) -> str:
    """Viewer panel text. States the derivation scope explicitly: this
    is a full-log scan, not a per-event projection."""
    if not findings:
        return ("# Anomaly findings\n\n"
                "No findings — the log is clean under all detectors "
                "(topology, dwell, ts-order).\n")
    lines = ["# Anomaly findings (full-log scan)", "",
             "| kind | sev | ts | unit | zone | detail |",
             "|---|---|---|---|---|---|"]
    for f in findings:
        lines.append(
            f"| {f.kind} | {f.severity} | {f.ts[11:16]} "
            f"| {f.unit_id or '-'} | {f.zone or '-'} | {f.detail} |")
    lines += ["",
              "_Derived layer: every finding cites its evidence events — "
              "`erp-ask \"anomalies\"` shows them. The canonical log is "
              "never modified._"]
    return "\n".join(lines)


def write_sidecar(findings: list[Finding], path: pathlib.Path) -> int:
    """Derived sidecar (run/anomalies.jsonl) — one JSON object per
    finding with its evidence. Never touches the canonical log."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for f in findings:
            record = asdict(f)
            record["evidence"] = list(f.evidence)
            fh.write(json.dumps(record, sort_keys=True) + "\n")
    return len(findings)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Scan the canonical log for anomalies (read-only).")
    parser.add_argument("--events", type=pathlib.Path,
                        default=pathlib.Path("run/events.jsonl"))
    parser.add_argument("--out", type=pathlib.Path,
                        default=pathlib.Path("run/anomalies.jsonl"),
                        help="derived sidecar (default: run/anomalies.jsonl)")
    parser.add_argument("--json", action="store_true",
                        help="machine-readable findings on stdout")
    args = parser.parse_args(argv)

    events = list(read_events(args.events))
    findings = run_anomaly_scan(events)
    n = write_sidecar(findings, args.out)
    if args.json:
        records = []
        for f in findings:
            record = asdict(f)
            record["evidence"] = list(f.evidence)
            records.append(record)
        print(json.dumps(records, indent=2, sort_keys=True))
    else:
        for f in findings:
            print(f"[{f.severity.upper()}] {f.ts[11:16]} {f.kind} "
                  f"{f.unit_id or ''} {f.zone or ''}: {f.detail}")
        print(f"{n} finding(s) -> {args.out} (canonical log untouched)")


if __name__ == "__main__":
    main()