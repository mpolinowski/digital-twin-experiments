"""M4 gates — Rerun viewer: replay, motion, panels, recordings.

Real sqlite files, real event logs, no mocks (MISSION non-negotiable).
The capture pattern (monkeypatched rr.log) records what the REAL viewer
logs against REAL events — the same technique as the erp leg's tests.
The recording gate runs end-to-end in a subprocess and is verified with
`rrd verify`. Layout itself (tabs, panels, floor) is Mike's screenshot
gate — these tests cover what code can prove.
"""
from __future__ import annotations

import hashlib
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import rerun as rr
import rerun.blueprint as rrb

from milestone_1_app import motion, viewer
from milestone_1_app.process import run_cycle
from milestone_1_app.store import Store
from milestone_1_app.zones import unit_anchor

REPO_ROOT = Path(__file__).resolve().parents[1]


# --------------------------------------------------------------------------
# Helpers — decode + capture patterns proven on the erp leg (rerun 0.47)
# --------------------------------------------------------------------------


def _component_batches(obj) -> dict:
    """Decode a logged archetype into {component_name: plain values}."""
    out = {}
    for dcb in obj.as_component_batches():
        descriptor = dcb.component_descriptor
        name = descriptor() if callable(descriptor) else descriptor
        name = getattr(name, "component_name", name)
        array = dcb.as_arrow_array
        array = array() if callable(array) else array
        out[str(name)] = array.to_pylist()
    return out


def _flat(batch) -> list:
    """Normalize a component batch ([{"buffer": [...]}, ...] or plain)."""
    out = []
    for item in batch:
        if isinstance(item, dict) and "buffer" in item:
            out.extend(item["buffer"])
        elif isinstance(item, list):
            out.extend(item)
        else:
            out.append(item)
    return out


def _bar_values(chart) -> list:
    return _component_batches(chart)["BarChart:values"][0]["buffer"]


def _scalar(comp) -> float:
    return _flat(_component_batches(comp)["Scalars:scalars"])[0]


def _doc_text(doc) -> str:
    return "\n".join(
        str(v) for v in _flat(_component_batches(doc)["TextDocument:text"])
    )


def _replay_with_capture(monkeypatch, run_dir: Path):
    """Replay with rr.log captured (no recording stream, no viewer).

    Returns (calls, summary): the (entity_path, args) pairs replay()
    logged, plus the summary dict.
    """
    calls: list[tuple[str, tuple]] = []
    monkeypatch.setattr(rr, "set_time", lambda *a, **k: None)
    monkeypatch.setattr(
        rr, "log", lambda path, *a, **k: calls.append((path, a))
    )
    summary = viewer.replay(run_dir)
    return calls, summary


def _fresh_cycle(tmp_path: Path, scenario: str = "clean") -> Path:
    """A real run_cycle into a tmp run dir — real events, real store."""
    store = Store(tmp_path / "plant.db", tmp_path / "events.jsonl")
    run_cycle(store, scenario=scenario, seed=42)
    store.close()
    return tmp_path


def _paths_for(run_dir: Path) -> dict[str, motion.EntityPath]:
    return motion.build_paths(viewer.read_events(run_dir))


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
# Panels — orders, WIP bars, throughput, findings
# --------------------------------------------------------------------------


def test_wip_bars_end_state_matches_event_trail(tmp_path, monkeypatch):
    # GIVEN a real clean cycle replayed with rr.log captured:
    run_dir = _fresh_cycle(tmp_path)
    calls, summary = _replay_with_capture(monkeypatch, run_dir)

    bars = [c[0] for p, c in calls if p == "erp/wip_bars"]
    assert bars, "wip bars must be logged"

    # THEN the end-of-shift WIP matches the trails: 2 boxes at the dock,
    # 24 pineapples at cut, 24 cans at pack, 4 boxes shipped:
    assert _bar_values(bars[-1]) == [2, 24, 0, 24, 0, 4]

    # AND at every logged moment the bars never exceed the entity total:
    for bar in bars:
        assert sum(_bar_values(bar)) <= summary["entities"]


def test_throughput_is_cumulative_per_step(tmp_path, monkeypatch):
    # GIVEN a real clean cycle:
    run_dir = _fresh_cycle(tmp_path)
    calls, summary = _replay_with_capture(monkeypatch, run_dir)

    cut_values = [
        _scalar(c[0]) for p, c in calls if p == "erp/throughput/cut"
    ]
    # THEN cut throughput climbs 1..24, never resetting:
    assert cut_values == list(range(1, 25))
    assert summary["throughput"]["cut"] == 24


def test_orders_panel_tracks_the_lifecycle(tmp_path, monkeypatch):
    # GIVEN a real clean cycle:
    run_dir = _fresh_cycle(tmp_path)
    calls, _ = _replay_with_capture(monkeypatch, run_dir)

    docs = [c[0] for p, c in calls if p == "erp/orders"]
    final = _doc_text(docs[-1])
    # THEN the order shows its full lifecycle:
    assert "ORD-2026-0001" in final
    assert "closed" in final


def test_findings_panel_log_outranks_sidecar_status():
    # GIVEN the committed M3 run: the watchdog sidecar still says
    # FND-W-001 is open, while the log carries finding_resolved —
    # the log outranks the sidecar (it records resolutions).
    run_dir = REPO_ROOT / "run-m3"
    events = viewer.read_events(run_dir)
    sidecar = viewer.read_sidecar(run_dir)
    assert sidecar, "run-m3 must carry the watchdog sidecar"

    resolutions = {
        ev["payload"]["finding_id"]: ev["payload"]
        for ev in events
        if ev["type"] == "finding_resolved"
    }
    text = viewer.findings_markdown([], sidecar, resolutions)

    # THEN the watchdog finding shows RESOLVED with the log's resolution:
    assert "FND-W-001" in text
    assert "**RESOLVED**" in text
    assert "Resolved by" in text


def test_clean_run_findings_panel_is_empty(tmp_path, monkeypatch):
    # GIVEN a real clean cycle (no findings anywhere):
    run_dir = _fresh_cycle(tmp_path)
    calls, summary = _replay_with_capture(monkeypatch, run_dir)

    # THEN the static findings panel says so:
    static_docs = [c[0] for p, c in calls if p == "erp/findings"]
    assert static_docs, "findings panel must be logged (static)"
    assert "No findings" in _doc_text(static_docs[-1])
    assert summary["findings"] == 0


# --------------------------------------------------------------------------
# Read-only invariant + recording gate
# --------------------------------------------------------------------------


def test_replay_never_writes_to_the_run_dir(monkeypatch):
    # GIVEN the committed M3 evidence dir:
    run_dir = REPO_ROOT / "run-m3"

    def _snapshot() -> dict[str, str]:
        return {
            f.name: hashlib.sha256(f.read_bytes()).hexdigest()
            for f in sorted(run_dir.iterdir())
            if f.is_file()
        }

    before = _snapshot()
    # WHEN replaying it:
    _replay_with_capture(monkeypatch, run_dir)
    # THEN nothing in the dir changed and nothing appeared:
    assert _snapshot() == before


def test_blueprint_builds():
    # GIVEN rerun 0.47:
    bp = viewer.blueprint()
    # THEN a Blueprint is produced (layout itself is the screenshot gate):
    assert isinstance(bp, rrb.Blueprint)


def test_recording_saves_and_verifies_clean(tmp_path):
    # GIVEN a real clean cycle:
    run_dir = _fresh_cycle(tmp_path)

    # WHEN recording it headless through the real CLI:
    rrd = tmp_path / "view.rrd"
    result = subprocess.run(
        [
            sys.executable, "-m", "milestone_1_app.viewer",
            "--run-dir", str(run_dir),
            "--save", str(rrd),
            "--headless",
        ],
        capture_output=True, text=True, timeout=180,
    )
    assert result.returncode == 0, result.stderr
    assert rrd.exists() and rrd.stat().st_size > 0

    # THEN the recording verifies clean (the erp leg's gate command:
    # `rerun rrd verify` — the rrd CLI is a subcommand of `rerun`):
    rerun_bin = Path(sys.executable).parent / "rerun"
    if not rerun_bin.exists():
        pytest.skip("rerun CLI not installed next to the test interpreter")
    verify = subprocess.run(
        [str(rerun_bin), "rrd", "verify", str(rrd)],
        capture_output=True, text=True, timeout=120,
    )
    assert verify.returncode == 0, verify.stdout + verify.stderr
    # The "1 file verified without error." line lands on stderr.
    assert "verified" in (verify.stdout + verify.stderr).lower()