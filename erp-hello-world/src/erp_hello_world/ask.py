"""P4 grounded ask-the-factory — typed queries over the canonical log.

Grounding rule ([09] §6.1.1): every claim carries citations (ts +
event + ref); a question the log cannot answer gets an explicit
"no evidence in the log" — never speculation. The intent parser is a
template matcher today; an LLM plugs into the same parse_query seam
later (no network here — interface first, like the P2.5 connector).

    erp-ask "where TOTE-00419"
    erp-ask "status SO-88123"
    erp-ask "alerts"   |   erp-ask "wip"   |   erp-ask "anomalies"
    erp-ask "dwell TOTE-00419"
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
from dataclasses import asdict, dataclass

from . import anomaly, motion
from .adapter import read_events
from .state import State


@dataclass(frozen=True)
class Citation:
    ts: str
    event: str
    ref: str | None    # unit_id / order_id / zone the claim is about


@dataclass(frozen=True)
class Answer:
    question: str
    text: str
    citations: tuple[Citation, ...]


def load_twin(events_path: pathlib.Path):
    """Shared loader: projected state + motion paths + anomaly findings
    from one canonical log. (ask/recommend CLIs and tests.)"""
    events = list(read_events(events_path))
    state = State()
    for ev in events:
        state.apply(ev)
    paths = motion.build_paths(events)
    findings = anomaly.run_anomaly_scan(events)
    return state, paths, findings


def parse_query(text: str) -> tuple[str, str | None]:
    """Template intent match -> (query_type, argument). Unknown
    templates => ("unknown", text). The LLM seam: a future intent
    parser returns the same tuple — the answer layer never changes."""
    t = " ".join(text.strip().lower().split())
    for pattern, qtype in (
        (r"^(?:where is|where)\s+(\S+)$", "where"),
        (r"^(?:status|order)\s+(\S+)$", "status"),
        (r"^dwell\s+(\S+)$", "dwell"),
    ):
        m = re.match(pattern, t)
        if m:
            return qtype, m.group(1)
    if re.match(r"^alerts?(?:\s+recent)?$", t):
        return "alerts", None
    if t == "wip":
        return "wip", None
    if re.match(r"^anomal(?:y|ies)$", t):
        return "anomalies", None
    return "unknown", text


def _cite(ev: dict) -> Citation:
    ref = ev.get("unit_id") or ev.get("order_id") or ev.get("zone")
    return Citation(ts=ev["ts"], event=ev["event"], ref=ref)


def citation_holds(citation: Citation, events: list[dict]) -> bool:
    """Grounding check: a citation resolves to a real log event with
    the cited ts + event and a consistent ref."""
    for ev in events:
        if (ev.get("ts") == citation.ts
                and ev.get("event") == citation.event):
            refs = {ev.get("unit_id"), ev.get("order_id"), ev.get("zone")}
            if citation.ref is None or citation.ref in refs:
                return True
    return False


# --- answer layer -------------------------------------------------------------


def answer(question: str, events: list[dict], state: State,
           findings: list[anomaly.Finding]) -> Answer:
    """Dispatch a question to its template answerer. Every answerer
    builds citations from the actual event dicts it read."""
    qtype, arg = parse_query(question)
    if qtype == "where":
        return _answer_where(arg, question, events, state)
    if qtype == "status":
        return _answer_status(arg, question, events, state)
    if qtype == "dwell":
        return _answer_dwell(arg, question, events)
    if qtype == "alerts":
        return _answer_alerts(question, state)
    if qtype == "wip":
        return _answer_wip(question, events, state)
    if qtype == "anomalies":
        return _answer_anomalies(question, findings)
    return Answer(
        question=question,
        text=("I can't answer that — no template matched. Known queries: "
              "where <unit>, status <order>, dwell <unit>, alerts, wip, "
              "anomalies."),
        citations=())


def _answer_where(unit: str, question: str, events: list[dict],
                  state: State) -> Answer:
    unit = unit.upper()
    unit_events = [ev for ev in events if ev.get("unit_id") == unit]
    if not unit_events:
        return Answer(question, f"no evidence in the log for {unit}", ())
    info = state.units.get(unit)
    if info is not None:
        return Answer(question,
                      f"{unit} is at {info['zone']} (order {info['order']})",
                      (_cite(unit_events[-1]),))
    # not in flight: shipped, or packed and waiting
    order_id = next((ev.get("order_id") for ev in reversed(unit_events)
                     if ev.get("order_id")), None)
    row = state.orders.get(order_id) if order_id else None
    if row is not None and row["status"] == "shipped":
        shipped = next((ev for ev in reversed(events)
                        if ev.get("event") == "order.shipped"
                        and ev.get("order_id") == order_id), None)
        if shipped is not None:
            return Answer(question,
                          f"{unit} shipped with {order_id} at "
                          f"{shipped['ts'][11:16]}",
                          (_cite(shipped),))
    packed = next((ev for ev in reversed(unit_events)
                   if ev.get("event") == "order.packed"), None)
    if packed is not None:
        return Answer(question,
                      f"{unit} packed at {packed['ts'][11:16]}, "
                      f"awaiting shipment",
                      (_cite(packed),))
    last = unit_events[-1]
    return Answer(question,
                  f"{unit} last seen: {last['event']} at "
                  f"{last.get('zone', '-')} at {last['ts'][11:16]}",
                  (_cite(last),))


def _answer_status(order: str, question: str, events: list[dict],
                   state: State) -> Answer:
    order = order.upper()
    row = state.orders.get(order)
    if row is None:
        return Answer(question, f"no evidence in the log for {order}", ())
    cites: list[Citation] = []
    received = next((ev for ev in events
                     if ev.get("event") == "order.received"
                     and ev.get("order_id") == order), None)
    if received is not None:
        cites.append(_cite(received))
    last_by_unit: dict[str, dict] = {}
    for ev in events:
        if ev.get("order_id") == order and ev.get("unit_id"):
            last_by_unit[ev["unit_id"]] = ev
    for uid in sorted(last_by_unit):
        cites.append(_cite(last_by_unit[uid]))
    text = (f"{order}: {row['status']} — {row['customer']}, due "
            f"{row['due']}, {len(row['packed'])}/{len(row['units'])} "
            f"units packed")
    return Answer(question, text, tuple(cites))


def _answer_dwell(unit: str, question: str, events: list[dict]) -> Answer:
    unit = unit.upper()
    dwells = [d for d in anomaly.unit_dwells(events) if d.unit_id == unit]
    if not dwells:
        return Answer(question, f"no evidence in the log for {unit}", ())
    lines = []
    cites: list[Citation] = []
    for d in dwells:
        end = d.departure_ev["ts"][11:16] if d.departure_ev else "open"
        lines.append(f"  - {d.zone}: {d.minutes:.0f} min "
                     f"(arrival {d.arrival_ev['ts'][11:16]} -> {end}"
                     + (", censored at log end" if d.censored else "") + ")")
        cites.append(_cite(d.arrival_ev))
        if d.departure_ev is not None:
            cites.append(_cite(d.departure_ev))
    text = f"dwell history for {unit}:\n" + "\n".join(lines)
    return Answer(question, text, tuple(cites))


def _answer_alerts(question: str, state: State) -> Answer:
    if not state.alerts:
        return Answer(question, "no alerts in the log", ())
    parts = []
    for ev in state.alerts:
        meta = ev.get("meta") or {}
        note = meta.get("note") or meta.get("reason") or "-"
        where = ev.get("zone") or "adapter"
        parts.append(f"{ev['ts'][11:16]} {where}: {note}")
    text = f"{len(state.alerts)} alert(s):\n" + "\n".join(
        f"  - {p}" for p in parts)
    return Answer(question, text, tuple(_cite(ev) for ev in state.alerts))


def _answer_wip(question: str, events: list[dict], state: State) -> Answer:
    if not state.units:
        unit_events = [ev for ev in events if ev.get("unit_id")]
        if not unit_events:
            return Answer(question, "no unit activity in the log", ())
        last_by_unit: dict[str, dict] = {}
        for ev in unit_events:
            last_by_unit[ev["unit_id"]] = ev
        cites = tuple(
            _cite(ev) for ev in
            sorted(last_by_unit.values(), key=lambda e: e["ts"]))
        return Answer(question,
                      "no units in flight — every unit left the floor "
                      "(packed or shipped)", cites)
    lines = []
    cites: list[Citation] = []
    for uid in sorted(state.units):
        info = state.units[uid]
        lines.append(f"  - {uid} at {info['zone']} (order {info['order']})")
        placing = [ev for ev in events
                   if ev.get("unit_id") == uid
                   and ev.get("event") in ("unit.stage.enter",
                                           "material.intake",
                                           "order.packed")]
        if placing:
            cites.append(_cite(placing[-1]))
    total = sum(state.wip().values())
    text = f"WIP {total} unit(s) in flight:\n" + "\n".join(lines)
    return Answer(question, text, tuple(cites))


def _answer_anomalies(question: str,
                      findings: list[anomaly.Finding]) -> Answer:
    if not findings:
        return Answer(question,
                      "clean under all detectors (topology, dwell, "
                      "ts-order)", ())
    lines = []
    cites: list[Citation] = []
    for f in findings:
        lines.append(f"  - [{f.severity}] {f.kind} {f.unit_id or '-'} "
                     f"@ {f.zone or '-'}: {f.detail}")
        for ev in f.evidence:
            cites.append(_cite(ev))
    text = f"{len(findings)} finding(s):\n" + "\n".join(lines)
    return Answer(question, text, tuple(cites))


# --- CLI ----------------------------------------------------------------------


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Ask the factory — grounded answers over the "
                    "canonical log (citations required, no speculation).")
    parser.add_argument("question", nargs="+")
    parser.add_argument("--events", type=pathlib.Path,
                        default=pathlib.Path("run/events.jsonl"))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    question = " ".join(args.question)
    events = list(read_events(args.events))
    state = State()
    for ev in events:
        state.apply(ev)
    findings = anomaly.run_anomaly_scan(events)

    a = answer(question, events, state, findings)
    if args.json:
        print(json.dumps({"question": a.question, "text": a.text,
                          "citations": [asdict(c) for c in a.citations]},
                         indent=2))
    else:
        print(a.text)
        for c in a.citations:
            print(f"  cited: {c.ts} {c.event} ({c.ref})")


if __name__ == "__main__":
    main()