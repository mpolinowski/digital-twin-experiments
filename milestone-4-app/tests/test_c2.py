"""C2 — machine state machines: states + transitions as events with guards.

No mocks, no network. The no-drift headline runs over the REAL committed
log at the raw-record level: for every prefix of the log, the fold's
derived state must equal the state derived from exactly that prefix —
the twin's history is append-only and never rewrites the past. The busy
windows asserted here are hand-derived from the log itself (first
material event at a step → the floor's own count_checked for that step),
not computed by the code under test — an oracle that agrees with itself
proves nothing.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from milestone_4_app import hierarchy, statemachine
from milestone_4_app.statemachine import (
    MachineEvent, StateError, derive_machine_events, fold, fold_log,
    machines_in, vocab,
)
from milestone_4_app.store import iter_jsonl

APP_DIR = Path(__file__).resolve().parents[1]
M1_LOG = APP_DIR.parent / "milestone-1-app" / "run" / "events.jsonl"
ORDER = "ORD-2026-0001"

# Hand-derived from the committed log: each work-center's window opens
# at its first material event and closes at its own count_checked.
# (receiving 07:12→08:05, quality 08:10→08:10, cut 08:15→08:16,
#  canning 08:21→08:22, packing 08:27→08:40, loading 08:45→08:46)
EXPECTED_WINDOWS = {
    "WC-RECV": ("2026-12-25T07:12:00", "2026-12-25T08:05:00"),
    "WC-QUAL": ("2026-12-25T08:10:00", "2026-12-25T08:10:00"),
    "WC-CUT": ("2026-12-25T08:15:00", "2026-12-25T08:16:00"),
    "WC-CANN": ("2026-12-25T08:21:00", "2026-12-25T08:22:00"),
    "WC-PACK": ("2026-12-25T08:27:00", "2026-12-25T08:40:00"),
    "WC-LOAD": ("2026-12-25T08:45:00", "2026-12-25T08:46:00"),
}


def _fold_real_log():
    tree = hierarchy.load_hierarchy()
    records = list(iter_jsonl(M1_LOG))
    events = derive_machine_events(records, tree)
    return fold(events, machines_in(tree)), tree, records, events


# ---------------------------------------------------------------------------
# the vocabulary — data, not code
# ---------------------------------------------------------------------------
def test_vocabulary_is_data_with_named_guards():
    v = vocab()

    assert v["states"] == ["idle", "up_and_busy", "down_pre_planned",
                           "down_remedial"]
    assert v["initial"] == "idle"
    assert set(v["guards"]) <= {"always", "job_matches", "reason_present"}
    states = set(v["states"])
    for t in v["transitions"]:
        assert t["to"] in states
        assert set(t["from"]) <= states
        assert t["guard"] in v["guards"]
    # The gate's equipment vocabulary is present, job included.
    events = set(v["events"])
    assert {"job_started", "job_completed", "planned_stop",
            "fault_declared", "remedial_complete"} <= events


def test_machines_come_from_the_hierarchy_not_the_code():
    tree = hierarchy.load_hierarchy()

    assert machines_in(tree) == ["WC-RECV", "WC-QUAL", "WC-CUT", "WC-CANN",
                                 "WC-PACK", "WC-LOAD"]
    # An undeclared machine is a loud rejection, not a silent skip.
    result = fold([MachineEvent(at="t", machine="WC-GHOST",
                                event="job_started", job_id="X")],
                  machines_in(tree))
    assert len(result.rejections) == 1
    assert "not a declared work-center" in result.rejections[0].reason


# ---------------------------------------------------------------------------
# the no-drift headline — over the real committed log
# ---------------------------------------------------------------------------
def test_fold_derives_the_hand_derived_busy_windows():
    result, tree, _, _ = _fold_real_log()

    assert result.rejections == [], "the clean shift must fold clean"
    for machine, (start, end) in EXPECTED_WINDOWS.items():
        history = result.machines[machine].history
        assert [h["ts"] for h in history] == [start, end]
        assert history[0]["state"] == "up_and_busy"
        assert history[0]["job_id"] == ORDER
        assert history[1]["state"] == "idle"
        assert history[1]["job_id"] is None
        # Every machine ends the shift idle — the order closed, nothing
        # is left running on paper.
        assert result.machines[machine].current.state == "idle"


def test_no_drift_incremental_fold_only_ever_appends():
    # GIVEN the real log, folded prefix by prefix:
    tree = hierarchy.load_hierarchy()
    records = list(iter_jsonl(M1_LOG))
    batch_events = derive_machine_events(records, tree)
    batch = fold(batch_events, machines_in(tree))

    # WHEN we fold every prefix of the log, THEN each prefix's state is
    # exactly the batch fold's state at that point — and the history is
    # append-only: the batch history extends each prefix history, it
    # never rewrites it. A drifting twin would mutate the past.
    for k in range(1, len(records) + 1):
        prefix_events = derive_machine_events(records[:k], tree)
        # The derivation itself is prefix-stable too.
        assert prefix_events == batch_events[:len(prefix_events)]
        inc = fold(prefix_events, machines_in(tree))
        for machine, run in inc.machines.items():
            batch_history = batch.machines[machine].history
            assert batch_history[:len(run.history)] == run.history
            expected = run.history[-1]["state"] if run.history else "idle"
            assert run.current.state == expected
        # Rejections are append-only as well.
        assert batch.rejections[:len(inc.rejections)] == inc.rejections


def test_fold_is_pure_and_deterministic():
    first, tree, _, events = _fold_real_log()
    second = fold(events, machines_in(tree))

    assert second.as_dict() == first.as_dict()


# ---------------------------------------------------------------------------
# guards — illegal transitions are rejected as events, recorded, not applied
# ---------------------------------------------------------------------------
def _run(events, machines=("WC-A",)):
    return fold(events, list(machines))


def test_same_job_repeat_is_a_noop_not_a_rejection():
    result = _run([
        MachineEvent(at="1", machine="WC-A", event="job_started", job_id="J1"),
        MachineEvent(at="2", machine="WC-A", event="job_started", job_id="J1"),
        MachineEvent(at="3", machine="WC-A", event="job_started", job_id="J1"),
    ])

    assert result.rejections == []
    assert len(result.applied) == 1               # the fact is stated once
    assert result.machines["WC-A"].current.render() == "up-and-busy-on-job-J1"


def test_job_started_while_down_is_rejected_and_recorded():
    result = _run([
        MachineEvent(at="1", machine="WC-A", event="planned_stop",
                     reason="changeover"),
        MachineEvent(at="2", machine="WC-A", event="job_started", job_id="J2"),
    ])

    assert len(result.rejections) == 1
    rej = result.rejections[0]
    assert rej.event == "job_started" and rej.state == "down_pre_planned"
    assert "no transition" in rej.reason
    # The state did NOT change — rejected means rejected, not applied.
    assert result.machines["WC-A"].current.state == "down_pre_planned"


def test_job_completed_with_wrong_job_fails_the_guard():
    result = _run([
        MachineEvent(at="1", machine="WC-A", event="job_started", job_id="J1"),
        MachineEvent(at="2", machine="WC-A", event="job_completed",
                     job_id="J2"),
    ])

    assert len(result.rejections) == 1
    assert "job_matches" in result.rejections[0].reason
    assert result.machines["WC-A"].current.state == "up_and_busy"


def test_count_at_an_idle_center_is_rejected():
    result = _run([
        MachineEvent(at="1", machine="WC-A", event="job_completed",
                     job_id="J1"),
    ])

    assert len(result.rejections) == 1
    assert result.machines["WC-A"].current.state == "idle"


def test_fault_declared_while_idle_is_rejected():
    result = _run([
        MachineEvent(at="1", machine="WC-A", event="fault_declared",
                     reason="seal leak"),
    ])

    assert len(result.rejections) == 1
    assert result.machines["WC-A"].current.state == "idle"


def test_planned_stop_without_reason_is_rejected_by_guard():
    result = _run([
        MachineEvent(at="1", machine="WC-A", event="planned_stop"),
    ])

    assert len(result.rejections) == 1
    assert "reason_present" in result.rejections[0].reason


def test_fault_to_remediation_path_honours_the_vocabulary():
    result = _run([
        MachineEvent(at="1", machine="WC-A", event="job_started", job_id="J1"),
        MachineEvent(at="2", machine="WC-A", event="fault_declared",
                     reason="seal leak"),
        MachineEvent(at="3", machine="WC-A", event="remedial_complete",
                     reason="seal reseated"),
        MachineEvent(at="4", machine="WC-A", event="job_started", job_id="J2"),
    ])

    assert result.rejections == []
    history = result.machines["WC-A"].history
    assert [h["state"] for h in history] == [
        "up_and_busy", "down_remedial", "idle", "up_and_busy"]
    # The down states carry no job — a stop ends the job's run there.
    assert history[1]["job_id"] is None


def test_cycle_closed_with_a_different_order_job_is_rejected():
    result = _run([
        MachineEvent(at="1", machine="WC-A", event="job_started", job_id="J1"),
        MachineEvent(at="2", machine="WC-A",
                     event="order_cycle_closed", job_id="J2"),
    ])

    assert len(result.rejections) == 1
    assert "job_matches" in result.rejections[0].reason
    assert result.machines["WC-A"].current.state == "up_and_busy"


def test_rejections_carry_their_evidence():
    events = [MachineEvent(at="1", machine="WC-GHOST", event="job_started",
                           source={"line": 7, "event_id": "EV-9"})]
    result = _run(events)

    assert result.rejections[0].source == {"line": 7, "event_id": "EV-9"}


# ---------------------------------------------------------------------------
# the mapping — chain of custody is enforced, boundary steps are skipped
# ---------------------------------------------------------------------------
def _records(*pairs):
    return list(pairs)


def test_mapping_rejects_broken_chain_of_custody_loud():
    tree = hierarchy.load_hierarchy()

    with pytest.raises(StateError, match="never created"):
        derive_machine_events(_records(
            (1, {"at": "t", "event_id": "E1", "type": "entity_step_passed",
                 "payload": {"entity_id": "PIN-001", "step": "quality"}})),
            tree)

    with pytest.raises(StateError, match="grilling"):
        derive_machine_events(_records(
            (1, {"at": "t", "event_id": "E2", "type": "count_checked",
                 "payload": {"step": "grilling", "order_id": "J1"}})),
            tree)

    with pytest.raises(StateError, match="unknown entity"):
        derive_machine_events(_records(
            (1, {"at": "t", "event_id": "E3",
                 "type": "inspection_recorded",
                 "payload": {"entity_id": "PIN-999", "gate": "fail",
                             "inspection_id": "INQ-999"}})),
            tree)


def test_boundary_step_derives_no_machine_event():
    tree = hierarchy.load_hierarchy()

    events = derive_machine_events(_records(
        (1, {"at": "t", "event_id": "E1", "type": "count_checked",
             "payload": {"step": "shipped", "order_id": ORDER,
                         "counted": 4, "expected": 4}})),
        tree)

    assert events == []          # 'shipped' is a declared boundary: no machine


def test_cli_fold_exits_zero_clean_and_nonzero_on_rejections(tmp_path,
                                                             capsys):
    assert statemachine.main(["fold", "--events", str(M1_LOG)]) == 0
    capsys.readouterr()

    # A count at a center that never opened: the fold records the
    # rejection and exits loud.
    log = tmp_path / "events.jsonl"
    log.write_text(json.dumps(
        {"at": "2026-12-25T08:00:00", "event_id": "EV-1",
         "type": "count_checked",
         "payload": {"step": "cut", "order_id": ORDER,
                     "counted": 1, "expected": 1}}) + "\n")
    assert statemachine.main(["fold", "--events", str(log)]) == 1
    report = json.loads(capsys.readouterr().out)
    assert len(report["rejections"]) == 1

    # A broken chain is refused outright (nonzero, nothing printed as a
    # fold result).
    bad = tmp_path / "bad.jsonl"
    bad.write_text(json.dumps(
        {"at": "t", "event_id": "EV-2", "type": "entity_step_passed",
         "payload": {"entity_id": "PIN-404", "step": "cut"}}) + "\n")
    assert statemachine.main(["fold", "--events", str(bad)]) == 1
    assert "refused" in capsys.readouterr().err