"""P3 visualization tests: flow topology + WIP bar charts.

GIVEN/WHEN/THEN throughout. Topology is asserted through the extracted
flow_components() helper (no mocks); the replay-level bar test uses the
same rr.log capture pattern as test_pipeline.py.
"""

from __future__ import annotations

import json

import rerun as rr

from erp_hello_world import motion, viewer
from erp_hello_world.adapter import LineError, alert_event, normalize_line
from erp_hello_world.fake_erp import SCENARIO
from erp_hello_world.viewer import State
from erp_hello_world.zones import ZONES, zone_rgb


# --- helpers ----------------------------------------------------------------


def _canonical_events() -> list[dict]:
    """The simulated shift as canonical events (bad lines -> alerts)."""
    events = []
    for line in SCENARIO:
        try:
            events.append(normalize_line(line))
        except LineError as err:
            events.append(alert_event(err.reason, line, ts=err.ts))
    return events


def _component_batches(obj) -> dict:
    """Decode a logged archetype into {component_name: plain values}.

    The only mock-free way to inspect what an archetype would carry:
    as_component_batches() + callable-safe descriptor/array accessors
    (verified against the installed rerun 0.47).
    """
    out = {}
    for dcb in obj.as_component_batches():
        descriptor = dcb.component_descriptor
        name = descriptor() if callable(descriptor) else descriptor
        name = getattr(name, "component_name", name)
        array = dcb.as_arrow_array
        array = array() if callable(array) else array
        out[str(name)] = array.to_pylist()
    return out


def _bar_values(chart) -> list:
    """The numeric bar values of a captured rr.BarChart, in order."""
    values = _component_batches(chart)["BarChart:values"]
    return values[0]["buffer"]


# --- flow topology ----------------------------------------------------------


def test_flow_components_are_five_zone_nodes_in_zones_order():
    # GIVEN the zone layout:
    # WHEN the flow components are extracted:
    node_ids, positions, colors, edges = viewer.flow_components()

    # THEN there is one node per zone, in ZONES (flow) order, at the
    # floor-plan (x, depth) positions, zone-colored:
    assert node_ids == list(ZONES)
    assert positions == [ZONES[zone_id][:2] for zone_id in ZONES]
    assert colors == [zone_rgb(zone_id) for zone_id in ZONES]


def test_flow_components_edges_are_exactly_the_four_seams():
    # GIVEN the motion seam table:
    # WHEN the flow components are extracted:
    _, _, _, edges = viewer.flow_components()

    # THEN the edges are exactly motion.SEAMS — four directed hops:
    assert edges == list(motion.SEAMS)
    assert len(edges) == 4


def test_log_flow_graph_logs_nodes_and_edges_in_one_static_call(monkeypatch):
    calls = []
    monkeypatch.setattr(
        rr, "log", lambda path, *a, **k: calls.append((path, a, k)))

    # WHEN the flow graph is logged:
    viewer.log_flow_graph()

    # THEN it is ONE rr.log call at erp/flow, static (the topology is
    # structure, not data — it must not scrub), carrying both graphs:
    assert len(calls) == 1
    path, args, kwargs = calls[0]
    assert path == "erp/flow"
    assert kwargs.get("static") is True

    nodes = _component_batches(args[0])
    edges = _component_batches(args[1])
    assert nodes["GraphNodes:node_ids"] == list(ZONES)
    assert nodes["GraphNodes:show_labels"] == [True]
    pairs = [(e["first"], e["second"]) for e in edges["GraphEdges:edges"]]
    assert pairs == [tuple(seam) for seam in motion.SEAMS]
    assert edges["GraphEdges:graph_type"] == [rr.GraphType.Directed.value]


# --- WIP bars ---------------------------------------------------------------


def test_wip_bar_values_equal_state_wip_in_zones_order():
    # GIVEN the full simulated shift applied event by event:
    state = State()

    # WHEN each event is applied:
    for event in _canonical_events():
        state.apply(event)

        # THEN the bar values are exactly state.wip() in ZONES order —
        # bar ORDER is the chart's identity, values are never fabricated:
        values = viewer.wip_bar_values(state)
        wip = state.wip()
        assert values == [wip.get(zone_id, 0) for zone_id in ZONES]


def test_replay_logs_wip_bars_at_every_event_with_current_counts(
        monkeypatch, tmp_path):
    events = _canonical_events()
    events_path = tmp_path / "events.jsonl"
    events_path.write_text("\n".join(json.dumps(e) for e in events) + "\n")

    calls = []
    monkeypatch.setattr(rr, "set_time", lambda *a, **k: None)
    monkeypatch.setattr(
        rr, "log", lambda path, *a, **k: calls.append((path, a)))
    viewer.replay(events_path)

    # WHEN the shift is replayed:
    bar_calls = [args[0] for path, args in calls if path == "erp/wip_bars"]

    # THEN there is one BarChart per event — the always-log-all-zones
    # discipline, in bar form:
    assert len(bar_calls) == len(events)

    # AND each chart carries the WIP counts current at that event:
    state = State()
    for event, chart in zip(events, bar_calls):
        state.apply(event)
        assert _bar_values(chart) == viewer.wip_bar_values(state)


def test_restored_state_logs_wip_bars_at_the_snapshot_ts(monkeypatch):
    # GIVEN the projected end-of-shift state:
    state = State()
    for event in _canonical_events():
        state.apply(event)

    set_times, logs = [], []
    monkeypatch.setattr(
        rr, "set_time", lambda *a, **k: set_times.append((a, k)))
    monkeypatch.setattr(
        rr, "log", lambda path, *a, **k: logs.append((path, a)))

    # WHEN the restored state is logged at the snapshot ts:
    viewer._log_restored_state(
        state, {}, "2026-12-24T11:20:00+00:00")

    # THEN the fast-start picture includes the bar chart at the
    # snapshot ts, with the restored counts — at 11:20 only process
    # holds a tote (TOTE-00419), every other zone is 0:
    assert set_times[0][1]["timestamp"].isoformat() \
        == "2026-12-24T11:20:00+00:00"
    bars = [args[0] for path, args in logs if path == "erp/wip_bars"]
    assert len(bars) == 1
    assert _bar_values(bars[0]) == [0, 0, 1, 0, 0]