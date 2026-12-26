"""Replay the ingestion log into Rerun (MISSION L3).

    m3-viewer --run-dir run                     # spawn the viewer
    m3-viewer --run-dir run --save run/view.rrd # record only

Two surfaces, both derived only from the canonical ingestion log (nothing
fabricated — same discipline as the m1 viewer):

  * **Perception** — the H1 camera recipe. Each ``snapshot_captured`` is
    logged as an ``EncodedImage`` at ``cam/<cam_id>/image``; each YOLO
    detection frame as ``Boxes2D`` at ``cam/<cam_id>/detections``, on one
    shared ``feed`` timeline. The 2D view's origin is the CAMERA ROOT so
    the image and the sibling boxes share one subtree (an image-path
    origin would silently drop the boxes). The wire carries **no
    correlation id** between a snapshot and a detection frame, so each is
    logged at its own timestamp — pairing them would be fabrication.
    Landing detections on the floor is L4's ``registration.py`` job.
  * **Health** — ``health.health_doc`` evaluated at the end of the replay,
    rendered as a markdown panel: per-source state (the trichotomy),
    last-seen, and gap accounting. Pure function of (events, t), so it
    scrubs-safe like the m2 panels.

  * **Floor** — the static zone layout from ``zones.py`` as 3D spatial
    context for what the camera watches. m3 ingests camera data, not
    plant entity events, so there is no entity traffic on the floor —
    zone pads, conveyor seams and labels only (motion is m1's domain;
    rendering entities here would be invented).

Read-only by construction: the viewer consumes the log and never writes
to it (the ingestion log is append-only and owned by the adapter).
"""
from __future__ import annotations

import argparse
import pathlib
import sys

import numpy as np
import rerun as rr
import rerun.blueprint as rrb

from . import health, motion, zones
from .motion import parse_ts

APP_ID = "milestone_3_app"
FEED_TIMELINE = "feed"
LOG_NAME = "ingest.jsonl"


# --- floor (static spatial context) ------------------------------------------
def log_floor() -> None:
    """Zone pads + conveyor seams + labels. Static; no entity dots (m3 has
    no entity events — see module docstring)."""
    rr.log("world", rr.ViewCoordinates.RIGHT_HAND_Z_UP, static=True)

    centers, colors = [], []
    for _zone_id, (x, y, rgb) in zones.ZONES.items():
        centers.append([x, y, 0.0])
        colors.append(rgb)
    rr.log(
        "world/zones/pads",
        rr.Boxes3D(
            centers=np.array(centers, dtype=np.float32),
            half_sizes=np.array(zones.PAD_HALF, dtype=np.float32),
            colors=np.array(colors, dtype=np.uint8),
        ),
        static=True,
    )

    label_pos = np.array(
        [[x, y, zones.UNIT_Z + 0.55] for x, y, _ in zones.ZONES.values()],
        dtype=np.float32,
    )
    label_colors = np.array(
        [rgb for _, _, rgb in zones.ZONES.values()], dtype=np.uint8)
    rr.log(
        "world/zones/labels",
        rr.Points3D(
            positions=label_pos,
            colors=label_colors,
            labels=list(zones.ZONES),
            radii=rr.Radius.ui_points(1.0),
            show_labels=True,
        ),
        static=True,
    )

    centerlines = getattr(motion, "conveyor_centerlines", None)
    if centerlines is not None:
        for conv_id, endpoints in centerlines():
            rr.log(
                f"world/conveyors/{conv_id}",
                rr.LineStrips3D(
                    [np.array(endpoints, dtype=np.float32)],
                    colors=(150, 155, 165),
                    radii=rr.Radius.ui_points(3.0),
                ),
                static=True,
            )


# --- perception (camera feed + detection overlay) ----------------------------
def _log_snapshot(run_dir: pathlib.Path, cam_id: str, payload: dict) -> None:
    rel = payload.get("path")
    if not rel:
        return
    img_path = run_dir / rel
    if not img_path.exists():
        return  # artifact cited but absent (cleaned run dir) — skip, say nothing
    media = "image/jpeg" if payload.get("format", "jpeg") == "jpeg" else \
        f"image/{payload.get('format', 'jpeg')}"
    try:
        rr.log(f"cam/{cam_id}/image",
               rr.EncodedImage(path=str(img_path), media_type=media))
    except Exception as exc:  # a stub fixture the logger refuses must not
        print(f"[viewer] snapshot {rel} not logged: {exc}",  # kill the replay
              file=sys.stderr, flush=True)


def _log_detections(cam_id: str, payload: dict) -> None:
    dets = payload.get("detections")
    if not dets:
        return  # alarm-only frame (no YOLO array) — nothing to draw
    array = np.array(
        [[d.get("x", 0), d.get("y", 0), d.get("w", 0), d.get("h", 0)]
         for d in dets],
        dtype=np.float32).reshape(-1, 4)
    labels = [str(d.get("class", "?")) for d in dets]
    rr.log(
        f"cam/{cam_id}/detections",
        rr.Boxes2D(
            array=array,
            array_format=rr.Box2DFormat.XYWH,  # ENUM — bare string raises
            labels=labels,
            show_labels=True,
        ),
    )


# --- health panel -------------------------------------------------------------
def health_text(doc: dict) -> str:
    lines = [
        "# Source health",
        "",
        f"- evaluated at: `{doc['t']}` (epoch seconds)",
        f"- silence threshold: {doc['silence_threshold_s']}s",
        f"- torn tail: {'YES — log completeness suspect' if doc['torn_tail'] else 'no'}",
        "",
    ]
    if not doc["sources"]:
        lines.append("_no sources in the log yet._")
        return "\n".join(lines)
    for sid, s in doc["sources"].items():
        lines.append(f"## {sid} — `{s['state']}`")
        if s["reason"]:
            lines.append(f"- reason: `{s['reason']}`")
        lines.append(f"- last seen: {s['last_seen_at'] or 'never'}"
                     + (f" (silent {s['silent_for_s']}s)"
                        if s["silent_for_s"] is not None else ""))
        lines.append(f"- last seq: {s['last_seq']}")
        lines.append(f"- wire events: {s['wire_events']}, "
                     f"lifecycle: {s['lifecycle_events']}, "
                     f"births: {s['births']}")
        gaps = s["gaps"]
        lines.append(f"- gaps: {len(gaps)} total, {s['open_gaps']} open")
        for g in gaps:
            detail = _gap_detail(g)
            lines.append(f"  - `{g['reason']}` {detail} @ {g['at']}")
        lines.append("")
    return "\n".join(lines)


def _gap_detail(g: dict) -> str:
    if "missing_from" in g:
        return f"missing seq {g['missing_from']}..{g['missing_to']}"
    if "gap_start" in g or "gap_end" in g:
        return f"window {g.get('gap_start')} → {g.get('gap_end')}"
    return ""


# --- replay -------------------------------------------------------------------
def replay(run_dir: pathlib.Path) -> dict:
    events, torn, corrupt = health.read_ingest_log(run_dir / LOG_NAME)

    log_floor()

    cams: dict[str, int] = {}
    last_epoch: float | None = None
    for ev in events:
        payload = ev.get("payload")
        if not isinstance(payload, dict):
            continue
        cam_id = payload.get("source_entity_id")
        if not isinstance(cam_id, str) or not cam_id:
            continue
        at = ev.get("at")
        t = parse_ts(at) if at else None
        if t is not None:
            rr.set_time(FEED_TIMELINE, timestamp=t)
            ep = health._epoch(at)
            if ep is not None and (last_epoch is None or ep > last_epoch):
                last_epoch = ep

        etype = ev.get("type")
        if etype == "snapshot_captured":
            _log_snapshot(run_dir, cam_id, payload)
            cams.setdefault(cam_id, 0)
        elif etype == "detection_observed" and payload.get("detections"):
            _log_detections(cam_id, payload)
            cams.setdefault(cam_id, 0)

    # Health panel: the doc at the end of the replay (pure function of
    # events + t), so it reflects the final known state of every source.
    t_end = last_epoch if last_epoch is not None else 0.0
    doc = health.health_doc(events, t_end,
                            health.DEFAULT_SILENCE_THRESHOLD_S, torn)
    rr.log("health/doc",
           rr.TextDocument(health_text(doc), media_type=rr.MediaType.MARKDOWN))

    return {
        "events": len(events),
        "cameras": len(cams),
        "torn_tail": torn,
        "corrupt_lines": corrupt,
        "health": doc["summary"],
    }


# --- blueprint + CLI ----------------------------------------------------------
def blueprint(cam_ids: list[str]) -> rrb.Blueprint:
    views = [rrb.Spatial2DView(origin=f"cam/{cid}", name=cid)
             for cid in cam_ids]
    cameras = (rrb.Vertical(*views, name="Cameras") if views
               else rrb.TextDocumentView(origin="health/doc",
                                         name="No camera feed logged"))
    perception = rrb.Horizontal(
        cameras,
        rrb.TextDocumentView(origin="health/doc", name="Health"),
        column_shares=[2, 1],
        name="Perception",
    )
    floor = rrb.Spatial3DView(origin="world", name="Floor")
    return rrb.Blueprint(rrb.Tabs(perception, floor, active_tab=0),
                         rrb.TimePanel())


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="m3-viewer", description=__doc__)
    rr.script_add_args(parser)
    parser.add_argument("--run-dir", default="run",
                        help="run dir containing ingest.jsonl (+ snapshots/)")
    args = parser.parse_args(argv)

    run_dir = pathlib.Path(args.run_dir)
    if not (run_dir / LOG_NAME).exists():
        raise SystemExit(
            f"missing {run_dir / LOG_NAME} — run the adapter first:\n"
            f"  m3-adapter --emulate --run-dir {run_dir}")

    # Peek at the log to learn the camera ids for the blueprint (the views
    # must exist before the first frame lands).
    events, _, _ = health.read_ingest_log(run_dir / LOG_NAME)
    cam_ids = sorted({
        ev["payload"]["source_entity_id"]
        for ev in events
        if isinstance(ev.get("payload"), dict)
        and isinstance(ev["payload"].get("source_entity_id"), str)
    })

    bp = blueprint(cam_ids)
    rr.script_setup(args, APP_ID, default_blueprint=bp)
    if not (args.stdout or args.save or args.headless):
        rr.send_blueprint(bp)

    summary = replay(run_dir)
    print(f"[viewer] events={summary['events']} cameras={summary['cameras']} "
          f"torn={summary['torn_tail']} health={summary['health']}")
    rr.script_teardown(args)


if __name__ == "__main__":
    main()