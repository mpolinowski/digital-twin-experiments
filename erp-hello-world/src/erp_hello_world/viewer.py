"""Replay the canonical ERP event log into Rerun.

    uv run erp-hello-world                    # spawns the viewer
    uv run erp-hello-world --save run/erp.rrd # record only

Everything operational lives on the ``shift`` timeline so the 3D floor,
order table, throughput and WIP scrub together. The static Blender mesh
(from ../blender-hello-world/run/mesh.npz, if built) is the floor the
units move over: totes dwell on zone anchors and interpolate along the
seam centerlines between events (motion.py), derived only from the
canonical ERP log.
"""

from __future__ import annotations

import argparse
import pathlib
from collections import defaultdict
from datetime import datetime

import numpy as np

import rerun as rr
import rerun.blueprint as rrb

from . import motion
from .adapter import read_events
from .zones import ZONES, unit_anchor, zone_rgb

APP_ID = "erp_hello_world"
REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
EVENTS_PATH = REPO_ROOT / "run" / "events.jsonl"
MESH_PATH = REPO_ROOT.parent / "blender-hello-world" / "run" / "mesh.npz"
# Interpolation sampling rate between ERP events (seconds): fine enough
# that a 4-minute transit shows ~4 in-between positions, coarse enough
# to keep the rrd small.
SAMPLE_DT_SECONDS = 60


class State:
    """Projection of the event log: orders, units in flight, throughput.

    Pure data — the viewer logs it, tests assert on it. ERP stays the
    system of record; this is a read-only projection.
    """

    def __init__(self) -> None:
        self.orders: dict[str, dict] = {}   # order_id -> row
        self.units: dict[str, dict] = {}    # unit_id -> {"zone", "order"}
        self.throughput: dict[str, int] = defaultdict(int)  # zone -> exits
        self.alerts: list[dict] = []

    def apply(self, ev: dict) -> None:
        event = ev.get("event")
        meta = ev.get("meta") or {}

        if event == "order.received":
            self.orders[ev["order_id"]] = {
                "status": "received",
                "units": set(),
                "packed": set(),
                "due": meta.get("due", "-"),
                "customer": meta.get("customer", "-"),
            }
            return

        if event == "material.intake":
            row = self.orders.setdefault(
                ev["order_id"],
                {"status": "received", "units": set(), "packed": set(),
                 "due": "-", "customer": "-"},
            )
            row["units"].add(ev["unit_id"])
            row["status"] = "in production"
            self.units[ev["unit_id"]] = {"zone": ev["zone"],
                                         "order": ev["order_id"]}
            return

        if event == "unit.stage.enter":
            if ev["unit_id"] in self.units:
                self.units[ev["unit_id"]]["zone"] = ev["zone"]
            return

        if event == "unit.stage.exit":
            self.throughput[ev["zone"]] += 1
            return

        if event == "order.packed":
            row = self.orders.get(ev["order_id"])
            if row is not None:
                row["packed"].add(ev["unit_id"])
                if row["units"] and row["packed"] >= row["units"]:
                    row["status"] = "packed"
            self.units[ev["unit_id"]] = {"zone": "pack",
                                         "order": ev["order_id"]}
            return

        if event == "order.shipped":
            row = self.orders.get(ev["order_id"])
            if row is not None:
                row["status"] = "shipped"
                for unit_id in row["units"]:
                    self.units.pop(unit_id, None)
            return

        if event == "alert.raised":
            self.alerts.append(ev)
            return
        # Unknown canonical events: ignored by the projection (the
        # adapter already turned raw junk into alerts).

    def wip(self) -> dict[str, int]:
        counts: dict[str, int] = defaultdict(int)
        for info in self.units.values():
            counts[info["zone"]] += 1
        return dict(counts)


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
    erp = rrb.Horizontal(
        rrb.TimeSeriesView(origin="erp/throughput", name="Throughput",
                           time_ranges=full_shift),
        rrb.TimeSeriesView(origin="erp/wip", name="WIP",
                           time_ranges=full_shift),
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


def replay(events_path: pathlib.Path) -> State:
    """Log every event in order on the ``shift`` timeline; return final
    state (for tests and the summary line)."""
    state = State()
    events = list(read_events(events_path))
    paths = motion.build_paths(events)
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

    return state


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    rr.script_add_args(parser)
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
    state = replay(EVENTS_PATH)
    print(f"[view] orders={len(state.orders)} "
          f"units_in_flight={len(state.units)} "
          f"alerts={len(state.alerts)} "
          f"throughput={dict(state.throughput)}")
    rr.script_teardown(args)


if __name__ == "__main__":
    main()