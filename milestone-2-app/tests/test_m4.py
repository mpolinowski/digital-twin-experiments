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

# --------------------------------------------------------------------------
# N2 — floor plan contract (layout_json geometry must be self-consistent;
# the TS wall builder consumes exactly this shape)
# --------------------------------------------------------------------------


def _floor() -> dict:
    from milestone_2_app.viewer import layout_json

    return layout_json()["floor"]


def test_floor_rooms_cover_every_motion_zone():
    # GIVEN the floor plan:
    floor = _floor()
    room_ids = {r["id"] for r in floor["rooms"]}

    # THEN every motion zone in ZONES has a room to live in:
    from milestone_2_app.zones import ZONES

    assert set(ZONES) <= room_ids
    # AND every room is a valid rect:
    for r in floor["rooms"]:
        assert r["x0"] < r["x1"] and r["y0"] < r["y1"]


def test_floor_doors_lie_on_the_shared_edge_of_their_rooms():
    # GIVEN the floor plan:
    floor = _floor()
    rooms = {r["id"]: r for r in floor["rooms"]}

    # THEN each door's point lies on an edge shared by both of its rooms
    # (within a hair — the geometry is hand-placed, not solved):
    for door in floor["doors"]:
        a, b = rooms[door["a"]], rooms[door["b"]]
        shared_h = a["y0"] == b["y1"] or a["y1"] == b["y0"]  # north/south edges
        shared_v = a["x0"] == b["x1"] or a["x1"] == b["x0"]  # east/west edges
        assert shared_h or shared_v, f"{door['a']}|{door['b']} share no edge"
        if shared_h:
            y = a["y0"] if a["y0"] == b["y1"] else a["y1"]
            assert abs(door["y"] - y) < 1e-9
            lo = max(a["x0"], b["x0"])
            hi = min(a["x1"], b["x1"])
        else:
            x = a["x0"] if a["x0"] == b["x1"] else a["x1"]
            assert abs(door["x"] - x) < 1e-9
            lo = max(a["y0"], b["y0"])
            hi = min(a["y1"], b["y1"])
        assert lo - 1e-9 <= door["x"] <= hi + 1e-9 or \
               lo - 1e-9 <= door["y"] <= hi + 1e-9


def test_conveyor_passes_through_every_strip_door():
    # GIVEN the floor plan:
    floor = _floor()
    conv = [(p["x"], p["y"]) for p in floor["conveyor"]]

    # THEN every conveyor point is on y=0 (the seams are the anchor line):
    assert all(abs(y) < 1e-9 for _, y in conv)
    # AND x is strictly increasing (west -> east flow, no backtracking):
    assert all(x0 < x1 for (x0, _), (x1, _) in zip(conv, conv[1:]))
    # AND every strip-partition door (vertical edge, y=0) sits between two
    # consecutive conveyor points — the seam physically passes each doorway:
    doors_on_line = [d for d in floor["doors"] if abs(d["y"]) < 1e-9]
    assert len(doors_on_line) == 5  # dock|cut, cut|canning, canning|pack, pack|load, load|ship
    for d in doors_on_line:
        xs = [x for x, _ in conv]
        assert any(x0 < d["x"] < x1 for x0, x1 in zip(xs, xs[1:]))


def test_conveyor_endpoints_are_motion_anchors():
    # GIVEN the floor plan + the motion zones:
    floor = _floor()
    zones = {z["id"]: (z["x"], z["y"]) for z in layout_zones()}

    # THEN each conveyor endpoint equals its zone's dwell anchor — seams
    # and motion can never drift apart:
    expected = {"dock": 0, "cut": 1, "canning": 2, "pack": 3, "load": 4, "ship": 5}
    for i, zone_id in enumerate(["dock", "cut", "canning", "pack", "load", "ship"]):
        p = floor["conveyor"][i]
        zx, zy = zones[zone_id]
        assert (p["x"], p["y"]) == (zx, zy), zone_id


def layout_zones() -> list[dict]:
    from milestone_2_app.viewer import layout_json

    return layout_json()["zones"]


# --------------------------------------------------------------------------
# N3 — WIP counters + read-only replay over the COMMITTED canonical log.
# These replace milestone-1's Rerun-bound gates:
#   test_wip_bars_end_state_matches_event_trail -> the WIP vector below
#   test_replay_never_writes_to_the_run_dir     -> the replay gate
# --------------------------------------------------------------------------

_COMMITTED_RUN = Path(__file__).resolve().parents[1] / "run"


def test_wip_bars_end_state_matches_event_trail():
    # GIVEN the committed canonical log (the evidence, not a fresh cycle):
    events = read_events(_COMMITTED_RUN)
    paths = motion.build_paths(events)
    t_end = max(motion.parse_ts(e["at"]) for e in events)

    # THEN the end-state WIP vector is exactly milestone-1 M4's:
    # [dock, cut, canning, pack, load, ship] = [2, 24, 0, 24, 0, 4] —
    # 2 boxes-in parked at the dock, 24 pineapples parked at cut (the
    # fruit is consumed at canning), 0 in flight, 24 cans parked at pack
    # (boxes-out shipped off), 4 boxes-out shipped.
    wip = motion.wip_at(paths, t_end)
    assert wip == {"dock": 2, "cut": 24, "pack": 24, "ship": 4}
    assert sum(wip.values()) == len(paths) == 54

    # AND at the first logged fact nothing is on the floor yet (the
    # paperwork steps 1-4 create no entities):
    t_start = motion.parse_ts(events[0]["at"])
    assert motion.wip_at(paths, t_start) == {}


def test_replay_never_writes_to_the_run_dir():
    import hashlib

    # GIVEN the committed run dir, snapshotted byte-for-byte:
    def hash_bytes(b: bytes) -> int:
        return int.from_bytes(hashlib.sha256(b).digest()[:8], "big")

    def snapshot() -> dict[str, tuple[int, int, float]]:
        return {
            p.name: (p.stat().st_size, hash_bytes(p.read_bytes()), p.stat().st_mtime_ns)
            for p in sorted(_COMMITTED_RUN.iterdir())
            if p.is_file()
        }

    before = snapshot()

    # WHEN a full replay derivation runs over it — paths, positions,
    # zone counts, WIP, the layout contract:
    events = read_events(_COMMITTED_RUN)
    paths = motion.build_paths(events)
    t0 = motion.parse_ts(events[0]["at"])
    t1 = motion.parse_ts(events[-1]["at"])
    t = t0
    while t <= t1:
        for path in paths.values():
            motion.position_at(path, t)
            motion.zone_at(path, t)
        motion.wip_at(paths, t)
        t += timedelta(minutes=5)
    from milestone_2_app.viewer import layout_json

    layout_json()

    # THEN not one byte (or mtime) of the run dir changed — replay is
    # read-only, same invariant the Rerun viewer held.
    assert snapshot() == before


def test_layout_contract_carries_the_jitter_extent():
    # GIVEN the layout contract the web client consumes:
    from milestone_2_app import zones
    from milestone_2_app.viewer import layout_json

    layout = layout_json()

    # THEN the parking-jitter extent is served, not duplicated in the
    # client — and the anchors it produces are deterministic and bounded:
    assert layout["jitterExtent"] == zones.JITTER_EXTENT
    a1 = zones.unit_anchor("cut", "PIN-001")
    a2 = zones.unit_anchor("cut", "PIN-001")
    assert a1 == a2  # same id -> same spot, every run (replay determinism)
    zx, zy, _ = zones.ZONES["cut"]
    assert abs(a1[0] - zx) <= zones.JITTER_EXTENT + 1e-12
    assert abs(a1[1] - zy) <= zones.JITTER_EXTENT + 1e-12
