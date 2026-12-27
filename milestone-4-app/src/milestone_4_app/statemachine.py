"""Machine state machines — states + transitions as events with guards (3.2).

The work-centers from ``hierarchy.json`` are the machines (data, not
code — the tree is the only place machines are declared). Their state is
a **pure fold of the event log**: at any timestamp t, a machine's state
equals the state derived by folding exactly the events up to t. That is
the no-drift contract — "what the machine did" and "what the twin
thinks" cannot diverge, because the twin has nothing else to think with.

State vocabulary (AMS 300-1 dynamic flows, equipment-grade):

- ``idle``              — resting; no job in progress
- ``up_and_busy``       — processing ``job_id`` (the order it works on)
- ``down_pre_planned``  — planned stop (changeover, maintenance window)
- ``down_remedial``     — unplanned stop awaiting remediation

Transitions are **events with guards**, declared as data (``TRANSITIONS``
below): each carries the events that may trigger it, the states it may
fire from, and a named guard. Guards are predicates over (state, event);
a failed guard or a missing transition is a **rejected event** —
recorded with its reason, never silently applied, never silently dropped.
Repetition of an already-true fact (a second pineapple arriving at a
center already busy on the same job) is a no-op, not a rejection: the
log repeats itself, the twin does not.

The canonical log reaches machines through a **declared mapping**
(``derive_machine_events``), one rule per event type, each citing the
floor's own records:

- ``entity_created`` / ``entity_step_passed`` at step X → ``job_started``
  at X's work-center (job = the entity's order; chain of custody via the
  entity index — unknown entity or step is a loud ``StateError``).
- ``entity_packed`` → ``job_started`` at the work-center where the
  box_out currently stands (the pack bench — no hard-coded step name).
- ``count_checked`` at step X → ``job_completed``: the batch boundary is
  the floor's own completion record. Declared boundary steps (``shipped``)
  have no work-center and are skipped; an undeclared step fails loud.
- ``inspection_recorded`` with ``gate != "pass"`` → ``fault_declared``
  at the inspected entity's work-center (remedial state).
- ``entity_rejected`` / ``entity_disposed`` → ``remedial_complete``.
- ``cycle_closed`` → ``order_cycle_closed`` at every work-center: the
  order's end closes any job still open on it (idempotent when already
  idle; a center busy on a DIFFERENT order is an anomaly — rejected).

No floor signal exists for planned stops or remediation in the committed
log (clean shift: every gate passed, nothing rejected, no maintenance) —
the vocabulary declares them anyway; synthetic streams exercise them,
and the real-log fold never enters them. That absence is honest: the log
records what happened, and the twin derives only what it records.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from . import hierarchy, registry
from .store import iter_jsonl

# ---------------------------------------------------------------------------
# the vocabulary — data, not code
# ---------------------------------------------------------------------------
STATES = ("idle", "up_and_busy", "down_pre_planned", "down_remedial")
INITIAL_STATE = "idle"


@dataclass(frozen=True)
class Transition:
    event: str
    from_states: tuple[str, ...]
    to: str
    guard: str


TRANSITIONS: tuple[Transition, ...] = (
    Transition("job_started", ("idle",), "up_and_busy", "always"),
    Transition("job_completed", ("up_and_busy",), "idle", "job_matches"),
    Transition("planned_stop", ("idle", "up_and_busy"), "down_pre_planned",
               "reason_present"),
    Transition("planned_stop_cleared", ("down_pre_planned",), "idle",
               "always"),
    Transition("fault_declared", ("up_and_busy",), "down_remedial",
               "reason_present"),
    Transition("remedial_complete", ("down_remedial",), "idle", "always"),
    Transition("order_cycle_closed", ("up_and_busy",), "idle",
               "job_matches"),
)

EVENTS = tuple(sorted({t.event for t in TRANSITIONS}))


class StateError(ValueError):
    """The fold cannot proceed honestly — broken chain, unknown step, or
    contract drift. Loud, like everything else here."""


# ---------------------------------------------------------------------------
# machine events — the transition currency (every one carries its evidence)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class MachineEvent:
    at: str                      # source record timestamp (string-comparable
                                 # within one log; the log's own clock)
    machine: str                 # work-center node id
    event: str
    job_id: str | None = None
    reason: str | None = None
    source: dict | None = None   # evidence ref: {"line": n, "event_id": ...}


# ---------------------------------------------------------------------------
# guards — named predicates over (state, event)
# ---------------------------------------------------------------------------
def _always(state: "MachineState", event: MachineEvent) -> bool:
    return True


def _job_matches(state: "MachineState", event: MachineEvent) -> bool:
    return event.job_id is not None and event.job_id == state.job_id


def _reason_present(state: "MachineState", event: MachineEvent) -> bool:
    return bool(event.reason)


GUARDS = {
    "always": _always,
    "job_matches": _job_matches,
    "reason_present": _reason_present,
}


@dataclass
class MachineState:
    state: str = INITIAL_STATE
    job_id: str | None = None

    def render(self) -> str:
        """The AMS 300-1 reading: 'up-and-busy-on-job-ORD-2026-0001'."""
        if self.state == "up_and_busy" and self.job_id:
            return f"up-and-busy-on-job-{self.job_id}"
        return self.state


# ---------------------------------------------------------------------------
# the fold — pure function of (machine events); history is append-only
# ---------------------------------------------------------------------------
@dataclass
class MachineRun:
    """One machine's fold: current state + the append-only history that
    produced it. The history is the no-drift artifact — a correct fold
    only ever APPENDS to it; a drifting twin would rewrite the past."""
    machine: str
    current: MachineState = field(default_factory=MachineState)
    history: list[dict] = field(default_factory=list)   # {ts, state, job_id}


@dataclass
class Rejection:
    at: str
    machine: str
    event: str
    state: str
    job_id: str | None
    reason: str
    source: dict | None

    def as_dict(self) -> dict:
        return {"at": self.at, "machine": self.machine, "event": self.event,
                "state": self.state, "job_id": self.job_id,
                "reason": self.reason, "source": self.source}


@dataclass
class FoldResult:
    machines: dict[str, MachineRun]
    rejections: list[Rejection]
    applied: list[MachineEvent]

    def states(self) -> dict[str, str]:
        return {m: run.current.render() for m, run in self.machines.items()}

    def as_dict(self) -> dict:
        return {
            "machines": {
                m: {"state": run.current.state, "job_id": run.current.job_id,
                    "rendered": run.current.render(),
                    "history": run.history}
                for m, run in self.machines.items()
            },
            "rejections": [r.as_dict() for r in self.rejections],
            "applied": [
                {"at": e.at, "machine": e.machine, "event": e.event,
                 "job_id": e.job_id, "reason": e.reason, "source": e.source}
                for e in self.applied
            ],
        }


def machines_in(tree: dict) -> list[str]:
    """The machines are the work-centers the hierarchy declares — read
    from the tree, never hard-coded here."""
    return [n["id"] for n in tree["nodes"] if n["level"] == "work-center"]


def fold(events: Iterable[MachineEvent], machines: list[str]) -> FoldResult:
    """Apply machine events to machine states. Pure: same events in, same
    fold out; history only ever grows."""
    runs = {m: MachineRun(machine=m) for m in machines}
    rejections: list[Rejection] = []
    applied: list[MachineEvent] = []

    for event in events:
        run = runs.get(event.machine)
        if run is None:
            rejections.append(Rejection(
                at=event.at, machine=event.machine, event=event.event,
                state="<unknown machine>", job_id=event.job_id,
                reason=f"machine {event.machine!r} is not a declared "
                       f"work-center", source=event.source))
            continue

        cur = run.current

        # Repetition of an already-true fact is a no-op, not a transition:
        # a second unit arriving at a center already busy on the SAME job.
        if event.event == "job_started" and cur.state == "up_and_busy" \
                and cur.job_id == event.job_id and event.job_id:
            continue

        # The order's end is idempotent: a center already idle has no
        # open job to close — repetition of a settled fact, not an
        # anomaly. (Busy on a DIFFERENT order still fails the guard and
        # is rejected; a down center is a genuine straddle-anomaly.)
        if event.event == "order_cycle_closed" and cur.state == "idle":
            continue

        transition = next((t for t in TRANSITIONS
                           if t.event == event.event
                           and cur.state in t.from_states), None)
        if transition is None:
            legal = sorted(t.event for t in TRANSITIONS
                           if cur.state in t.from_states)
            rejections.append(Rejection(
                at=event.at, machine=event.machine, event=event.event,
                state=cur.state, job_id=cur.job_id,
                reason=f"no transition for {event.event!r} from "
                       f"{cur.state!r} (legal here: {legal})",
                source=event.source))
            continue

        guard = GUARDS[transition.guard]
        if not guard(cur, event):
            if transition.guard == "job_matches":
                why = (f"guard {transition.guard!r} failed: event job_id="
                       f"{event.job_id!r} vs state job_id={cur.job_id!r}")
            else:
                why = f"guard {transition.guard!r} failed"
            rejections.append(Rejection(
                at=event.at, machine=event.machine, event=event.event,
                state=cur.state, job_id=cur.job_id,
                reason=why, source=event.source))
            continue

        cur.state = transition.to
        # Invariant: a job is active only while the machine is up and
        # busy on it. The down states carry no job — the vocabulary has
        # no resume transition, so a stop ends the job's run at this
        # center (the log records no resumption, and the twin invents none).
        cur.job_id = event.job_id if transition.to == "up_and_busy" else None
        run.history.append({"ts": event.at, "state": cur.state,
                            "job_id": cur.job_id})
        applied.append(event)

    return FoldResult(machines=runs, rejections=rejections, applied=applied)


# ---------------------------------------------------------------------------
# the mapping — canonical log events -> machine events (declared rules)
# ---------------------------------------------------------------------------
# Flow kinds are the registry kinds whose placement attaches them to
# steps — derived from the hierarchy contract, never hard-coded.
FLOW_ATTACH = "step"


def flow_kinds(tree: dict) -> set[str]:
    """Kinds that attach to steps — the material flow of the plant.

    Public API: kpi.py derives WIP eligibility off the same declaration —
    one derivation, two consumers, no drift between them.
    """
    return {kind for kind, placement in (tree.get("placements") or {}).items()
            if placement.get("attach") == FLOW_ATTACH}


def _center_for_step(tree: dict, step: str, line: int,
                     event_id: str | None) -> str:
    """step → work-center, or a loud failure. Declared boundary steps
    (post-floor, e.g. ``shipped``) return None — the hierarchy already
    declared they have no work-center; an UNdeclared step is drift."""
    center = hierarchy.step_center_map(tree).get(step)
    if center is not None:
        return center
    if step in (tree.get("boundary_steps") or {}):
        return None
    raise StateError(
        f"line {line} ({event_id}): step {step!r} maps to no work-center "
        f"and is not a declared boundary step")


def derive_machine_events(records: Iterable[tuple[int, dict]],
                          tree: dict) -> list[MachineEvent]:
    """The declared mapping over canonical log records (line_number, record).

    Pure: it reads the log and emits machine events with their evidence.
    Chain-of-custody failures (unknown entity, unknown step) raise —
    the fold cannot place activity it cannot locate.
    """
    center_map = hierarchy.step_center_map(tree)
    boundary = set(tree.get("boundary_steps") or {})
    flows = flow_kinds(tree)
    index = hierarchy.EntityIndex()
    events: list[MachineEvent] = []

    for line, record in records:
        etype = record.get("type")
        payload = record.get("payload") or {}
        at = record.get("at") or ""
        event_id = record.get("event_id")
        source = {"line": line, "event_id": event_id}
        index.ingest(record, line)

        def emit(center: str | None, event: str, **kw) -> None:
            if center is None:          # declared boundary step: no machine
                return
            events.append(MachineEvent(at=at, machine=center, event=event,
                                       source=source, **kw))

        if etype == "entity_created":
            kind = payload.get("kind")
            if kind not in registry.KINDS:
                raise StateError(
                    f"line {line} ({event_id}): unknown kind {kind!r}")
            if kind not in flows:
                continue                  # not a flow entity (e.g. camera)
            step = payload.get("step")
            center = _center_for_step(tree, step, line, event_id)
            emit(center, "job_started", job_id=payload.get("order_id"))

        elif etype == "entity_step_passed":
            entity_id = payload.get("entity_id")
            row = index.entities.get(entity_id)
            if row is None:
                raise StateError(
                    f"line {line} ({event_id}): entity {entity_id!r} passed "
                    f"step {payload.get('step')!r} but was never created — "
                    f"broken chain of custody")
            center = _center_for_step(tree, payload.get("step"), line,
                                      event_id)
            emit(center, "job_started", job_id=row.order_id)

        elif etype == "entity_packed":
            # Packing work happens where the box_out stands — the index
            # knows; no hard-coded step name.
            box_out_id = payload.get("box_out_id")
            row = index.entities.get(box_out_id)
            if row is None:
                raise StateError(
                    f"line {line} ({event_id}): entity_packed cites unknown "
                    f"box_out {box_out_id!r}")
            center = _center_for_step(tree, row.step, line, event_id)
            emit(center, "job_started", job_id=row.order_id)

        elif etype == "count_checked":
            # The batch boundary is the floor's own completion record.
            center = _center_for_step(tree, payload.get("step"), line,
                                      event_id)
            emit(center, "job_completed", job_id=payload.get("order_id"))

        elif etype == "inspection_recorded":
            gate = payload.get("gate")
            if gate == "pass":
                continue                  # the clean shift's honest record
            row = index.entities.get(payload.get("entity_id"))
            if row is None:
                raise StateError(
                    f"line {line} ({event_id}): inspection of unknown "
                    f"entity {payload.get('entity_id')!r}")
            center = _center_for_step(tree, row.step, line, event_id)
            emit(center, "fault_declared",
                 reason=f"inspection {payload.get('inspection_id')} gate "
                        f"{gate}")

        elif etype in ("entity_rejected", "entity_disposed"):
            row = index.entities.get(payload.get("entity_id"))
            if row is None:
                raise StateError(
                    f"line {line} ({event_id}): {etype} of unknown entity "
                    f"{payload.get('entity_id')!r}")
            center = _center_for_step(tree, row.step, line, event_id)
            emit(center, "remedial_complete",
                 reason=f"{etype} {payload.get('entity_id')}")

        elif etype == "cycle_closed":
            # The order's end closes any job still open on it — at every
            # work-center (idempotent when idle; a different-order job is
            # an anomaly the fold will reject and record).
            for machine in machines_in(tree):
                events.append(MachineEvent(
                    at=at, machine=machine, event="order_cycle_closed",
                    job_id=payload.get("order_id"), source=source))

    return events


def fold_log(events_path: str | Path,
             hierarchy_path: str | Path | None = None) -> dict:
    """Fold a canonical log into machine state — the CLI's entry point."""
    tree = hierarchy.load_hierarchy(hierarchy_path)
    records = list(iter_jsonl(events_path))
    machine_events = derive_machine_events(records, tree)
    result = fold(machine_events, machines_in(tree))
    report = result.as_dict()
    report["path"] = str(events_path)
    report["machines_declared"] = machines_in(tree)
    report["machine_events_derived"] = len(machine_events)
    return report


def vocab() -> dict:
    """The vocabulary as data — gate evidence for 3.2's 'states +
    transitions as events with guards'."""
    return {
        "states": list(STATES),
        "initial": INITIAL_STATE,
        "events": list(EVENTS),
        "transitions": [
            {"event": t.event, "from": list(t.from_states), "to": t.to,
             "guard": t.guard}
            for t in TRANSITIONS
        ],
        "guards": sorted(GUARDS),
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="m4-state",
        description="Machine state machines: fold a canonical log into "
                    "work-center state, or dump the guarded vocabulary.")
    sub = parser.add_subparsers(dest="command", required=True)
    p_fold = sub.add_parser("fold", help="fold a log into machine state")
    p_fold.add_argument("--events", required=True)
    sub.add_parser("vocab", help="print states + transitions + guards")
    args = parser.parse_args(argv)

    try:
        if args.command == "vocab":
            print(json.dumps(vocab(), indent=2, sort_keys=True))
            return 0
        report = fold_log(args.events)
        print(json.dumps(report, indent=2, sort_keys=True))
        # Rejections are loud: a fold that had to refuse events exits
        # non-zero, the same discipline as the hierarchy's resolve.
        return 1 if report["rejections"] else 0
    except (StateError, hierarchy.HierarchyError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

__all__ = [
    "STATES", "INITIAL_STATE", "TRANSITIONS", "EVENTS", "GUARDS",
    "StateError", "MachineEvent", "MachineState", "MachineRun", "Rejection",
    "FoldResult", "fold", "derive_machine_events", "fold_log", "machines_in",
    "flow_kinds",
    "vocab", "main",
]