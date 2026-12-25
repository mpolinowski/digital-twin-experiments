"""Replay the canonical ERP event log into Rerun.

    uv run erp-hello-world                    # spawns the viewer
    uv run erp-hello-world --save run/erp.rrd # record only
    uv run erp-hello-world --from-snapshot    # fast start: tail replay

Everything operational lives on the ``shift`` timeline so the 3D floor,
order table, throughput and WIP scrub together. The static Blender mesh
(from ../blender-hello-world/run/mesh.npz, if built) is the floor the
units move over: totes dwell on zone anchors and interpolate along the
seam centerlines between events (motion.py), derived only from the
canonical ERP log. The factory-flow topology (erp/flow: GraphNodes +
GraphEdges) is static structure — topology, not timeline data — and is
rendered through a 3D projection at erp/flow_3d because rerun 0.47
collapses static graphs that carry recorded positions whenever ANY
named timeline exists in the recording (the driver logs on "shift").
"""

from __future__ import annotations

import argparse
import pathlib
from datetime import datetime

import numpy as np

import rerun as rr
import rerun.blueprint as rrb

from . import anomaly, advise, motion
from .adapter import read_events
from .snapshot import load_snapshot, restore as restore_snapshot
from .state import State  # re-exported: snapshot builder + tests use it
from .zones import UNIT_Z, ZONES, unit_anchor, zone_rgb

APP_ID = "erp_hello_world"
REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
EVENTS_PATH = REPO_ROOT / "run" / "events.jsonl"
SNAPSHOT_PATH = REPO_ROOT / "run" / "snapshot.json"
MESH_PATH = REPO_ROOT.parent / "blender-hello-world" / "run" / "mesh.npz"
# Interpolation sampling rate between ERP events (seconds): fine enough
# that a 4-minute transit shows ~4 in-between positions, coarse enough
# to keep the rrd small.
SAMPLE_DT_SECONDS = 60


# State (the projection itself) lives in state.py — shared verbatim
# with the snapshot builder. Re-exported at the top of this module so
# ``from erp_hello_world.viewer import State`` keeps working.


def orders_markdown(state: State) -> str:
    rows = ["| Order | Customer | Status | Units | Packed | Due |",
            "|---|---|---|---|---|---|"]
    rows += [
        f"| {oid} | {o['customer']} | {o['status']} | {len(o['units'])} "
        f"| {len(o['packed'])} | {o['due']} |"
        for oid, o in sorted(state.orders.items())
    ]
    return "\n".join(rows)


def alerts_markdown(state: State) -> str:
    rows = ["| Time | Reason | Detail |", "|---|---|---|"]
    for alert in state.alerts:
        meta = alert.get("meta") or {}
        detail = meta.get("raw") or ", ".join(
            f"{k}={v}" for k, v in meta.items()
        )
        rows.append(f"| {alert['ts']} | {meta.get('reason', 'alarm')} "
                    f"| {detail} |")
    if len(rows) == 2:
        rows.append("| - | - | no alerts |")
    return "\n".join(rows)


def blueprint() -> rrb.Blueprint:
    floor = rrb.Horizontal(
        rrb.Spatial3DView(origin="world", name="Floor"),
        rrb.Vertical(
            rrb.TextDocumentView(origin="erp/orders", name="Orders"),
            rrb.TextDocumentView(origin="erp/alerts", name="Alerts"),
            rrb.TextDocumentView(origin="erp/anomalies", name="Findings"),
            rrb.TextDocumentView(
                origin="erp/recommendations", name="Advice"),
        ),
        column_shares=[2.5, 1],
        name="Floor",
    )
    # Pin both time-series views to the full shift: without an explicit
    # range the viewer opens on a ~1-minute window around the time
    # cursor, which hides the entire step history (found via Mike's
    # ERP-tab screenshot).
    full_shift = rrb.VisibleTimeRange(
        "shift",
        start=rrb.TimeRangeBoundary(None, kind="infinite"),
        end=rrb.TimeRangeBoundary(None, kind="infinite"),
    )
    # ERP tab is a 2x2: time-series on top (throughput + WIP history),
    # current-state charts below (WIP bars + flow topology). Both time
    # series stay pinned to the full shift; the bar chart follows the
    # time cursor and the flow topology is static structure. The Flow
    # panel is a Spatial3DView over erp/flow_3d, NOT a GraphView over
    # erp/flow: 0.47 collapses static GraphViews that carry recorded
    # positions whenever any named timeline exists (probes v2/v3/v4a/
    # v5 — the driver logs on "shift"), while static 3D renders fine
    # under any timeline (the Floor tab proves it).
    erp = rrb.Vertical(
        rrb.Horizontal(
            rrb.TimeSeriesView(origin="erp/throughput", name="Throughput",
                               time_ranges=full_shift),
            rrb.TimeSeriesView(origin="erp/wip", name="WIP",
                               time_ranges=full_shift),
            name="ERP timeseries",
        ),
        rrb.Horizontal(
            # Bar ORDER is the identity (0.47 BarChart has no per-bar
            # labels): the zone order goes in the view name.
            rrb.BarChartView(
                origin="erp/wip_bars",
                name="WIP (receiving→cold_store→process→pack→ship)"),
            rrb.Spatial3DView(origin="erp/flow_3d", name="Flow"),
            name="ERP charts",
        ),
        name="ERP",
    )
    return rrb.Blueprint(rrb.Tabs(floor, erp, active_tab=0), rrb.TimePanel())


def log_scene() -> None:
    """Static geometry: Z-up frame + the Blender mesh, if it exists."""
    rr.log("world", rr.ViewCoordinates.RIGHT_HAND_Z_UP, static=True)
    if MESH_PATH.exists():
        with np.load(MESH_PATH) as mesh:
            rr.log("world/mesh", rr.Mesh3D(
                vertex_positions=mesh["xyz"],
                vertex_colors=mesh["colors"]), static=True)
    else:
        print(f"[view] no mesh at {MESH_PATH} — units on an empty floor "
              f"(build ../blender-hello-world for the factory scene)")


def log_units(state: State) -> None:
    """One Points3D entity holding every tote in flight (warehouse
    pattern). Always logged — an empty set is what makes shipped totes
    disappear from the floor on the next event."""
    positions, colors, labels = [], [], []
    for unit_id, info in sorted(state.units.items()):
        positions.append(unit_anchor(info["zone"], unit_id))
        colors.append(zone_rgb(info["zone"]))
        labels.append(unit_id)
    rr.log("world/floor/units", rr.Points3D(
        positions=np.array(positions, dtype=np.float32).reshape(-1, 3),
        colors=np.array(colors, dtype=np.uint8).reshape(-1, 3),
        labels=labels,
        radii=rr.Radius.ui_points(7),
        show_labels=False))


def log_units_at(paths: dict, t: datetime) -> None:
    """Tote cloud from interpolated motion paths — logged between
    events so totes visibly travel instead of teleporting."""
    positions, colors, labels = [], [], []
    for unit_id in sorted(paths):
        pos = motion.position_at(paths[unit_id], t)
        if pos is None:
            continue  # pre-intake or shipped: not on the floor
        positions.append(pos)
        colors.append(zone_rgb(motion.zone_at(paths[unit_id], t)))
        labels.append(unit_id)
    rr.log("world/floor/units", rr.Points3D(
        positions=np.array(positions, dtype=np.float32).reshape(-1, 3),
        colors=np.array(colors, dtype=np.uint8).reshape(-1, 3),
        labels=labels,
        radii=rr.Radius.ui_points(7),
        show_labels=False))


def log_conveyors() -> None:
    """Static seam centerlines joining the zones (world/conveyors/*)."""
    for conv_id, endpoints in motion.conveyor_centerlines():
        rr.log(f"world/conveyors/{conv_id}",
               rr.LineStrips3D([np.array(endpoints, dtype=np.float32)],
                               colors=(150, 155, 165),
                               radii=rr.Radius.ui_points(3)),
               static=True)


def flow_components():
    """(node_ids, positions, colors, edges) for the erp/flow graph.

    Extracted from log_flow_graph so tests can assert the topology
    without a recording stream: nodes are the five zones in ZONES
    order at their floor-plan positions; edges are the four directed
    seams from motion.SEAMS (receiving -> cold_store -> process ->
    pack -> ship).
    """
    node_ids = list(ZONES)  # insertion order == flow order
    positions = [ZONES[zone_id][:2] for zone_id in node_ids]
    colors = [zone_rgb(zone_id) for zone_id in node_ids]
    edges = list(motion.SEAMS)
    return node_ids, positions, colors, edges


def log_flow_graph() -> None:
    """Static material-flow topology at erp/flow (map recipe 6).

    Nodes + edges in ONE rr.log call (the official graphs-example
    pattern), static=True: the topology is structure, not operational
    data — it must not scrub with the shift.
    """
    node_ids, positions, colors, edges = flow_components()
    rr.log("erp/flow",
           rr.GraphNodes(node_ids, positions=positions, colors=colors,
                         labels=node_ids, show_labels=True),
           rr.GraphEdges(edges, graph_type=rr.GraphType.Directed),
           static=True)


def flow_3d_components():
    """(positions, colors, seams) for the 3D flow rendering at erp/flow_3d.

    Same topology as flow_components() — the GraphNodes/GraphEdges data
    contract at erp/flow stays the source of truth — projected to 3D
    floor coordinates (plan x, plan y, UNIT_Z) so a Spatial3DView can
    render it: 0.47 collapses static GraphViews carrying recorded
    positions under any named timeline, while static 3D renders fine.
    """
    positions = [(*ZONES[zone_id][:2], UNIT_Z) for zone_id in ZONES]
    colors = [zone_rgb(zone_id) for zone_id in ZONES]
    seams = list(motion.SEAMS)
    return positions, colors, seams


def log_flow_graph_3d() -> None:
    """Render the flow topology in 3D at erp/flow_3d (the Flow panel).

    Five zone-colored Points3D at the floor-plan positions with the
    zone ids as labels, joined by four Arrows3D along motion.SEAMS
    (neutral gray, like the conveyor lines). Static: topology is
    structure, not operational data — it must not scrub with the shift.
    """
    rr.log("erp/flow_3d", rr.ViewCoordinates.RIGHT_HAND_Z_UP, static=True)
    positions, colors, seams = flow_3d_components()
    pos3 = np.array(positions, dtype=np.float32).reshape(-1, 3)
    rr.log("erp/flow_3d/nodes", rr.Points3D(
        positions=pos3,
        colors=np.array(colors, dtype=np.uint8).reshape(-1, 3),
        labels=list(ZONES),
        show_labels=True,
        radii=rr.Radius.ui_points(10)), static=True)
    index = {zone_id: i for i, zone_id in enumerate(ZONES)}
    origins = np.array([pos3[index[a]] for a, _ in seams], dtype=np.float32)
    vectors = np.array(
        [pos3[index[b]] - pos3[index[a]] for a, b in seams],
        dtype=np.float32)
    rr.log("erp/flow_3d/seams", rr.Arrows3D(
        vectors=vectors,
        origins=origins,
        colors=(150, 155, 165),
        radii=rr.Radius.ui_points(4),
        show_labels=False), static=True)


def wip_bar_values(state: State) -> list[int]:
    """WIP counts in ZONES order — bar ORDER is the chart's identity.

    0.47's BarChart has no per-bar label field (``abscissa`` is a
    numeric x coordinate, verified against the installed source), so
    the zone order — receiving, cold_store, process, pack, ship —
    goes in the view name instead. Values come only from state.wip():
    no fabricated counts.
    """
    wip = state.wip()
    return [wip.get(zone_id, 0) for zone_id in ZONES]


def log_wip_bars(state: State) -> None:
    """One BarChart at erp/wip_bars: current WIP per zone in flow
    order, zone-colored like the unit dots and flow-graph nodes."""
    rr.log("erp/wip_bars", rr.BarChart(
        wip_bar_values(state),
        color=[zone_rgb(zone_id) for zone_id in ZONES]))


def log_ai_layer(events: list[dict]) -> tuple[list, list]:
    """P4 derived layer: anomaly findings + ADVISORY recommendations as
    static TextDocuments at erp/anomalies / erp/recommendations.

    Read-only by construction: the scan consumes the canonical log and
    writes documents — never events. Returns (findings, recommendations)
    for tests and the [ai] summary line.
    """
    findings = anomaly.run_anomaly_scan(events)
    recs = advise.recommend(findings)
    rr.log("erp/anomalies", rr.TextDocument(
        anomaly.findings_markdown(findings),
        media_type=rr.MediaType.MARKDOWN), static=True)
    rr.log("erp/recommendations", rr.TextDocument(
        advise.recommendations_markdown(recs),
        media_type=rr.MediaType.MARKDOWN), static=True)
    print(f"[ai] findings={len(findings)} recommendations={len(recs)}")
    return findings, recs


def _log_restored_state(state: State, paths: dict,
                        snap_ts: str | None) -> None:
    """Log the projected state once at the snapshot ts — the fast-start
    picture: order + alert tables, WIP for every zone, throughput for
    zones that exited, and the floor (interpolated tote positions) at
    snap_ts. Mirrors what a full replay would have logged by then."""
    if snap_ts is None:
        return  # empty snapshot: the tail is the whole history
    t = datetime.fromisoformat(snap_ts)
    rr.set_time("shift", timestamp=t)
    rr.log("erp/orders", rr.TextDocument(
        orders_markdown(state), media_type=rr.MediaType.MARKDOWN))
    rr.log("erp/alerts", rr.TextDocument(
        alerts_markdown(state), media_type=rr.MediaType.MARKDOWN))
    wip = state.wip()
    for zone_id in sorted(ZONES):
        rr.log(f"erp/wip/{zone_id}",
               rr.Scalars([wip.get(zone_id, 0)]))
    log_wip_bars(state)
    for zone_id, value in sorted(state.throughput.items()):
        rr.log(f"erp/throughput/{zone_id}",
               rr.Scalars([value]))
    log_units_at(paths, t)


def replay(events_path: pathlib.Path,
           snapshot_path: pathlib.Path | None = None) -> State:
    """Log every event in order on the ``shift`` timeline; return final
    state (for tests and the summary line).

    With ``snapshot_path`` (P2.5 fast start): restore the projected
    state from a snapshot, log it once at the snapshot ts, then replay
    only the tail events. Motion paths always come from the FULL
    history — a unit mid-floor at the snapshot ts needs its whole
    journey to position correctly.
    """
    state = State()
    events = list(read_events(events_path))
    all_events = list(events)  # full history: the AI-layer scan sees
                               # everything, even in snapshot mode
    paths = motion.build_paths(events)

    if snapshot_path is not None:
        try:
            snapshot = load_snapshot(snapshot_path, events_path)
            state, line_count = restore_snapshot(snapshot, len(events))
        except ValueError as err:
            raise SystemExit(f"snapshot: {err}") from None
        events = events[line_count:]
        _log_restored_state(state, paths, snapshot.get("last_ts"))
        print(f"[view] snapshot at {snapshot.get('last_ts')}: state "
              f"restored, replaying tail of {len(events)} events")

    for i, ev in enumerate(events):
        rr.set_time("shift", timestamp=datetime.fromisoformat(ev["ts"]))

        # apply first: the logged throughput must include the exit that
        # triggered it (logging pre-apply undercounts every zone by 1).
        state.apply(ev)

        if ev.get("event") == "unit.stage.exit":
            zone = ev["zone"]
            rr.log(f"erp/throughput/{zone}",
                   rr.Scalars([state.throughput[zone]]))

        rr.log("erp/orders", rr.TextDocument(
            orders_markdown(state), media_type=rr.MediaType.MARKDOWN))
        rr.log("erp/alerts", rr.TextDocument(
            alerts_markdown(state), media_type=rr.MediaType.MARKDOWN))
        # Log every zone on every event: a zone that empties must log
        # its 0, or its last non-zero value hangs on the plot forever
        # (same "always log the empty set" pattern as log_units).
        wip = state.wip()
        for zone_id in sorted(ZONES):
            rr.log(f"erp/wip/{zone_id}",
                   rr.Scalars([wip.get(zone_id, 0)]))
        log_wip_bars(state)
        log_units(state)

        # Between events: sample interpolated positions so totes travel
        # along the seams instead of teleporting between anchors.
        if i + 1 < len(events):
            t_now = datetime.fromisoformat(ev["ts"])
            t_next = datetime.fromisoformat(events[i + 1]["ts"])
            for ts in motion.sample_times(t_now, t_next,
                                          SAMPLE_DT_SECONDS):
                rr.set_time("shift", timestamp=ts)
                log_units_at(paths, ts)

    # AI layer (P4): derived findings over the FULL log, logged once as
    # static documents. The scan is a whole-log analysis, not per-event
    # state; static=True (like the flow graph) keeps it visible at any
    # cursor position, and the panel titles state the derivation scope.
    log_ai_layer(all_events)

    return state


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    rr.script_add_args(parser)
    parser.add_argument(
        "--from-snapshot", nargs="?", const=str(SNAPSHOT_PATH),
        default=None, metavar="PATH",
        help="fast start: restore a snapshot (default: run/snapshot.json) "
             "and replay only the tail events")
    args = parser.parse_args(argv)

    if not EVENTS_PATH.exists():
        raise SystemExit(
            f"missing {EVENTS_PATH} — run first:\n"
            "  uv run erp-fake && uv run erp-adapter"
        )

    bp = blueprint()
    rr.script_setup(args, APP_ID, default_blueprint=bp)
    if not (args.stdout or args.save or args.headless):
        # default_blueprint is only a template: a viewer that already has
        # blueprint state for this app_id (stale window, relayed session)
        # ignores it. Force the layout active so the panels always show.
        rr.send_blueprint(bp)
    log_scene()
    log_conveyors()
    log_flow_graph()
    log_flow_graph_3d()
    snapshot_path = (pathlib.Path(args.from_snapshot)
                     if args.from_snapshot else None)
    state = replay(EVENTS_PATH, snapshot_path)
    print(f"[view] orders={len(state.orders)} "
          f"units_in_flight={len(state.units)} "
          f"alerts={len(state.alerts)} "
          f"throughput={dict(state.throughput)}")
    rr.script_teardown(args)


if __name__ == "__main__":
    main()