"""C3 — KPI service + alarms: derived, read-only, asserted against the
REAL committed log. No mocks, no network, no synthetic stand-ins for the
headline numbers.

Every KPI figure below is hand-derived from the log's own records (the
timestamps cited in the docstrings are the oracle — read them off
milestone-1-app/run/events.jsonl), never computed by the code under test.
The canonical log is never modified: the sidecar tests hash it before and
after, because append-only means append-only.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from milestone_4_app import alarms, hierarchy, kpi
from milestone_4_app.kpi import KpiError
from milestone_4_app.store import iter_jsonl

APP_DIR = Path(__file__).resolve().parents[1]
M1_LOG = APP_DIR.parent / "milestone-1-app" / "run" / "events.jsonl"
ORDER = "ORD-2026-0001"


def _real_records():
    return list(iter_jsonl(M1_LOG))


def _tree():
    return hierarchy.load_hierarchy()


# ---------------------------------------------------------------------------
# cycle time — hand-derived from the log's own timestamps
# ---------------------------------------------------------------------------
def test_cycle_times_match_hand_derived_windows():
    records, tree = _real_records(), _tree()

    cycles = kpi.cycle_times(records, tree)

    # Hand-derived: first material event at each step -> the floor's own
    # count_checked for that step.
    expected = {
        # step:      (start,         end,           minutes)
        "receiving": ("2026-12-25T07:12:00", "2026-12-25T08:05:00", 53.0),
        "quality":   ("2026-12-25T08:10:00", "2026-12-25T08:10:00", 0.0),
        "cut":       ("2026-12-25T08:15:00", "2026-12-25T08:16:00", 1.0),
        "canning":   ("2026-12-25T08:21:00", "2026-12-25T08:22:00", 1.0),
        "packing":   ("2026-12-25T08:27:00", "2026-12-25T08:40:00", 13.0),
        "loading":   ("2026-12-25T08:45:00", "2026-12-25T08:46:00", 1.0),
        # boundary step: window opens at order_shipped, closes at its count
        "shipped":   ("2026-12-25T09:50:00", "2026-12-25T10:05:00", 15.0),
    }
    for step, (start, end, minutes) in expected.items():
        got = cycles["per_step"][step]
        assert got["start"] == start and got["end"] == end
        assert got["minutes"] == minutes
    assert cycles["per_step"]["shipped"]["boundary"] is True

    order = cycles["order"]
    # 07:12 first material -> 09:50 shipped = 158 min production;
    # -> 10:06 cycle_closed = 174 min order cycle.
    assert order["first_material_at"] == "2026-12-25T07:12:00"
    assert order["shipped_at"] == "2026-12-25T09:50:00"
    assert order["cycle_closed_at"] == "2026-12-25T10:06:00"
    assert order["production_minutes"] == 158.0
    assert order["order_minutes"] == 174.0


# ---------------------------------------------------------------------------
# WIP age — declared completion rules, hand-derived checkpoints
# ---------------------------------------------------------------------------
def test_wip_age_checkpoints_match_hand_derived_counts():
    records, tree = _real_records(), _tree()

    # Completion rules (declared in kpi.py): box_in at quality count
    # (08:10), pineapple at cut count (08:16), can at packing count
    # (08:40), box_out at order_shipped (09:50).
    # Box_outs are created SEQUENTIALLY: 08:27 / 08:30 / 08:33 / 08:36 —
    # the log's own record, so only BOXOUT-1 exists at 08:28.
    snapshots = {
        # as-of:  expected count, oldest (id, age_min)
        "2026-12-25T08:05:00": (2, ("BOXIN-01", 53.0)),
        "2026-12-25T08:10:00": (24, ("PIN-001", 0.0)),    # boxes complete
        "2026-12-25T08:28:00": (25, ("CAN-001", 7.0)),    # +1 box_out only
        "2026-12-25T08:36:00": (28, ("CAN-001", 15.0)),   # peak: all 4 boxes
        "2026-12-25T08:40:00": (4, ("BOXOUT-1", 13.0)),   # cans complete
        "2026-12-25T08:46:00": (4, ("BOXOUT-1", 19.0)),
        "2026-12-25T09:50:00": (0, None),                 # shipped: clear
        "2026-12-25T10:06:00": (0, None),
    }
    for as_of, (count, oldest) in snapshots.items():
        wip = kpi.wip_at(records, tree, as_of)
        assert wip["count"] == count, f"count at {as_of}"
        if oldest is None:
            assert wip["oldest"] is None
        else:
            assert wip["oldest"]["entity_id"] == oldest[0]
            assert wip["oldest"]["age_minutes"] == oldest[1], f"age at {as_of}"


def test_wip_excludes_scrap_but_the_clean_log_has_none():
    records, tree = _real_records(), _tree()
    # The committed log carries no entity_rejected/entity_disposed —
    # the scrap-exclusion rule is declared, and exercised on synthetic
    # records here (the rule, not the log, is what we assert).
    syn = [(1, {"at": "2026-12-25T07:00:00", "event_id": "EV-1",
                "type": "entity_created",
                "payload": {"created_at": "2026-12-25T07:00:00",
                            "entity_id": "CAN-9", "kind": "can",
                            "order_id": ORDER, "parent_id": "PIN-9",
                            "step": "canning"}}),
           (2, {"at": "2026-12-25T08:00:00", "event_id": "EV-2",
                "type": "entity_rejected",
                "payload": {"entity_id": "CAN-9",
                            "rejected_at": "2026-12-25T08:00:00"}})]
    wip = kpi.wip_at(syn, tree, "2026-12-25T09:00:00")
    assert wip["count"] == 0          # rejected = scrap, not WIP


# ---------------------------------------------------------------------------
# gate pass rates — the floor's own verdicts, counted
# ---------------------------------------------------------------------------
def test_gate_pass_rates_over_the_real_log():
    records = _real_records()

    gates = kpi.gate_pass_rates(records)

    # Hand-counted from the log: 24 inspections each at quality/cut/canning,
    # 4 each at packing/loading — all pass.
    assert gates["overall"] == {"passed": 80, "total": 80, "rate": 1.0}
    per_step = gates["per_step"]
    assert per_step["quality"] == {"passed": 24, "total": 24, "rate": 1.0}
    assert per_step["cut"] == {"passed": 24, "total": 24, "rate": 1.0}
    assert per_step["canning"] == {"passed": 24, "total": 24, "rate": 1.0}
    assert per_step["packing"] == {"passed": 4, "total": 4, "rate": 1.0}
    assert per_step["loading"] == {"passed": 4, "total": 4, "rate": 1.0}


# ---------------------------------------------------------------------------
# OEE — availability x performance x quality on the clean shift
# ---------------------------------------------------------------------------
def test_oee_on_the_clean_shift():
    records, tree = _real_records(), _tree()

    result = kpi.compute(records, tree)
    o = result["oee"]

    # Hand-derived: no down state anywhere in the log (C2 proved the fold
    # clean), every count reconciles (108/108), every gate passes (80/80).
    assert o["availability"] == 1.0
    assert o["performance"] == 1.0
    assert o["quality"] == 1.0
    assert o["oee"] == 1.0
    assert o["detail"]["window_minutes"] == 158.0
    assert o["detail"]["downtime_minutes"] == 0.0
    assert o["detail"]["counted"] == 108
    assert o["detail"]["expected"] == 108

    # Per-center availability: busy == planned everywhere the fold has a
    # window; the quality step's window is zero-width at the log's
    # 1-minute granularity, so the twin reports null + a reason — it does
    # not round a zero into a one.
    per_center = o["per_center_availability"]
    for center in ("WC-RECV", "WC-CUT", "WC-CANN", "WC-PACK", "WC-LOAD"):
        assert per_center[center]["availability"] == 1.0, center
    assert per_center["WC-QUAL"]["availability"] is None
    assert "zero-width" in per_center["WC-QUAL"]["reason"]


def test_oee_downtime_comes_from_the_state_fold():
    # GIVEN a synthetic log where the canning center faults at 08:20 and
    # never recovers, shipping at 09:30:
    syn = [
        (1, {"at": "2026-12-25T07:00:00", "event_id": "EV-1",
             "type": "entity_created",
             "payload": {"created_at": "2026-12-25T07:00:00",
                         "entity_id": "BOXIN-9", "kind": "box_in",
                         "order_id": ORDER, "step": "receiving"}}),
        (2, {"at": "2026-12-25T08:00:00", "event_id": "EV-2",
             "type": "count_checked",
             "payload": {"checked_at": "2026-12-25T08:00:00", "order_id": ORDER,
                         "step": "receiving", "counted": 1, "expected": 1}}),
        (3, {"at": "2026-12-25T08:10:00", "event_id": "EV-3",
             "type": "entity_created",
             "payload": {"created_at": "2026-12-25T08:10:00",
                         "entity_id": "CAN-9", "kind": "can",
                         "order_id": ORDER, "parent_id": "BOXIN-9",
                         "step": "canning"}}),
        (4, {"at": "2026-12-25T08:20:00", "event_id": "EV-4",
             "type": "inspection_recorded",
             "payload": {"inspected_at": "2026-12-25T08:20:00",
                         "entity_id": "CAN-9", "gate": "fail",
                         "step": "canning", "inspection_id": "INQ-9"}}),
        (5, {"at": "2026-12-25T09:30:00", "event_id": "EV-5",
             "type": "order_shipped",
             "payload": {"shipped_at": "2026-12-25T09:30:00",
                         "order_id": ORDER, "box_out_ids": ["BOXOUT-9"]}}),
    ]

    # WHEN the KPI fold runs:
    cycles = kpi.cycle_times(syn, _tree())
    gates = kpi.gate_pass_rates(syn)
    o = kpi.oee(syn, _tree(), cycles, gates)

    # THEN the downtime is the fold's own down-span, clipped to the
    # production window: 08:20 -> 09:30 = 70 min of a 150-min window.
    assert o["detail"]["window_minutes"] == 150.0
    assert o["detail"]["downtime_minutes"] == 70.0
    assert o["availability"] == round(80 / 150, 4)
    # The failed gate is counted honestly: quality 0/1, so OEE is 0 —
    # a clean availability number does not launder a failed gate.
    assert o["quality"] == 0.0
    assert o["oee"] == 0.0


def test_compute_is_pure_deterministic_and_clock_free():
    records, tree = _real_records(), _tree()

    first = kpi.compute(records, tree)
    second = kpi.compute(records, tree)
    assert first == second
    # as_of defaults to the log's own last timestamp — no clock read.
    assert first["as_of"] == "2026-12-25T10:06:00"
    assert kpi.compute(records, tree, t="2026-12-25T08:28:00")["as_of"] \
        == "2026-12-25T08:28:00"


def test_kpi_scope_guard_is_loud():
    tree = _tree()
    two_orders = [
        (1, {"at": "t1", "event_id": "EV-1", "type": "count_checked",
             "payload": {"step": "cut", "order_id": "ORD-A",
                         "counted": 1, "expected": 1}}),
        (2, {"at": "t2", "event_id": "EV-2", "type": "count_checked",
             "payload": {"step": "cut", "order_id": "ORD-B",
                         "counted": 1, "expected": 1}}),
    ]
    with pytest.raises(KpiError, match="per-order"):
        kpi.compute(two_orders, tree)
    with pytest.raises(KpiError, match="empty log"):
        kpi.compute([], tree)


# ---------------------------------------------------------------------------
# material fulfillment + windowed throughput (m8 T4) — hand-derived from
# the log's own box traffic:
#   07:12  BOXIN-01, BOXIN-02 entity_created            (received = 2)
#   08:30..08:39  BOXOUT-1..4 pass the packing gate     (first passes)
#   08:45  BOXOUT-1..4 pass the final gate again        (second passes —
#          the fold counts a box ONCE, at its first pass)
# ---------------------------------------------------------------------------
def test_material_fulfillment_matches_hand_derived_counts():
    records = _real_records()
    f = kpi.material_fulfillment(records)

    assert f["available"] is True
    assert f["received"] == 2          # BOXIN-01 + BOXIN-02 at 07:12
    assert f["shipped"] == 4           # BOXOUT-1..4, first gate pass
    assert f["ratio"] == 2.0           # 4 finished boxes / 2 received
    assert f["first_at"] == "2026-12-25T07:12:00"
    assert f["last_at"] == "2026-12-25T08:39:00"  # the LAST FIRST-PASS —
    # the 08:45 final-gate re-passes must NOT move it: a box becomes
    # shippable once, at its first gate verdict.
    assert "different units" in f["basis"]   # the caveat rides the payload


def _one_order(records):
    """Stamp the per-order contract onto synthetic records — the loud
    guard requires exactly one order id present somewhere."""
    return [(line, {**rec, "payload": {**rec["payload"],
                                       "order_id": "ORD-2026-0001"}})
            for line, rec in records]


def test_material_fulfillment_zero_denominator_is_unavailable_not_zero():
    records = _real_records()
    # BEFORE the first box_in (07:12): no denominator — an honest
    # "unavailable with a reason", never a fabricated 0.0 ratio.
    early = kpi.material_fulfillment(records, t="2026-12-25T06:30:00")
    assert early["available"] is False
    assert "no denominator" in early["reason"]
    assert "ratio" not in early

    # With shipped boxes but no received ones, the reason NAMES the
    # situation instead of hiding behind a zero.
    shipped_only = _one_order([
        (1, {"at": "2026-12-25T08:30:00", "event_id": "EV-B1",
             "type": "entity_created",
             "payload": {"entity_id": "BOXOUT-9", "kind": "box_out"}}),
        (2, {"at": "2026-12-25T08:31:00", "event_id": "EV-G1",
             "type": "inspection_recorded",
             "payload": {"entity_id": "BOXOUT-9", "gate": "pass"}})])
    orphan = kpi.material_fulfillment(shipped_only)
    assert orphan["available"] is False
    assert "1 box(es) shipped" in orphan["reason"]


def test_material_fulfillment_counts_gate_verdicts_not_packing_opinions():
    # A box_out created but NEVER gate-passed is not shipped; a box that
    # passes twice counts once. Synthetic, hand-counted.
    records = [
        (1, {"at": "2026-12-25T07:00:00", "event_id": "EV-I1",
             "type": "entity_created",
             "payload": {"entity_id": "BOXIN-1", "kind": "box_in"}}),
        (2, {"at": "2026-12-25T08:00:00", "event_id": "EV-O1",
             "type": "entity_created",
             "payload": {"entity_id": "BOXOUT-1", "kind": "box_out"}}),
        (3, {"at": "2026-12-25T08:01:00", "event_id": "EV-G1",
             "type": "inspection_recorded",
             "payload": {"entity_id": "BOXOUT-1", "gate": "pass"}}),
        (4, {"at": "2026-12-25T08:02:00", "event_id": "EV-G2",
             "type": "inspection_recorded",
             "payload": {"entity_id": "BOXOUT-1", "gate": "pass"}}),  # again
        (5, {"at": "2026-12-25T08:03:00", "event_id": "EV-G3",
             "type": "inspection_recorded",
             "payload": {"entity_id": "BOXOUT-2", "gate": "fail"}}),
        (6, {"at": "2026-12-25T08:04:00", "event_id": "EV-O2",
             "type": "entity_created",
             "payload": {"entity_id": "BOXOUT-2", "kind": "box_out"}}),
        (7, {"at": "2026-12-25T08:05:00", "event_id": "EV-G4",
             "type": "inspection_recorded",
             "payload": {"entity_id": "BOXOUT-3", "gate": "pass"}}),
        # A gate pass on an entity that was never CREATED is not box traffic.
    ]
    f = kpi.material_fulfillment(_one_order(records))
    assert f["received"] == 1
    assert f["shipped"] == 1        # BOXOUT-1 only: passed once, counted once
    assert f["ratio"] == 1.0


def test_material_fulfillment_and_throughput_honor_the_order_guard():
    two_orders = [
        (1, {"at": "2026-12-25T07:00:00", "event_id": "EV-1",
             "type": "entity_created", "payload": {"entity_id": "B-1",
                                                   "kind": "box_in",
                                                   "order_id": "ORD-A"}}),
        (2, {"at": "2026-12-25T08:00:00", "event_id": "EV-2",
             "type": "entity_created", "payload": {"entity_id": "B-2",
                                                   "kind": "box_in",
                                                   "order_id": "ORD-B"}}),
    ]
    with pytest.raises(KpiError, match="per-order"):
        kpi.material_fulfillment(two_orders)
    with pytest.raises(KpiError, match="per-order"):
        kpi.throughput_windows(two_orders)


def test_throughput_windows_are_cumulative_ramps_on_the_log_vocabulary():
    records = _real_records()
    tw = kpi.throughput_windows(records)

    assert tw["as_of"] == "2026-12-25T10:06:00"   # the log's own last stamp
    assert [w["minutes"] for w in tw["windows"]] == [1440, 360, 60, 30, 10, 1]
    for w in tw["windows"]:
        # Adaptive buckets: the largest divisor of the window <= 12, so
        # every edge lands on an exact minute (no half-minute stamps —
        # the log's vocabulary is minute-granularity).
        points = w["points"]
        assert len(points) == kpi._bucket_count(w["minutes"]) + 1
        # The last point lands EXACTLY on as_of — the chart's now-marker.
        assert points[-1]["at"] == w["end"] == tw["as_of"]
        # The elapsed coordinate is exact integer arithmetic from the
        # window's start, ending at the full window length.
        assert points[0]["minutes"] == 0
        assert points[-1]["minutes"] == w["minutes"]
        # Cumulative ramps: never decrease, never jump.
        for prev, point in zip(points, points[1:]):
            assert point["received"] >= prev["received"]
            assert point["shipped"] >= prev["shipped"]
        # Every stamp speaks the log's naive-ISO vocabulary at minute
        # resolution — an aware "+00:00" suffix would make boundary
        # string-comparisons a lie, and seconds would invent precision
        # the log never had.
        for point in points:
            assert "+" not in point["at"] and "Z" not in point["at"]
            assert point["at"].endswith(":00")

    by_minutes = {w["minutes"]: w for w in tw["windows"]}
    # The 6 h window (04:06 -> 10:06) sees ALL of the box traffic.
    last6 = by_minutes[360]["points"][-1]
    assert (last6["received"], last6["shipped"]) == (2, 4)
    # The last first-pass (BOXOUT-4) is 08:39 — inside the 1 h window
    # (09:06 -> 10:06)? No: the hour after 09:06 is flat. That flatness is
    # the honest "nothing happened in this window".
    last1 = by_minutes[60]["points"][-1]
    assert (last1["received"], last1["shipped"]) == (0, 0)


def test_throughput_window_includes_events_exactly_at_the_start_edge():
    # 07:12 is exactly 246 minutes before as_of 10:06... but rather than
    # lean on the real log's arithmetic, assert the boundary directly:
    # a synthetic window whose start lands ON a received event.
    records = [(1, {"at": "2026-12-25T10:00:00", "event_id": "EV-I1",
                    "type": "entity_created",
                    "payload": {"entity_id": "BOXIN-1", "kind": "box_in"}}),
               (2, {"at": "2026-12-25T10:29:00", "event_id": "EV-O1",
                    "type": "entity_created",
                    "payload": {"entity_id": "BOXOUT-1", "kind": "box_out"}}),
               (3, {"at": "2026-12-25T10:30:00", "event_id": "EV-G1",
                    "type": "inspection_recorded",
                    "payload": {"entity_id": "BOXOUT-1", "gate": "pass"}})]
    tw = kpi.throughput_windows(_one_order(records), windows=(30,))  # start 10:00
    w = tw["windows"][0]
    assert w["start"] == "2026-12-25T10:00:00"
    # The 10:00 received event sits ON the start edge — inclusive.
    assert w["points"][0]["received"] == 1
    assert w["points"][-1]["received"] == 1
    assert w["points"][-1]["shipped"] == 1


def test_fulfillment_and_throughput_speak_one_stamp_vocabulary_on_the_live_lane():
    # The live lane's stamps are aware with microseconds; the canonical
    # log's are naive at minute granularity (server._read_log merges the
    # lanes before any fold sees a record). Comparing the two as TEXT is
    # the lie _ts exists to prevent: an aware record sorts past its own
    # naive edge, and a microsecond tail sorts past the window's last
    # edge and drops out of it. The fold normalizes as it reads, and its
    # output — first_at, last_at, end, as_of, every point — speaks ONE
    # vocabulary: naive ISO, at the resolution the record arrived with.
    records = _one_order([
        (1, {"at": "2026-12-31T13:59:00", "event_id": "EV-I1",
             "type": "entity_created",
             "payload": {"entity_id": "BOXIN-1", "kind": "box_in"}}),
        (2, {"at": "2026-12-31T14:00:00.128451+00:00", "event_id": "EV-I2",
             "type": "entity_created",
             "payload": {"entity_id": "BOXIN-2", "kind": "box_in"}}),
        (3, {"at": "2026-12-31T14:00:30.500000+00:00", "event_id": "EV-O1",
             "type": "entity_created",
             "payload": {"entity_id": "BOXOUT-1", "kind": "box_out"}}),
        (4, {"at": "2026-12-31T14:01:00.750000+00:00", "event_id": "EV-G1",
             "type": "inspection_recorded",
             "payload": {"entity_id": "BOXOUT-1", "gate": "pass"}}),
    ])
    f = kpi.material_fulfillment(records)
    assert (f["received"], f["shipped"]) == (2, 1)
    assert f["first_at"] == "2026-12-31T13:59:00"
    # The suffix is stripped, the resolution kept — honest seconds, not
    # truncated minutes: two readings a minute apart are a fact an
    # operator can act on.
    assert f["last_at"] == "2026-12-31T14:01:00.750000"
    assert "+" not in f["first_at"] and "+" not in f["last_at"]
    assert "live lane" in f["basis"]   # the basis names the merged stream

    tw = kpi.throughput_windows(records, windows=(10,))
    w = tw["windows"][0]
    # The last point's stamp, the window's end and as_of are the SAME
    # string — the chart's now-marker sits exactly where the fold says
    # the window ends.
    assert w["end"] == tw["as_of"] == w["points"][-1]["at"]
    assert "+" not in w["end"]
    # The aware-stamped box_in at 14:00:00.128451+00:00 is counted —
    # text comparison would have dropped it past the naive edges.
    assert w["points"][-1]["received"] == 2
    assert w["points"][-1]["shipped"] == 1


def test_compute_payload_carries_the_new_folds_and_keeps_energy():
    # The tile is replaced, the fold stays: m4's sidecar + compute()
    # consumers still read "energy", so the payload keeps it.
    records = _real_records()
    full = kpi.compute(records, _tree())
    assert "fulfillment" in full
    assert "throughput" in full
    assert "energy" in full
    assert full["fulfillment"]["available"] is True
    assert len(full["throughput"]["windows"]) == 6


# ---------------------------------------------------------------------------
# the KPI sidecar — append-only, beside the log, log untouched
# ---------------------------------------------------------------------------
def test_kpi_sidecar_appends_with_collision_free_ids(tmp_path):
    sidecar = tmp_path / "kpi.jsonl"

    rec1 = kpi.write_sidecar(M1_LOG, sidecar)
    rec2 = kpi.write_sidecar(M1_LOG, sidecar)

    assert rec1["kpi_id"] == "KPI-001"
    assert rec2["kpi_id"] == "KPI-002"
    lines = sidecar.read_text().splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0])["values"]["oee"]["oee"] == 1.0

    # The canonical log is NEVER modified by a derived-state write.
    digest = hashlib.sha256(M1_LOG.read_bytes()).hexdigest()
    kpi.write_sidecar(M1_LOG, sidecar)
    assert hashlib.sha256(M1_LOG.read_bytes()).hexdigest() == digest


# ---------------------------------------------------------------------------
# alarms — clean on the real log; every check fires on synthetic records
# ---------------------------------------------------------------------------
def test_real_log_scans_clean():
    assert alarms.scan(_real_records(), _tree()) == []


def _synthetic_gate_failure():
    """The real log with ONE inspection flipped to fail (PIN-001)."""
    records = []
    for line, rec in _real_records():
        if rec["type"] == "inspection_recorded" \
                and rec["payload"].get("entity_id") == "PIN-001":
            rec = {**rec, "payload": {**rec["payload"], "gate": "fail"}}
        records.append((line, rec))
    return records


def test_gate_failure_cascades_loud_and_dedups_to_three_findings(tmp_path):
    violations = alarms.scan(_synthetic_gate_failure(), _tree())

    kinds = {v["kind"] for v in violations}
    assert "gate_failed" in kinds            # the floor's verdict
    assert "machine_down" in kinds           # WC-QUAL held in remedial
    assert "fold_rejection" in kinds         # the log keeps pushing material
    down = [v for v in violations if v["kind"] == "machine_down"]
    assert down[0]["severity"] == "high"

    sidecar = tmp_path / "findings.jsonl"
    created = alarms.report(violations, sidecar, stamp="2026-12-25T08:10:00")
    # 50 raw violations, 3 unique (kind, subject) findings — the cascade
    # is one story, told once.
    assert len(created) == 3
    assert {r["evidence"]["dedup_key"] for r in created} == {
        "gate_failed:PIN-001", "machine_down:WC-QUAL",
        "fold_rejection:WC-QUAL"}

    # A second pass over the same violations reports nothing new.
    assert alarms.report(violations, sidecar,
                         stamp="2026-12-25T08:11:00") == []

    record = json.loads(sidecar.read_text().splitlines()[0])
    assert record["status"] == "advisory"      # ADVISORY only — human approves
    assert record["source"] == "alarms"
    assert record["evidence"]["event_ids"]     # every finding carries refs
    assert record["evidence"]["first_action"]["tool"]
    sentence = record["sentence"]
    assert "[evidence:" in sentence            # refs embedded in the sentence


def test_count_mismatch_alarm_carries_the_delta(tmp_path):
    records = []
    for line, rec in _real_records():
        if rec["type"] == "count_checked" and rec["payload"].get("step") == "cut":
            rec = {**rec, "payload": {**rec["payload"], "counted": 23}}
        records.append((line, rec))

    violations = alarms.scan(records, _tree())
    mismatch = [v for v in violations if v["kind"] == "count_mismatch"]
    assert len(mismatch) == 1
    v = mismatch[0]
    assert v["fields"]["delta"] == -1
    assert v["severity"] == "high"
    sentence, (tool, action) = alarms.compose(v)
    assert "expected 24, counted 23 (delta -1)" in sentence
    assert "[evidence:" in sentence


def test_wip_age_alarm_fires_past_the_declared_limit():
    # GIVEN the real log truncated before the packing count (so cans never
    # complete), WHEN scanned at 12:00 (nearly 4h after canning started):
    records = [(line, rec) for line, rec in _real_records()
               if rec["at"] <= "2026-12-25T08:30:00"
               and not (rec["type"] == "count_checked"
                        and rec["payload"].get("step") == "packing")]
    violations = alarms.scan(records, _tree(), t="2026-12-25T12:00:00")

    wip = [v for v in violations if v["kind"] == "wip_age_exceeded"]
    assert len(wip) == 1
    # CAN-001 was created 08:21 — 219 min at 12:00, past the 120-min limit.
    assert wip[0]["subject"] == "CAN-001"
    assert wip[0]["fields"]["age_minutes"] == 219.0
    assert wip[0]["fields"]["limit"] == alarms.WIP_AGE_LIMIT_MIN == 120


def test_alarm_sentences_are_deterministic():
    violations = alarms.scan(_synthetic_gate_failure(), _tree())
    first = [alarms.compose(v) for v in violations]
    second = [alarms.compose(v) for v in violations]
    assert first == second


# ---------------------------------------------------------------------------
# CLI discipline — kpi: 0 clean / 1 refused; alarms: 0 clean / 1 findings /
# 2 refused. Exit codes are the operator's only signal in a pipeline.
# ---------------------------------------------------------------------------
def test_kpi_cli(tmp_path, capsys):
    out = tmp_path / "kpi.jsonl"
    assert kpi.main(["compute", "--events", str(M1_LOG), "--out", str(out)]) == 0
    capsys.readouterr()
    assert out.exists()
    assert json.loads(out.read_text().splitlines()[0])["kpi_id"] == "KPI-001"

    # A missing/empty log carries no order — the KPI contract refuses loudly.
    assert kpi.main(["compute", "--events", str(tmp_path / "missing.jsonl")]) \
        == 1
    assert "refused" in capsys.readouterr().err


def test_alarms_cli_exits(tmp_path, capsys):
    clean = tmp_path / "clean.jsonl"
    clean.write_text(M1_LOG.read_text())
    assert alarms.main(["scan", "--events", str(clean)]) == 0
    capsys.readouterr()

    # One flipped gate -> findings reported -> exit 1 (advisory, loud).
    dirty = tmp_path / "dirty.jsonl"
    records = _synthetic_gate_failure()
    dirty.write_text("".join(json.dumps(r) + "\n" for _, r in records))
    findings = tmp_path / "findings.jsonl"
    assert alarms.main(["scan", "--events", str(dirty),
                        "--findings-out", str(findings)]) == 1
    assert len(findings.read_text().splitlines()) == 3

    # A broken chain -> refused -> exit 2.
    broken = tmp_path / "broken.jsonl"
    broken.write_text(json.dumps(
        {"at": "t", "event_id": "EV-1", "type": "entity_step_passed",
         "payload": {"entity_id": "PIN-404", "step": "cut"}}) + "\n")
    assert alarms.main(["scan", "--events", str(broken)]) == 2
    assert "refused" in capsys.readouterr().err