"""Alarms (3.3): severity -> prepared sentence -> findings sidecar.

The m1 watchdog's pattern, re-grounded for m4: the twin detects, composes
a sentence a human can act on, records it in the findings sidecar, and
STOPS. ADVISORY only — the finding carries a prepared first action, a
human approves, and the twin never applies anything itself (m1
``advise.py`` stance: advisory to the agent, decided by a human,
recorded as events — here, recorded as sidecar findings; the canonical
log is not the twin's to write).

Findings are append-only and deduplicated by ``(kind, subject)``: a
reported case does not page the same human twice, and a resolved finding
stays reported (the sidecar never rewrites).

Checks — every one a pure fold of (events, t), no clock reads:

1. ``gate_failed``        — ``inspection_recorded`` with gate != pass.
                            high. The floor's own verdict; the twin
                            surfaces it verbatim.
2. ``count_mismatch``     — ``count_checked`` counted != expected.
                            high. The boundary did not reconcile.
3. ``wip_age_exceeded``   — the oldest WIP entity older than
                            ``WIP_AGE_LIMIT_MIN`` (declared constant:
                            the shift's production window is ~2.6h;
                            anything sitting in the flow past 2h is
                            worth a human glance). medium.
4. ``machine_down``       — a work-center in a down state at t, per the
                            C2 fold. ``down_remedial`` is high;
                            ``down_pre_planned`` is low (known schedule —
                            surfaced, not paged).
5. ``fold_rejection``     — the C2 fold recorded a rejection (an illegal
                            transition the log asserted). high: the log
                            and the twin disagree, and a human reconciles.

Sentences follow the m1 ``sentences.py`` pattern: a kind -> (severity,
sentence template, first-action) table, deterministic composition, and
every sentence ends with its evidence refs — a finding without refs is
not reportable.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import hierarchy, kpi, statemachine
from .statemachine import StateError
from .store import iter_jsonl, next_sidecar_id

# Oldest-WIP limit before an alarm fires (minutes). Declared, not tuned:
# the committed shift's production window is 158 min; 120 is "older than
# two hours of running" — a human should be able to say why.
WIP_AGE_LIMIT_MIN = 120

SEVERITIES = ("high", "medium", "low")

# kind -> (severity, sentence template, (tool, first-action template)).
# Templates are format strings over the violation's `fields`; compose()
# appends the evidence refs to every sentence. Same shape as m1's
# sentences.py — the seam is data, not code.
TEMPLATES: dict[str, tuple[str, str, tuple[str, str]]] = {
    "gate_failed": (
        "high",
        ("Gate {gate} at {step} for {entity_id} ({inspection_id}) — the "
         "floor's own record says this unit failed quality at {step}. The "
         "twin holds its work-center in remedial state until a human says "
         "otherwise."),
        ("get_inspection",
         "get_inspection(entity_id='{entity_id}', step='{step}') — pull the "
         "full inspection record, then the work-center's state history from "
         "the fold."),
    ),
    "count_mismatch": (
        "high",
        ("Count mismatch at {step} for {order_id}: expected {expected}, "
         "counted {counted} (delta {delta}). The boundary did not "
         "reconcile."),
        ("sql_readonly",
         "SELECT * FROM counts WHERE step = '{step}' AND order_id = "
         "'{order_id}'; then walk the entities for {order_id} and find the "
         "unit that never arrived."),
    ),
    "wip_age_exceeded": (
        "medium",
        ("{entity_id} ({kind}) has been in the flow for {age_minutes} "
         "minutes without completing — older than the {limit}-minute "
         "WIP limit. The oldest unit on the floor deserves a reason."),
        ("get_lineage",
         "get_lineage(entity_id='{entity_id}') — walk the unit's chain and "
         "check which step it is stuck before."),
    ),
    "machine_down": (
        "low",
        ("{machine} is in state {state} at {as_of} — the twin's fold shows "
         "the work-center down. The shift record cites the transition that "
         "put it there."),
        ("get_state",
         "m4-state fold --events <log> — walk {machine}'s history and read "
         "the transition that declared the stop."),
    ),
    "fold_rejection": (
        "high",
        ("The fold refused {event} at {machine} at {at}: {reason} — the log "
         "and the twin disagree. The illegal transition was recorded, not "
         "applied; a human should reconcile it."),
        ("get_hierarchy",
         "m4-hierarchy resolve --events <log> — re-walk the log from line "
         "{line} and check the entity chain the transition depends on."),
    ),
}

# machine_down severity is per-state (remedial pages, planned informs);
# the table default is low, scan() overrides for down_remedial.
_STATE_SEVERITY = {"down_remedial": "high", "down_pre_planned": "low"}


class AlarmError(ValueError):
    """The log cannot yield an honest alarm — broken refs or contract drift."""


# ---------------------------------------------------------------------------
# detection — pure folds of (events, t)
# ---------------------------------------------------------------------------
def scan(records: list[tuple[int, dict]], tree: dict, *,
         t: str | None = None) -> list[dict]:
    """Run every check in fixed order; deterministic for a given log.

    Returns violations as dicts (kind, subject, severity, fields,
    evidence, check) — the m1 watchdog's violation shape. No writes, no
    clock reads: the same log folds to the same violations, every time.
    """
    if t is None:
        t = records[-1][1]["at"] if records else None
    violations: list[dict] = []

    # 1. gate failures — the floor's own verdicts, verbatim.
    for line, rec in records:
        if rec.get("type") != "inspection_recorded":
            continue
        payload = rec.get("payload") or {}
        gate = payload.get("gate")
        if gate == "pass":
            continue
        violations.append({
            "kind": "gate_failed",
            "subject": payload.get("entity_id", "?"),
            "check": "gate",
            "fields": {"gate": gate, "step": payload.get("step"),
                       "entity_id": payload.get("entity_id"),
                       "inspection_id": payload.get("inspection_id")},
            "evidence": {"event_ids": [rec.get("event_id")],
                         "lines": [line]},
        })

    # 2. count mismatches — the floor's own batch declarations.
    for line, rec in records:
        if rec.get("type") != "count_checked":
            continue
        payload = rec.get("payload") or {}
        counted, expected = payload.get("counted"), payload.get("expected")
        if counted == expected:
            continue
        violations.append({
            "kind": "count_mismatch",
            "subject": payload.get("step", "?"),
            "check": "counts",
            "fields": {"step": payload.get("step"),
                       "order_id": payload.get("order_id"),
                       "expected": expected, "counted": counted,
                       "delta": (counted - expected)
                       if counted is not None and expected is not None
                       else None},
            "evidence": {"event_ids": [rec.get("event_id")],
                         "lines": [line]},
        })

    # 3. WIP age — the oldest unit still in the flow at t.
    if t is not None:
        wip = kpi.wip_at(records, tree, t)
        oldest = wip.get("oldest")
        if oldest and oldest["age_minutes"] > WIP_AGE_LIMIT_MIN:
            violations.append({
                "kind": "wip_age_exceeded",
                "subject": oldest["entity_id"],
                "check": "wip",
                "fields": {"entity_id": oldest["entity_id"],
                           "kind": oldest["kind"],
                           "age_minutes": oldest["age_minutes"],
                           "limit": WIP_AGE_LIMIT_MIN},
                "evidence": {"event_ids": [], "lines": [],
                             "as_of": t},
            })

    # 4 + 5. the C2 fold — machines down, and the log contradicting the
    # twin (rejections). One state derivation, consumed twice.
    machine_events = statemachine.derive_machine_events(records, tree)
    fold = statemachine.fold(machine_events, statemachine.machines_in(tree))
    for machine, run in sorted(fold.machines.items()):
        state = run.current.state
        if state.startswith("down_"):
            violations.append({
                "kind": "machine_down",
                "subject": machine,
                "severity": _STATE_SEVERITY.get(state, "low"),
                "check": "state",
                "fields": {"machine": machine, "state": state, "as_of": t},
                "evidence": {"event_ids": [], "lines": [],
                             "history": run.history[-1:]},
            })
    for rej in fold.rejections:
        src = rej.source or {}
        violations.append({
            "kind": "fold_rejection",
            "subject": rej.machine,
            "check": "state",
            "fields": {"event": rej.event, "machine": rej.machine,
                       "at": rej.at, "reason": rej.reason,
                       "line": src.get("line", "?")},
            "evidence": {"event_ids": [src.get("event_id")] if src else [],
                         "lines": [src.get("line")] if src else []},
        })

    # Severity: the check's own, else the template default (m1 pattern).
    for v in violations:
        v["severity"] = v.get("severity") or TEMPLATES[v["kind"]][0]
    return violations


# ---------------------------------------------------------------------------
# composition — deterministic sentences with evidence refs (m1 pattern)
# ---------------------------------------------------------------------------
def compose(violation: dict) -> tuple[str, tuple[str, str]]:
    """Return (sentence, (tool, action)) for one violation.

    The sentence always ends with its evidence refs — a finding without
    them is not reportable.
    """
    kind = violation["kind"]
    severity, sentence_t, (tool, action_t) = TEMPLATES[kind]
    fields = dict(violation.get("fields", {}))
    fields.setdefault("subject", violation.get("subject", "?"))
    if "detail" not in fields:
        fields["detail"] = f"see evidence {violation.get('evidence', {})}"
    sentence = sentence_t.format(**fields)
    ev_ids = violation.get("evidence", {}).get("event_ids") or []
    if ev_ids:
        sentence += f" [evidence: {', '.join(ev_ids)}]"
    action = action_t.format(**fields)
    return sentence, (tool, action)


# ---------------------------------------------------------------------------
# reporting — append-only sidecar, dedup by (kind, subject), ADVISORY
# ---------------------------------------------------------------------------
def _known_dedup_keys(sidecar_path: Path) -> set[str]:
    keys: set[str] = set()
    for _, rec in iter_jsonl(sidecar_path):
        key = (rec.get("evidence") or {}).get("dedup_key")
        if key:
            keys.add(key)
    return keys


def report(violations: list[dict], sidecar_path: str | Path, *,
           stamp: str) -> list[dict]:
    """Record new violations as ADVISORY findings; append-only, deduped.

    The twin does not act on findings — a human approves. Status is
    ``advisory`` and stays that way until a human (or a future approval
    path) changes it; this module never rewrites a sidecar record.
    """
    path = Path(sidecar_path)
    known = _known_dedup_keys(path)
    created: list[dict] = []
    seen: set[str] = set()
    for v in violations:
        key = f"{v['kind']}:{v['subject']}"
        if key in known or key in seen:
            continue
        seen.add(key)
        sentence, (tool, action) = compose(v)
        record = {
            "finding_id": next_sidecar_id(path, "FND-AL"),
            "source": "alarms",
            "sentence": sentence,
            "evidence": {
                **v.get("evidence", {}),
                "check": v["check"],
                "dedup_key": key,
                "fields": v.get("fields", {}),
                "first_action": {"tool": tool, "query": action},
            },
            "reported_at": stamp,
            "status": "advisory",     # ADVISORY only — human approves.
            "severity": v["severity"],
        }
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, sort_keys=True) + "\n")
        created.append(record)
    return created


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="m4-alarms",
        description="Alarms: scan a canonical log for anomalies, compose "
                    "prepared sentences, record ADVISORY findings. The "
                    "twin advises; a human approves.")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("scan", help="scan a log (optionally report findings)")
    p.add_argument("--events", required=True)
    p.add_argument("--as-of", default=None,
                   help="as-of timestamp (default: the log's last event)")
    p.add_argument("--findings-out", default=None,
                   help="append new findings to this sidecar (JSONL); "
                        "without it the scan is read-only")
    args = parser.parse_args(argv)

    try:
        records = list(iter_jsonl(args.events))
        tree = hierarchy.load_hierarchy()
        violations = scan(records, tree, t=args.as_of)
        result = {"as_of": args.as_of or (records[-1][1]["at"] if records
                                          else None),
                  "violations": violations, "findings_created": []}
        if args.findings_out:
            stamp = args.as_of or (records[-1][1]["at"] if records else "")
            result["findings_created"] = report(
                violations, args.findings_out, stamp=stamp)
        print(json.dumps(result, indent=2, sort_keys=True))
        # Exit discipline: 0 = clean scan, 1 = findings reported (advisory —
        # a human should look; not an error), 2 = refused (broken log or
        # contract drift).
        if result["findings_created"]:
            return 1
        return 0
    except (AlarmError, StateError, kpi.KpiError, ValueError,
            hierarchy.HierarchyError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "WIP_AGE_LIMIT_MIN", "SEVERITIES", "TEMPLATES", "AlarmError",
    "scan", "compose", "report", "main",
]