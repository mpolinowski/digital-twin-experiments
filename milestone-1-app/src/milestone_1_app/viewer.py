"""Replay the canonical plant event log into Rerun (M4).

    m1-viewer --run-dir run                     # spawn the viewer
    m1-viewer --run-dir run --save run/view.rrd # record only
    m1-viewer --run-dir run-m3                  # injected anomaly + resolution

Everything operational lives on the ``shift`` timeline so the 3D floor,
order table, WIP bars and telemetry scrub together. The floor is a
self-contained layout (no Blender mesh — this app is standalone): zone
pads, conveyor seams, and entity dots derived only from the canonical
log (motion.py — nothing fabricated).

The Findings panel merges TWO sources: process findings
(``finding_reported`` events) and watchdog findings (the
``findings.jsonl`` sidecar). Resolution status comes from the log's
``finding_resolved`` events, because the sidecar records the agent's
writes and the resolution history lives in the log — the M3 demo
resolved FND-W-001 through the MCP server while the sidecar still
said "open".

Read-only by construction: the viewer consumes the log and the sidecar
and never writes to the run dir (test_m4.py asserts the files are
untouched after a replay).
"""

from __future__ import annotations

import argparse
import json
import pathlib
from datetime import datetime

import numpy as np

import rerun as rr
import rerun.blueprint as rrb

from . import motion
from .quality import COLD_CHAIN_MAX_C, COLD_CHAIN_MIN_C
from .zones import PAD_HALF, UNIT_Z, ZONES, kind_rgb, zone_rgb

APP_ID = "milestone_1_app"

# Sampling cadence between consecutive events (the erp leg's value):
# fine enough that travel looks like travel, coarse enough that a
# 20-minute gap stays a handful of samples.
SAMPLE_DT_SECONDS = 60

# Zones the WIP bars cover. cold_store is ambient (telemetry only), so
# it never carries entities — a bar that can only be 0 is noise.
WIP_ZONES = ("dock", "cut", "canning", "pack", "load", "ship")


def read_events(run_dir: pathlib.Path) -> list[dict]:
    path = run_dir / "events.jsonl"
    if not path.exists():
        raise SystemExit(
            f"missing {path} — run the plant first:\n"
            f"  milestone-1-app --run-dir {run_dir}"
        )
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def read_sidecar(run_dir: pathlib.Path) -> list[dict]:
    """Watchdog findings (findings.jsonl). Empty when the watchdog
    never ran — the viewer must not require it."""
    path = run_dir / "findings.jsonl"
    if not path.exists():
        return []
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


# --------------------------------------------------------------------------
# Markdown panels
# --------------------------------------------------------------------------


def orders_markdown(orders: dict[str, dict]) -> str:
    rows = [
        "| Order | Customer | Product | Cans | Boxes | Status | Shipped | Closed |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for order_id in sorted(orders):
        o = orders[order_id]
        rows.append(
            f"| {order_id} | {o['customer']} | {o['product']} "
            f"| {o['qty_cans']} | {o['qty_boxes']} | {o['status']} "
            f"| {o['shipped_at'] or '-'} | {o['closed_at'] or '-'} |"
        )
    if len(rows) == 2:
        rows.append("| - | - | - | - | - | _no orders yet_ | - | - |")
    return "\n".join(rows)


def escalations_markdown(escalations: dict[str, dict]) -> str:
    rows = [
        "| Escalation | Severity | Entity | Check/Step | Opened | Status | Resolution |",
        "|---|---|---|---|---|---|---|",
    ]
    for esc_id in sorted(escalations):
        e = escalations[esc_id]
        status = "RESOLVED" if e["resolved_at"] else "**OPEN**"
        resolution = e["resolution"] or "-"
        rows.append(
            f"| {esc_id} | {e['severity']} | {e['entity_id'] or '-'} "
            f"| {e['step'] or e['detail'] or '-'} | {e['opened_at']} "
            f"| {status} | {resolution} |"
        )
    if len(rows) == 2:
        rows.append("| - | - | - | - | - | _no escalations_ | - |")
    return "\n".join(rows)


def quality_gates_markdown(gates: dict) -> str:
    counts = gates["counts"]
    rows = [
        "## Gate counts",
        f"pass **{counts['pass']}** · conditional **{counts['conditional']}**"
        f" · fail **{counts['fail']}** · total {sum(counts.values())}",
        "",
        "## Non-pass inspections",
        "| Entity | Step | Score | Decision | Reasons |",
        "|---|---|---|---|---|",
    ]
    if not gates["non_pass"]:
        rows.append("| - | - | - | - | _all inspections passed_ |")
    for insp in gates["non_pass"]:
        reasons = ", ".join(insp["reasons"]) or "-"
        rows.append(
            f"| {insp['entity_id']} | {insp['step']} "
            f"| {insp['score_total']} | {insp['gate']} | {reasons} |"
        )
    return "\n".join(rows)


def findings_markdown(
    process_findings: list[dict],
    sidecar_findings: list[dict],
    resolutions: dict[str, dict],
) -> str:
    """Full-log findings merge (static panel — visible at any cursor).

    Process findings come from ``finding_reported`` events; watchdog
    findings from the sidecar. A ``finding_resolved`` event in the log
    resolves either — the log outranks the sidecar's status field,
    which only records the agent's writes.
    """
    merged: dict[str, dict] = {}
    for f in process_findings:
        merged[f["finding_id"]] = {
            "source": "process",
            "status": "open",
            "sentence": f["sentence"],
            "evidence": f["evidence"],
        }
    for f in sidecar_findings:
        merged[f["finding_id"]] = {
            "source": f.get("source", "watchdog"),
            "status": f.get("status", "open"),
            "sentence": f.get("sentence", ""),
            "evidence": f.get("evidence", {}),
        }
    for finding_id, res in resolutions.items():
        if finding_id in merged:
            merged[finding_id]["status"] = "resolved"
            merged[finding_id]["resolution"] = res

    out = [
        "# Findings (full-log merge)",
        "",
        "Process findings (`finding_reported` events) + watchdog findings"
        " (`findings.jsonl`). Resolution comes from the log's"
        " `finding_resolved` events — the log outranks the sidecar status.",
        "",
    ]
    if not merged:
        out.append("_No findings — clean shift._")
        return "\n".join(out)
    for finding_id in sorted(merged):
        f = merged[finding_id]
        evidence = f["evidence"]
        check = evidence.get("check") or evidence.get("reason") or "-"
        status = f["status"].upper()
        out.append(
            f"### {finding_id} · {f['source']} · {check} · **{status}**"
        )
        out.append("")
        if f["sentence"]:
            out.append(f["sentence"])
            out.append("")
        if f["status"] == "resolved" and "resolution" in f:
            res = f["resolution"]
            out.append(
                f"Resolved by **{res.get('resolved_by', '?')}** at"
                f" {res.get('resolved_at', '?')}: {res.get('resolution', '-')}"
            )
            out.append("")
    return "\n".join(out)


# --------------------------------------------------------------------------
# Scene
# --------------------------------------------------------------------------


def log_scene() -> None:
    """Static floor: coordinates, zone pads, zone labels, conveyor seams."""
    rr.log("world", rr.ViewCoordinates.RIGHT_HAND_Z_UP, static=True)

    centers = []
    colors = []
    for _zone_id, (x, y, rgb) in ZONES.items():
        centers.append([x, y, 0.0])
        colors.append(rgb)
    rr.log(
        "world/zones/pads",
        rr.Boxes3D(
            centers=np.array(centers, dtype=np.float32),
            half_sizes=np.array(PAD_HALF, dtype=np.float32),
            colors=np.array(colors, dtype=np.uint8),
        ),
        static=True,
    )

    # Zone labels: labeled Points3D — Rerun renders 3D text at the point
    # positions (the flow-graph trick from the erp leg).
    label_pos = np.array(
        [[x, y, UNIT_Z + 0.55] for x, y, _ in ZONES.values()],
        dtype=np.float32,
    )
    label_colors = np.array([rgb for _, _, rgb in ZONES.values()], dtype=np.uint8)
    rr.log(
        "world/zones/labels",
        rr.Points3D(
            positions=label_pos,
            colors=label_colors,
            labels=list(ZONES),
            radii=rr.Radius.ui_points(1.0),
            show_labels=True,
        ),
        static=True,
    )

    for conv_id, endpoints in motion.conveyor_centerlines():
        rr.log(
            f"world/conveyors/{conv_id}",
            rr.LineStrips3D(
                [np.array(endpoints, dtype=np.float32)],
                colors=(150, 155, 165),
                radii=rr.Radius.ui_points(3.0),
            ),
            static=True,
        )


def log_units_at(paths: dict[str, motion.EntityPath], t: datetime) -> None:
    """One Points3D cloud with every entity currently on the floor.

    Always logged — the empty set is what makes rejected/disposed
    entities disappear (same convention as the erp leg).
    """
    positions, colors, labels = [], [], []
    for entity_id in sorted(paths):
        pos = motion.position_at(paths[entity_id], t)
        if pos is None:
            continue
        positions.append(pos)
        colors.append(kind_rgb(paths[entity_id].kind))
        labels.append(entity_id)
    rr.log(
        "world/floor/units",
        rr.Points3D(
            positions=np.array(positions, dtype=np.float32).reshape(-1, 3),
            colors=np.array(colors, dtype=np.uint8).reshape(-1, 3),
            labels=labels,
            radii=rr.Radius.ui_points(7.0),
            show_labels=False,
        ),
    )


def log_wip_bars(paths: dict[str, motion.EntityPath], t: datetime) -> None:
    """WIP per zone, re-logged at every event so the bars scrub.

    Bar order is identity (WIP_ZONES) and the view name carries the
    flow — 0.47's BarChart has no per-bar labels (erp leg convention).
    """
    counts = motion.wip_at(paths, t)
    rr.log(
        "erp/wip_bars",
        rr.BarChart(
            [counts.get(zone, 0) for zone in WIP_ZONES],
            color=[zone_rgb(zone) for zone in WIP_ZONES],
        ),
    )


def log_telemetry(ev: dict) -> None:
    """Cold-store temperature + the gate band it is judged against."""
    p = ev.get("payload", {})
    if p.get("zone") != "cold_store" or p.get("metric") != "temp_c":
        return
    rr.log("erp/telemetry/cold_store", rr.Scalars([p["value"]]))
    rr.log("erp/telemetry/window_min", rr.Scalars([COLD_CHAIN_MIN_C]))
    rr.log("erp/telemetry/window_max", rr.Scalars([COLD_CHAIN_MAX_C]))


# --------------------------------------------------------------------------
# Replay
# --------------------------------------------------------------------------


def replay(run_dir: pathlib.Path) -> dict:
    """Replay the run dir's canonical log into the current recording.

    Returns a summary dict (counts) — printed by main(), asserted by
    the tests. Read-only: consumes events.jsonl + findings.jsonl,
    never writes to the run dir.
    """
    events = read_events(run_dir)
    sidecar = read_sidecar(run_dir)
    paths = motion.build_paths(events)

    orders: dict[str, dict] = {}
    escalations: dict[str, dict] = {}
    gates = {
        "counts": {"pass": 0, "conditional": 0, "fail": 0},
        "non_pass": [],
    }
    throughput: dict[str, int] = {}
    process_findings: list[dict] = []
    resolutions: dict[str, dict] = {}

    log_scene()

    for i, ev in enumerate(events):
        t = motion.parse_ts(ev["at"])
        etype = ev["type"]
        p = ev.get("payload", {})
        rr.set_time("shift", timestamp=t)

        if etype == "order_placed":
            orders[p["order_id"]] = {
                "customer": p.get("customer", "?"),
                "product": p.get("product", "?"),
                "qty_cans": p.get("qty_cans", 0),
                "qty_boxes": p.get("qty_boxes", 0),
                "status": "placed",
                "shipped_at": None,
                "closed_at": None,
            }
        elif etype == "order_shipped":
            o = orders.get(p.get("order_id"))
            if o is not None:
                o["status"] = "shipped"
                o["shipped_at"] = p.get("shipped_at", ev["at"])
        elif etype == "cycle_closed":
            o = orders.get(p.get("order_id"))
            if o is not None:
                o["status"] = "closed"
                o["closed_at"] = ev["at"]
        elif etype == "escalation_opened":
            escalations[p["escalation_id"]] = {
                "severity": p.get("severity", "?"),
                "entity_id": p.get("entity_id"),
                "step": p.get("step"),
                "detail": p.get("detail"),
                "opened_at": p.get("opened_at", ev["at"]),
                "resolved_at": None,
                "resolved_by": None,
                "resolution": None,
            }
        elif etype == "escalation_resolved":
            e = escalations.get(p.get("escalation_id"))
            if e is not None:
                e["resolved_at"] = p.get("resolved_at", ev["at"])
                e["resolved_by"] = p.get("resolved_by")
                e["resolution"] = p.get("resolution")
        elif etype == "inspection_recorded":
            gate = p.get("gate", "?")
            if gate in gates["counts"]:
                gates["counts"][gate] += 1
            if gate != "pass":
                gates["non_pass"].append(
                    {
                        "entity_id": p.get("entity_id", "?"),
                        "step": p.get("step", "?"),
                        "score_total": p.get("score_total", "?"),
                        "gate": gate,
                        "reasons": p.get("reasons", []),
                    }
                )
        elif etype == "entity_step_passed":
            step = p.get("step", "?")
            throughput[step] = throughput.get(step, 0) + 1
            rr.log(f"erp/throughput/{step}", rr.Scalars([throughput[step]]))
        elif etype == "telemetry_read":
            log_telemetry(ev)
        elif etype == "finding_reported":
            process_findings.append(
                {
                    "finding_id": p["finding_id"],
                    "sentence": p.get("sentence", ""),
                    "evidence": p.get("evidence", {}),
                }
            )
        elif etype == "finding_resolved":
            resolutions[p["finding_id"]] = {
                "resolved_by": p.get("resolved_by"),
                "resolved_at": p.get("resolved_at", ev["at"]),
                "resolution": p.get("resolution"),
            }

        # Panels re-logged at every event so they scrub with the cursor.
        rr.log(
            "erp/orders",
            rr.TextDocument(
                orders_markdown(orders), media_type=rr.MediaType.MARKDOWN
            ),
        )
        rr.log(
            "erp/escalations",
            rr.TextDocument(
                escalations_markdown(escalations),
                media_type=rr.MediaType.MARKDOWN,
            ),
        )
        rr.log(
            "erp/quality_gates",
            rr.TextDocument(
                quality_gates_markdown(gates),
                media_type=rr.MediaType.MARKDOWN,
            ),
        )
        log_wip_bars(paths, t)
        log_units_at(paths, t)

        # Interpolate between events so entities travel, not teleport.
        if i + 1 < len(events):
            t_next = motion.parse_ts(events[i + 1]["at"])
            for ts in motion.sample_times(t, t_next, SAMPLE_DT_SECONDS):
                rr.set_time("shift", timestamp=ts)
                log_units_at(paths, ts)

    # Static findings panel: full-log merge, visible at any cursor.
    rr.log(
        "erp/findings",
        rr.TextDocument(
            findings_markdown(process_findings, sidecar, resolutions),
            media_type=rr.MediaType.MARKDOWN,
        ),
        static=True,
    )

    return {
        "events": len(events),
        "entities": len(paths),
        "orders": len(orders),
        "escalations": len(escalations),
        "findings": len(process_findings) + len(sidecar),
        "throughput": dict(throughput),
    }


# --------------------------------------------------------------------------
# Blueprint + CLI
# --------------------------------------------------------------------------


def blueprint() -> rrb.Blueprint:
    """Floor tab (3D + order/finding panels) and ERP tab (charts).

    Time-series views are pinned to the full shift window so the cursor
    always sits inside the recorded range (the erp leg's full_shift
    convention — an unpinned view can open with the timeline out of
    range and look empty).
    """
    floor = rrb.Horizontal(
        rrb.Spatial3DView(origin="world", name="Floor"),
        rrb.Vertical(
            rrb.TextDocumentView(origin="erp/orders", name="Orders"),
            rrb.TextDocumentView(
                origin="erp/findings", name="Findings (full log)"
            ),
            rrb.TextDocumentView(origin="erp/escalations", name="Escalations"),
        ),
        column_shares=[2.5, 1],
        name="Floor",
    )

    full_shift = rrb.VisibleTimeRange(
        "shift",
        start=rrb.TimeRangeBoundary(None, kind="infinite"),
        end=rrb.TimeRangeBoundary(None, kind="infinite"),
    )
    erp = rrb.Vertical(
        rrb.Horizontal(
            rrb.TimeSeriesView(
                origin="erp/telemetry",
                name="Cold store °C (gate window 2–6)",
                time_ranges=full_shift,
            ),
            rrb.TimeSeriesView(
                origin="erp/throughput",
                name="Throughput (entities passed / step)",
                time_ranges=full_shift,
            ),
            name="ERP timeseries",
        ),
        rrb.Horizontal(
            rrb.BarChartView(
                origin="erp/wip_bars",
                name="WIP (dock→cut→canning→pack→load→ship)",
            ),
            rrb.TextDocumentView(
                origin="erp/quality_gates", name="Quality gates"
            ),
            name="ERP charts",
        ),
        name="ERP",
    )

    return rrb.Blueprint(rrb.Tabs(floor, erp, active_tab=0), rrb.TimePanel())


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="m1-viewer", description=__doc__)
    rr.script_add_args(parser)
    parser.add_argument(
        "--run-dir",
        default="run",
        help="run dir containing events.jsonl (+ findings.jsonl sidecar)",
    )
    args = parser.parse_args(argv)

    run_dir = pathlib.Path(args.run_dir)
    if not (run_dir / "events.jsonl").exists():
        raise SystemExit(
            f"missing {run_dir}/events.jsonl — run the plant first:\n"
            f"  milestone-1-app --run-dir {run_dir}"
        )

    bp = blueprint()
    rr.script_setup(args, APP_ID, default_blueprint=bp)
    if not (args.stdout or args.save or args.headless):
        # default_blueprint is only a template when a recording stream
        # exists; force-send so the tabs land as designed (erp leg).
        rr.send_blueprint(bp)

    summary = replay(run_dir)
    print(
        f"[view] events={summary['events']} entities={summary['entities']} "
        f"orders={summary['orders']} escalations={summary['escalations']} "
        f"findings={summary['findings']} throughput={summary['throughput']}"
    )
    rr.script_teardown(args)


if __name__ == "__main__":
    main()