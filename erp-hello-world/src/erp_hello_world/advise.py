"""P4 advisory recommendations — findings -> ADVISORY advice.

Governance ([09] §6.2.2, intermediate autonomy): recommend / explain /
human approves. Every recommendation is marked ADVISORY, cites the
evidence events it derives from, and is never executed — there is no
write-back path from this layer anywhere in the twin. Closed-loop
control is explicitly out ([09] §6.2 caveat).
"""

from __future__ import annotations

import argparse
import json
import pathlib
from dataclasses import dataclass

from . import anomaly
from .ask import load_twin

_ACTIONS = {
    "dwell_outlier": (
        "inspect the {zone} chain for {unit} (station load, staffing, "
        "equipment) before the next batch"),
    "zone_jump": (
        "verify routing and scanner/ERP feed correctness for {unit} at "
        "{zone} before trusting its path"),
    "exit_unknown": (
        "verify the ERP feed for {unit}: exit at {zone} has no matching "
        "entry — check scanner placement and line codes"),
    "ts_regression": (
        "check feed ordering/clocking for {unit} — backwards timestamps "
        "break every time-based analysis downstream"),
}


@dataclass(frozen=True)
class Recommendation:
    status: str      # always "ADVISORY" — human approves, nothing runs
    kind: str        # the finding kind this answers
    severity: str
    text: str
    evidence: tuple  # the exact events the recommendation derives from


def recommend(findings: list[anomaly.Finding]) -> list[Recommendation]:
    """Findings -> advisory recommendations. One per finding that has a
    known action; unknown kinds are dropped, never guessed at."""
    recs: list[Recommendation] = []
    for f in findings:
        action = _ACTIONS.get(f.kind)
        if action is None:
            continue
        unit = f.unit_id or "the unit"
        zone = f.zone or "the zone"
        recs.append(Recommendation(
            status="ADVISORY",
            kind=f.kind,
            severity=f.severity,
            text=(f"{action.format(unit=unit, zone=zone)} "
                  f"(finding: {f.detail}). Human decision required — "
                  f"nothing is automated from here."),
            evidence=f.evidence,
        ))
    return recs


def recommendations_markdown(recs: list[Recommendation]) -> str:
    if not recs:
        return ("# Recommendations\n\nNo findings to advise on — the log "
                "is clean under all detectors.\n")
    lines = ["# Recommendations (ADVISORY — human approves)", ""]
    for r in recs:
        lines.append(f"- **[{r.status}]** {r.text}")
        for ev in r.evidence:
            ref = (ev.get("unit_id") or ev.get("order_id")
                   or ev.get("zone") or "-")
            lines.append(f"  - evidence: {ev['ts']} `{ev['event']}` ({ref})")
    lines += ["",
              "_Recommendations are never executed and never written "
              "back — advisory only ([09] §6.2.2)._"]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Advisory recommendations from the anomaly scan "
                    "(never executed).")
    parser.add_argument("--events", type=pathlib.Path,
                        default=pathlib.Path("run/events.jsonl"))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    _, _, findings = load_twin(args.events)
    recs = recommend(findings)
    if args.json:
        print(json.dumps(
            [{"status": r.status, "kind": r.kind, "severity": r.severity,
              "text": r.text, "evidence": list(r.evidence)} for r in recs],
            indent=2))
    else:
        for r in recs:
            print(f"[{r.status}] {r.text}")
            for ev in r.evidence:
                ref = (ev.get("unit_id") or ev.get("order_id")
                       or ev.get("zone") or "-")
                print(f"  evidence: {ev['ts']} {ev['event']} ({ref})")
        print(f"{len(recs)} recommendation(s) — advisory only, "
              f"nothing executed")


if __name__ == "__main__":
    main()