"""M4 gates — ported subset: motion semantics over real events (N1).

milestone-1-app's test_m4 had 12 tests. Eight of them exercise the Rerun
viewer directly (replay capture, blueprint, rrd recording, panel docs,
findings markdown, the run-m3 replay gate) — that stack does not exist
here, and the Babylon replacements land in N2/N3/N4. The four portable
tests below are the motion-semantics core: trails derived from real
events, position_at boundaries, travel between anchors, dwell-then-move
on long gaps. Real sqlite, real event logs, no mocks (MISSION
non-negotiable).

Deferred (logged in MISSION.md, replaced as the web viewer lands):
  test_wip_bars_end_state_matches_event_trail   -> N3 (TS WIP counters)
  test_throughput_is_cumulative_per_step        -> N4 (throughput panel)
  test_orders_panel_tracks_the_lifecycle        -> N4 (orders panel)
  test_findings_panel_log_outranks_sidecar_status -> N4 (findings panel;
      also needs its own committed evidence dir, not milestone-1's run-m3)
  test_clean_run_findings_panel_is_empty        -> N4 (findings panel)
  test_replay_never_writes_to_the_run_dir       -> N3 (read-only replay gate)
  test_blueprint_builds                         -> N2 (NullEngine scene smoke)
  test_recording_saves_and_verifies_clean       -> N4 (recording = the
      committed canonical log; the rrd verify gate has no Babylon analogue)
"""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from milestone_2_app import motion
from milestone_2_app.process import run_cycle
from milestone_2_app.store import Store, read_events
from milestone_2_app.zones import unit_anchor


def _fresh_cycle(tmp_path: Path, scenario: str = "clean") -> Path:
    """A real run_cycle into a tmp run dir — real events, real store."""
    store = Store(tmp_path / "plant.db", tmp_path / "events.jsonl")
    run_cycle(store, scenario=scenario, seed=42)
    store.close()
    return tmp_path


def _paths_for(run_dir: Path) -> dict[str, motion.EntityPath]:
    return motion.build_paths(read_events(run_dir))


# --------------------------------------------------------------------------
# Motion — trails derived from real events
# --------------------------------------------------------------------------


def test_build_paths_derives_trails_from_real_events(tmp_path):
    # GIVEN a real clean cycle:
    run_dir = _fresh_cycle(tmp_path)
    paths = _paths_for(run_dir)

    # THEN the fruit trail reads dock -> cut (created at quality/dock,
    # passed quality, passed cut — nothing else):
    pin = next(p for p in paths.values() if p.kind == "pineapple")
    zones = [z for _, z in pin.stops]
    assert zones[0] == "dock" and zones[-1] == "cut"
    assert all(z in ("dock", "cut") for z in zones)

    # CANs: created at canning, passed, packed -> canning -> pack:
    can = next(p for p in paths.values() if p.kind == "can")
    zones = [z for _, z in can.stops]
    assert zones[0] == "canning" and zones[-1] == "pack"

    # BOXOUTs: created at packing, passed packing + loading, shipped:
    box = next(p for p in paths.values() if p.kind == "box_out")
    assert [z for _, z in box.stops] == ["pack", "pack", "load", "ship"]

    # Incoming boxes park at the dock:
    incoming = next(p for p in paths.values() if p.kind == "box_in")
    assert [z for _, z in incoming.stops] == ["dock"]


def test_position_at_is_none_before_creation_and_after_disposal(tmp_path):
    # GIVEN the discolouration scenario (a rejected + disposed pin):
    run_dir = _fresh_cycle(tmp_path, scenario="discolouration_lot")
    paths = _paths_for(run_dir)
    disposed = [p for p in paths.values() if p.floor_exit is not None]
    assert disposed, "discolouration_lot must reject + dispose an entity"

    path = disposed[0]
    # WHEN querying before its first stop:
    before = path.stops[0][0] - timedelta(minutes=5)
    # THEN it is not on the floor:
    assert motion.position_at(path, before) is None

    # AND after its floor exit it is gone again:
    assert motion.position_at(path, path.floor_exit + timedelta(minutes=1)) is None
    # AND while still on the floor it has a position:
    assert motion.position_at(path, path.floor_exit - timedelta(minutes=1)) is not None


def test_position_at_travels_between_anchors(tmp_path):
    # GIVEN a real clean cycle:
    run_dir = _fresh_cycle(tmp_path)
    paths = _paths_for(run_dir)
    pin = next(p for p in paths.values() if p.kind == "pineapple")
    dock_stop, cut_stop = pin.stops[-2], pin.stops[-1]
    assert dock_stop[1] == "dock" and cut_stop[1] == "cut"

    dock_anchor = unit_anchor("dock", pin.entity_id)
    cut_anchor = unit_anchor("cut", pin.entity_id)

    # WHEN at the dock stop itself:
    # THEN it is at the dock anchor — the clean cycle's step gap is
    # 5 min = TRAVEL_MIN, so transit starts immediately:
    assert motion.position_at(pin, dock_stop[0]) == dock_anchor

    # WHEN just before the cut arrival (inside the transit window):
    mid = motion.position_at(pin, cut_stop[0] - timedelta(minutes=2))
    # THEN it is strictly between the two anchors (in motion):
    assert mid is not None
    assert dock_anchor[0] < mid[0] < cut_anchor[0]

    # WHEN at the cut arrival:
    # THEN it is exactly at the cut anchor (arrival events are truth):
    assert motion.position_at(pin, cut_stop[0]) == cut_anchor


def test_position_at_waits_then_moves_on_long_gaps():
    # GIVEN a synthetic path with a 20-minute gap (the dwell branch —
    # real clean-cycle gaps are 5 min, so this exercises the other leg):
    t0 = datetime(2026, 12, 25, 8, 0)
    t1 = datetime(2026, 12, 25, 8, 20)
    path = motion.EntityPath(
        entity_id="TEST-001",
        kind="pineapple",
        stops=((t0, "dock"), (t1, "cut")),
        floor_exit=None,
    )
    dock_anchor = unit_anchor("dock", "TEST-001")
    cut_anchor = unit_anchor("cut", "TEST-001")

    # WHEN 15 minutes into the gap (before the transit window):
    # THEN it is still parked at the origin anchor:
    assert motion.position_at(path, t0 + timedelta(minutes=15)) == dock_anchor

    # WHEN inside the transit window (2 min before arrival):
    mid = motion.position_at(path, t1 - timedelta(minutes=2))
    # THEN it is strictly between the anchors:
    assert dock_anchor[0] < mid[0] < cut_anchor[0]

    # AND at the arrival it is exactly at the destination:
    assert motion.position_at(path, t1) == cut_anchor