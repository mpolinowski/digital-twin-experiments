"""Replay the ingestion log into Rerun (MISSION L3 + L4).

    m3-viewer --run-dir run                     # spawn the viewer
    m3-viewer --run-dir run --save run/view.rrd # record only

Surfaces, all derived only from the canonical ingestion log (nothing
fabricated — same discipline as the m1 viewer):

  * **Perception** — the H1 camera recipe. Each ``snapshot_captured`` is
    logged as an ``EncodedImage`` at ``cam/<cam_id>/image``; each YOLO
    detection frame as ``Boxes2D`` at ``cam/<cam_id>/detections`` — one
    shared ``shift`` timeline scrubs feed + boxes + floor + floor hits
    together (L4 gate). The 2D view's origin is the CAMERA ROOT so the
    image and the sibling boxes share one subtree (an image-path origin
    would silently drop the boxes). The wire carries **no correlation
    id** between a snapshot and a detection frame, so each is logged at
    its own record's timestamp — pairing them would be fabrication
    (deviation from the gate's "same timestamp" wording, logged in
    MISSION.md).
  * **Registration** (L4) — for calibrated cameras (``cameras.json``),
    every detection's bbox centre is back-projected onto the floor via
    ``registration.py`` and drawn as ``Points3D`` under
    ``world/cam/<cam_id>/floor_detections``, coloured by the zone it
    landed in (grey = off-pad). Same ``shift`` timeline as the feed.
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

from . import health, motion, registration, zones
from .motion import parse_ts

APP_ID = "milestone_3_app"
# The L4 gate's shared timeline: feed + boxes + floor + floor hits all
# scrub together (L3 used "feed" for boxes-only; L4 widens it).
SHIFT_TIMELINE = "shift"
LOG_NAME = "ingest.jsonl"

# Off-pad floor hits draw grey; in-pad hits draw their zone's colour.
OFF_PAD_RGB = (150, 155, 165)
# Pad Boxes3D span z ∈ [-PAD_HALF[2], +PAD_HALF[2]]; float floor hits
# just above the pad top so they are not buried inside the pads.
FLOOR_HIT_Z = zones.PAD_HALF[2] + 0.05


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
def _jpeg_is_renderable(path: pathlib.Path) -> bool:
    """True only if the JPEG carries a Start-of-Frame marker (its dimensions).

    The emulator's snapshot is a 22-byte decoder-contract stub (SOI + APP0 +
    EOI, no SOF): structurally valid and magic-checked by the adapter, but
    Rerun cannot extract an image size from it and renders a blank panel plus
    a decode error. A real camera JPEG always carries SOF0..SOF3.
    """
    try:
        data = path.read_bytes()
    except OSError:
        return False
    if data[:2] != b"\xff\xd8":
        return False
    i, n = 2, len(data)
    while i < n - 1:
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker == 0xFF:                       # fill byte — resync
            i += 1
            continue
        if marker in (0xC0, 0xC1, 0xC2, 0xC3):   # SOF0..SOF3 — frame header
            return True
        if marker == 0x01 or 0xD0 <= marker <= 0xD9:   # standalone, no length
            i += 2
            continue
        if i + 4 > n:
            break
        i += 2 + int.from_bytes(data[i + 2:i + 4], "big")   # skip segment
    return False


# Pale broadcast test card the viewer falls back to for snapshots the decoder
# cannot render. Resolved relative to the project root (assets/ sits there) so
# `uv run m3-viewer` finds it from any CWD; None when absent, in which case the
# stub is logged as-is (graceful degradation — no worse than before).
def _test_pattern_path() -> pathlib.Path | None:
    here = pathlib.Path(__file__).resolve()
    for base in (here.parents[2], pathlib.Path.cwd()):
        candidate = base / "assets" / "test_pattern.jpg"
        if candidate.exists():
            return candidate
    return None


def _log_snapshot(run_dir: pathlib.Path, cam_id: str, payload: dict) -> None:
    rel = payload.get("path")
    if not rel:
        return
    img_path = run_dir / rel
    if not img_path.exists():
        return  # artifact cited but absent (cleaned run dir) — skip, say nothing
    if not _jpeg_is_renderable(img_path):
        # Emulator stub (no SOF → no dimensions): Rerun would show a blank
        # panel + a decode error. Render the test pattern instead — the channel
        # is transmitting, there is just no content yet.
        pattern = _test_pattern_path()
        if pattern is not None:
            img_path = pattern
    media = "image/jpeg" if payload.get("format", "jpeg") == "jpeg" else \
        f"image/{payload.get('format', 'jpeg')}"
    try:
        rr.log(f"cam/{cam_id}/image",
               rr.EncodedImage(path=str(img_path), media_type=media))
    except Exception as exc:  # a stub fixture the logger refuses must not
        print(f"[viewer] snapshot {rel} not logged: {exc}",  # kill the replay
              file=sys.stderr, flush=True)


def _real_detections(payload: dict) -> list[dict]:
    """The wire's "none" slots are padding, not sightings (L2 contract:
    the log preserves them; the read side interprets them — same split
    as ``perception.py``). Zero-area pad boxes would clutter the overlay
    and back-project to a fake floor hit at pixel (0, 0)."""
    return [d for d in (payload.get("detections") or [])
            if d.get("class") != "none"]


def _log_detections(cam_id: str, payload: dict) -> None:
    dets = _real_detections(payload)
    if not dets:
        return  # alarm-only / all-pad frame — nothing to draw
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


def _log_floor_detections(cam_id: str, payload: dict,
                          model: registration.CameraModel) -> int:
    """Registration surface (L4): bbox centres → floor points.

    Each detection's centre is back-projected through the calibration
    (``registration.localize_detection``) and drawn on the floor,
    coloured by the zone it landed in — grey when off-pad (the honest
    answer) or when the ray never meets the floor within bounds.
    Returns the number of detections drawn.
    """
    dets = _real_detections(payload)
    positions, colors, labels = [], [], []
    for det in dets:
        hit = registration.localize_detection(model, det)
        floor = hit["floor"]
        label = str(det.get("class", "?"))
        if floor is None:
            continue  # ray misses the floor in bounds — no floor claim
        positions.append([floor["x"], floor["y"], FLOOR_HIT_Z])
        zone = floor["zone"]
        if zone is None:
            colors.append(OFF_PAD_RGB)
            label += " (off-pad)"
        else:
            colors.append(zones.ZONES[zone][2])
            label += f" @{zone}"
        labels.append(label)
    if not positions:
        return 0
    rr.log(
        f"world/cam/{cam_id}/floor_detections",
        rr.Points3D(
            positions=np.array(positions, dtype=np.float32),
            colors=np.array(colors, dtype=np.uint8),
            labels=labels,
            radii=rr.Radius.ui_points(5.0),
            show_labels=True,
        ),
    )
    return len(positions)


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
def _load_cameras() -> dict[str, registration.CameraModel]:
    """Calibrations for the registration surface; empty when none exist.

    A missing cameras.json is survivable (the viewer degrades to boxes +
    image only); a MALFORMED one is not — fail closed, a bad calibration
    silently mis-lands every detection on the floor.
    """
    try:
        return registration.load_cameras()
    except FileNotFoundError:
        print("[viewer] no cameras.json — registration surface off",
              file=sys.stderr, flush=True)
        return {}


def replay(run_dir: pathlib.Path) -> dict:
    events, torn, corrupt = health.read_ingest_log(run_dir / LOG_NAME)

    log_floor()
    cameras = _load_cameras()

    cams: dict[str, int] = {}
    floor_hits = 0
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
            rr.set_time(SHIFT_TIMELINE, timestamp=t)
            ep = health._epoch(at)
            if ep is not None and (last_epoch is None or ep > last_epoch):
                last_epoch = ep

        etype = ev.get("type")
        if etype == "snapshot_captured":
            _log_snapshot(run_dir, cam_id, payload)
            cams.setdefault(cam_id, 0)
        elif etype == "detection_observed" and payload.get("detections"):
            _log_detections(cam_id, payload)
            model = cameras.get(cam_id)
            if model is not None:
                floor_hits += _log_floor_detections(cam_id, payload, model)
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
        "calibrated": sum(1 for c in cams if c in cameras),
        "floor_hits": floor_hits,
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
          f"calibrated={summary['calibrated']} floor_hits={summary['floor_hits']} "
          f"torn={summary['torn_tail']} health={summary['health']}")
    rr.script_teardown(args)


if __name__ == "__main__":
    main()