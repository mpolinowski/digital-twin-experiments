"""Option-B spike: server-side panel fold over the canonical log.

The web app derives every panel client-side (``web/src/panels.ts`` — pure
functions of (events, t), node-tested against the committed evidence).
This module is the SAME derivation in Python, for the ``/snapshot.json``
diagnostic route: a headless consumer (monitor, test harness, another
service) can get the full fold without reimplementing it in TypeScript.

Deliberately minimal, and deliberately NOT scrubbable: a snapshot is the
whole log folded once. The client's scrub timeline is the whole point of
Option A — Option B pays for that with a second implementation to keep in
parity (the drift risk the oracle suite exists to prevent) and still has
no timeline. The A-vs-B verdict lives in MISSION.md's verification log.

Timestamps pass through as the log's own strings (naive shift clock or
``+00:00`` for post-shift agent writes) — no parsing here, so the
snapshot cannot disagree with the log about time.
"""
from __future__ import annotations


def build_snapshot(events: list[dict], sidecar: list[dict]) -> dict:
    """Fold the full log into the panel structures. Read-only, pure."""
    orders: dict[str, dict] = {}
    escalations: dict[str, dict] = {}
    gates = {
        "counts": {"pass": 0, "conditional": 0, "fail": 0},
        "non_pass": [],
    }
    throughput: dict[str, int] = {}
    findings: dict[str, dict] = {}
    telemetry: dict[str, dict] = {}

    for ev in events:
        etype = ev["type"]
        p = ev.get("payload", {})

        if etype == "order_placed":
            orders[p["order_id"]] = {
                "customer": p.get("customer", "?"),
                "product": p.get("product", "?"),
                "qty_cans": p.get("qty_cans", 0),
                "qty_boxes": p.get("qty_boxes", 0),
                "status": "placed",
                "placed_at": ev["at"],
                "shipped_at": None,
                "closed_at": None,
            }
        elif etype == "order_shipped":
            o = orders.get(p.get("order_id"))
            if o is not None:
                o["status"] = "shipped"
                o["shipped_at"] = p.get("shipped_at", ev["at"])
        elif etype == "cycle_closed":
            o = orders.get(p.get("order_id"))
            if o is not None:
                o["status"] = "closed"
                o["closed_at"] = ev["at"]
        elif etype == "entity_step_passed":
            step = p.get("step", "?")
            throughput[step] = throughput.get(step, 0) + 1
        elif etype == "inspection_recorded":
            gate = p.get("gate", "?")
            if gate in gates["counts"]:
                gates["counts"][gate] += 1
            if gate != "pass":
                gates["non_pass"].append({
                    "entity_id": p.get("entity_id", "?"),
                    "step": p.get("step", "?"),
                    "score_total": p.get("score_total", "?"),
                    "gate": gate,
                    "reasons": p.get("reasons", []),
                })
        elif etype == "escalation_opened":
            escalations[p["escalation_id"]] = {
                "severity": p.get("severity", "?"),
                "entity_id": p.get("entity_id"),
                "step": p.get("step"),
                "detail": p.get("detail"),
                "opened_at": p.get("opened_at", ev["at"]),
                "resolved_at": None,
                "resolved_by": None,
                "resolution": None,
            }
        elif etype == "escalation_resolved":
            e = escalations.get(p.get("escalation_id"))
            if e is not None:
                e["resolved_at"] = p.get("resolved_at", ev["at"])
                e["resolved_by"] = p.get("resolved_by")
                e["resolution"] = p.get("resolution")
        elif etype == "finding_reported":
            findings[p["finding_id"]] = {
                "source": p.get("source", "process"),
                "sentence": p.get("sentence", ""),
                "evidence": p.get("evidence", {}),
                "status": "open",
            }
        elif etype == "finding_resolved":
            f = findings.get(p.get("finding_id"))
            if f is not None:
                f["status"] = "resolved"
                f["resolved_by"] = p.get("resolved_by")
                f["resolution"] = p.get("resolution")
        elif etype == "telemetry_read":
            key = f'{p.get("zone", "?")}/{p.get("metric", "?")}'
            series = telemetry.setdefault(key, {"points": [], "latest": None})
            series["points"].append({"at": ev["at"], "value": p.get("value")})
            series["latest"] = p.get("value")

    # The sidecar merges last (whole-log fact), then the log's own
    # finding_resolved events win — the log outranks the sidecar, same
    # rule as web/src/panels.ts and milestone-1's findings_markdown.
    for f in sidecar:
        findings[f["finding_id"]] = {
            "source": f.get("source", "watchdog"),
            "sentence": f.get("sentence", ""),
            "evidence": f.get("evidence", {}),
            "status": f.get("status", "open"),
        }
    for ev in events:
        if ev["type"] != "finding_resolved":
            continue
        p = ev.get("payload", {})
        f = findings.get(p.get("finding_id"))
        if f is not None:
            f["status"] = "resolved"
            f["resolved_by"] = p.get("resolved_by")
            f["resolution"] = p.get("resolution")

    return {
        "meta": {
            "events": len(events),
            "t_start": events[0]["at"] if events else None,
            "t_end": events[-1]["at"] if events else None,
        },
        "orders": [dict(order_id=k, **v) for k, v in sorted(orders.items())],
        "throughput": dict(sorted(throughput.items())),
        "gates": gates,
        "escalations": [
            dict(escalation_id=k, **v) for k, v in sorted(escalations.items())
        ],
        "findings": [
            dict(finding_id=k, **v) for k, v in sorted(findings.items())
        ],
        "telemetry": [
            dict(key=k, **v) for k, v in sorted(telemetry.items())
        ],
    }