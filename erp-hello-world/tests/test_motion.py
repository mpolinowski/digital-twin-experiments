"""Motion math: dwell, interpolation, parking, shipping — events only.

Every position asserted here must be derivable from the canonical ERP
events alone: exact anchors at event times, straight-line interpolation
in between, monotonic progress, and a clean floor exit at ship time.
"""

from datetime import datetime, timedelta, timezone

import pytest

from erp_hello_world import motion
from erp_hello_world.zones import unit_anchor

T0 = datetime(2026, 12, 24, 9, 0, tzinfo=timezone.utc)
UNIT = "TOTE-TEST"
ORDER = "SO-TEST"


def _t(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


def _ev(minutes: float, event: str, **fields) -> dict:
    return {"ts": _t(minutes).isoformat(), "event": event, "meta": {},
            **fields}


def _intake() -> dict:
    return _ev(0, "material.intake", unit_id=UNIT, order_id=ORDER,
               zone="receiving")


def _enter(zone: str, minutes: float) -> dict:
    return _ev(minutes, "unit.stage.enter", unit_id=UNIT, order_id=ORDER,
               zone=zone)


def _exit(zone: str, minutes: float) -> dict:
    return _ev(minutes, "unit.stage.exit", unit_id=UNIT, order_id=ORDER,
               zone=zone)


def _packed(minutes: float) -> dict:
    return _ev(minutes, "order.packed", unit_id=UNIT, order_id=ORDER)


def _shipped(minutes: float) -> dict:
    return _ev(minutes, "order.shipped", order_id=ORDER)


def _midpoint(zone_a: str, zone_b: str) -> tuple:
    """Halfway between the two zone anchors — the transit midpoint."""
    a = unit_anchor(zone_a, UNIT)
    b = unit_anchor(zone_b, UNIT)
    return tuple((x + y) / 2 for x, y in zip(a, b))


def test_position_before_intake_is_none():
    # GIVEN a unit whose first event is at minute 0:
    paths = motion.build_paths([_intake(), _enter("cold_store", 10)])

    # THEN a time before the intake is not on the floor:
    assert motion.position_at(paths[UNIT], _t(-5)) is None


def test_transit_interpolates_between_anchors():
    # GIVEN a tote received at minute 0 entering cold_store at minute 10:
    paths = motion.build_paths([_intake(), _enter("cold_store", 10)])
    path = paths[UNIT]

    # THEN the endpoints are the exact zone anchors:
    assert motion.position_at(path, _t(0)) == pytest.approx(
        unit_anchor("receiving", UNIT))
    assert motion.position_at(path, _t(10)) == pytest.approx(
        unit_anchor("cold_store", UNIT))

    # AND the midpoint sits halfway between the two anchors:
    assert motion.position_at(path, _t(5)) == pytest.approx(
        _midpoint("receiving", "cold_store"))


def test_dwell_holds_anchor_between_enter_and_exit():
    # GIVEN a tote that enters cold_store at 10 and exits at 15:
    paths = motion.build_paths([_intake(), _enter("cold_store", 10),
                                _exit("cold_store", 15)])
    path = paths[UNIT]

    # THEN it holds the cold_store anchor for the whole dwell:
    for minute in (10, 12, 15):
        assert motion.position_at(path, _t(minute)) == pytest.approx(
            unit_anchor("cold_store", UNIT))


def test_exit_to_enter_transits_along_next_seam():
    # GIVEN a cold_store exit at 15 and a process entry at 25:
    paths = motion.build_paths([_intake(), _enter("cold_store", 10),
                                _exit("cold_store", 15),
                                _enter("process", 25)])
    path = paths[UNIT]

    # THEN the midpoint of the transit sits between the two anchors:
    assert motion.position_at(path, _t(20)) == pytest.approx(
        _midpoint("cold_store", "process"))
    # AND the arrival lands on the process anchor:
    assert motion.position_at(path, _t(25)) == pytest.approx(
        unit_anchor("process", UNIT))


def test_order_packed_moves_unit_to_pack_zone():
    # GIVEN a process exit at 20 and an order.packed at 30:
    paths = motion.build_paths([_intake(), _enter("process", 10),
                                _exit("process", 20), _packed(30)])
    path = paths[UNIT]

    # THEN it transited process -> pack and arrived on the pack anchor:
    assert motion.position_at(path, _t(25)) == pytest.approx(
        _midpoint("process", "pack"))
    assert motion.position_at(path, _t(30)) == pytest.approx(
        unit_anchor("pack", UNIT))


def test_unit_parks_at_last_anchor_after_final_exit():
    # GIVEN a tote with no ship event (still in production):
    paths = motion.build_paths([_intake(), _enter("cold_store", 10),
                                _exit("cold_store", 15)])
    path = paths[UNIT]

    # THEN it stays parked at its last anchor (exit does not move it):
    assert motion.position_at(path, _t(120)) == pytest.approx(
        unit_anchor("cold_store", UNIT))


def test_shipped_unit_leaves_floor_at_ship_time():
    # GIVEN an order shipped at minute 40:
    paths = motion.build_paths([_intake(), _enter("cold_store", 10),
                                _exit("cold_store", 15), _shipped(40)])
    path = paths[UNIT]

    # THEN it is still on the floor before the ship time...
    assert motion.position_at(path, _t(20)) == pytest.approx(
        unit_anchor("cold_store", UNIT))
    # ...and gone from the ship time onward:
    assert motion.position_at(path, _t(40)) is None
    assert motion.position_at(path, _t(41)) is None


def test_transit_progress_is_monotonic():
    # GIVEN the receiving -> cold_store transit over minutes 0-10:
    paths = motion.build_paths([_intake(), _enter("cold_store", 10)])
    path = paths[UNIT]

    # WHEN sampled every minute:
    samples = [motion.position_at(path, _t(m)) for m in range(11)]

    # THEN both axes move monotonically toward the target zone:
    xs = [p[0] for p in samples]
    ys = [p[1] for p in samples]
    assert all(b >= a for a, b in zip(xs, xs[1:]))
    assert all(b >= a for a, b in zip(ys, ys[1:]))


def test_non_unit_events_create_no_paths():
    # GIVEN only order-level and alert events:
    events = [
        _ev(0, "order.received", order_id=ORDER),
        _ev(1, "alert.raised"),
        _shipped(2),
    ]

    # THEN no unit paths exist:
    assert motion.build_paths(events) == {}


def test_sample_times_fill_gap_excluding_endpoints():
    # GIVEN two consecutive event times 4 minutes apart:
    samples = list(motion.sample_times(_t(0), _t(4), 60))

    # THEN samples are strictly inside the gap, one per minute:
    assert samples == [_t(1), _t(2), _t(3)]