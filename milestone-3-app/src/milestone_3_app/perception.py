"""Perception doc — the read side of P1′ (MISSION L4).

    m3-perception --run-dir run                 # doc on stdout
    m3-perception --run-dir run --cameras c.json

Same discipline as ``health.py``: ``perception_doc(events, cameras,
reid)`` is a **pure function** — same inputs, same doc, no clock, no
accumulated state, no I/O inside. The adapter holds no buffered state
(L2: one canonical event per wire message), so everything this doc
knows is **correlated at read time**:

- **Episodes** — fire → clear pairs per source (the mapping.json note:
  "one class, the episode pair correlates at read time"). Everything
  that arrives between fire and clear belongs to the episode: trigger/
  object bitmasks, YOLO frames, snapshots.
- **Provenance** — every detection carries camera_id, ts, confidence,
  the frame ref (the ``event_id`` of the ``detection_observed`` record
  it came from) and ``method`` (emulator|camera — stamped by the
  adapter at ingest; records from before the stamp exist report
  ``unattributed``, honestly, never guessed).
- **Pads are not sightings** — the wire's 8-slot YOLO array uses
  ``class "none"`` as padding (L2 contract: the canonical log preserves
  every slot, evidence stays raw). The read side separates them: a
  ``"none"`` slot is a pad, counted per frame as ``pad_slots``, never
  a detection. Nothing is lost — the log still carries it; the doc
  interprets it.
- **Failure naming** — the planted perception failures, each caught and
  named from the log alone (m1's "injection passes gates, watchdog
  catches" discipline, extended to perception):

  - ``occlusion_gap``    — the alarm fired but no detection frame ever
    arrived: the camera was blind for the episode. Fire without
    evidence is named, never smoothed over.
  - ``double_count``     — the same detection frame reported twice
    with nothing moving in between: the overlapping-camera signature.
  - ``stale_detection``  — the same frame reported again *after* the
    episode moved on (a trigger/object mask changed between the two
    arrivals): the unit moved, the camera kept reporting the old
    frame.

- **Floor registration** — when the camera is calibrated
  (``registration.py`` + ``cameras.json``), every detection's bbox
  centre is back-projected onto the floor plane and reported with its
  zone (``None`` zone = off-pad, which is an honest answer, not an
  error). Uncalibrated cameras get ``floor: null`` — no invented
  geometry.

Identity convention (``vision-pipeline.md``): barcode/QR/RFID stays
**primary**; vision re-ID is the **fallback** and is flagged
``meta.source: "vision"``. m3 has no barcode seam yet, so wire
detections carry ``meta.source: "wire"``; the ``reid`` seam (a
detection → unit_id callable) is what a vision re-ID would plug into,
and the flag is honored and tested — the convention exists before the
fallback does, so nothing has to be retro-fitted when it arrives.

The doc is **printed, never written** to the ingestion log — derived
documents belong to the reader (same discipline as L3's health doc:
``health.jsonl`` is never written).

Exit codes: 0 = no named failures and the log is clean; 1 = a failure
is named, or the log is torn/corrupt (the evidence may be incomplete —
an honest reader says so).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import health, registration

# Provenance: how a detection's record arrived (adapter-stamped at
# ingest; "unattributed" is the honest fallback for pre-L4 records).
METHOD_EMULATOR = "emulator"
METHOD_CAMERA = "camera"
METHOD_UNATTRIBUTED = "unattributed"

# The planted failures this reader names (MISSION L4 gate).
FAILURE_OCCLUSION_GAP = "occlusion_gap"
FAILURE_DOUBLE_COUNT = "double_count"
FAILURE_STALE_DETECTION = "stale_detection"

CONVENTIONS = {
    "identity": ("barcode/QR/RFID is primary; vision re-ID is fallback, "
                 "flagged meta.source='vision'; direct camera-array "
                 "detections carry meta.source='wire'"),
    "method": ("'emulator' = seeded emulator source, 'camera' = real "
               "camera, 'unattributed' = record predates the adapter's "
               "method stamp — never guessed"),
    "episodes": ("fire→clear correlation happens at read time; the "
                 "adapter holds no buffered state (mapping.json note)"),
    "floor": ("bbox centre back-projected through cameras.json "
              "calibration; zone null = off-pad; floor null = uncalibrated "
              "camera or no floor intersection within bounds"),
}


# --- episode correlation --------------------------------------------------------
def _det_key(det: dict) -> tuple:
    """The exact fingerprint of one detection — for duplicate naming."""
    return (det.get("class"), det.get("confidence"),
            det.get("x"), det.get("y"), det.get("w"), det.get("h"))


def _collect(events: list[dict]) -> tuple[dict[str, dict], list[str]]:
    """Group detection/snapshot records into per-source episodes.

    Pure scan of the record list, in log order. Anomalies (a clear
    without a fire, evidence without an episode, a re-fire while an
    episode is open) are collected, never dropped: the doc reports what
    the log actually says, even when it says something odd.
    """
    sources: dict[str, dict] = {}
    order: list[str] = []
    pos = 0  # stream position, for "what arrived between what"
    for record in events:
        etype = record.get("type")
        if etype not in ("detection_observed", "snapshot_captured"):
            continue
        payload = record.get("payload")
        if not isinstance(payload, dict):
            continue
        sid = payload.get("source_entity_id")
        if not isinstance(sid, str) or not sid:
            continue
        if sid not in sources:
            sources[sid] = {"episodes": [], "open": None, "anomalies": []}
            order.append(sid)
        src = sources[sid]
        at = record.get("at")
        eid = record.get("event_id")
        pos += 1

        if etype == "snapshot_captured":
            if src["open"] is not None:
                src["open"]["snapshots"].append(
                    {"event_id": eid, "at": at, "pos": pos,
                     "sha256": payload.get("sha256"),
                     "bytes": payload.get("bytes"),
                     "path": payload.get("path")})
            else:
                src["anomalies"].append(
                    {"kind": "snapshot_outside_episode", "event_id": eid,
                     "at": at})
            continue

        # detection_observed
        if "alarm_state" in payload:
            if payload["alarm_state"] == "fire":
                if src["open"] is not None:
                    src["anomalies"].append(
                        {"kind": "refired_while_open", "event_id": eid,
                         "at": at})
                else:
                    src["open"] = {
                        "episode": len(src["episodes"]) + 1,
                        "fire_event_id": eid, "fire_at": at,
                        "clear_event_id": None, "clear_at": None,
                        "state": "open",
                        "frames": [], "bitmasks": [], "snapshots": []}
            else:  # clear
                if src["open"] is None:
                    src["anomalies"].append(
                        {"kind": "clear_without_fire", "event_id": eid,
                         "at": at})
                else:
                    ep = src["open"]
                    ep["clear_event_id"] = eid
                    ep["clear_at"] = at
                    ep["state"] = "closed"
                    src["episodes"].append(ep)
                    src["open"] = None
            continue

        ep = src["open"]
        if ep is None:
            src["anomalies"].append(
                {"kind": "evidence_without_episode", "event_id": eid,
                 "at": at})
            continue
        if "detections" in payload:
            dets = payload.get("detections") or []
            # The wire's "none" slots are padding, not sightings (L2
            # contract: the log preserves them; the read side
            # interprets them — see module docstring).
            real = [d for d in dets if d.get("class") != "none"]
            ep["frames"].append(
                {"event_id": eid, "at": at, "pos": pos,
                 "method": payload.get("method", METHOD_UNATTRIBUTED),
                 "malformed_slots": payload.get("malformed_slots", 0),
                 "pad_slots": len(dets) - len(real),
                 "detections": real})
        elif "trigger_flags" in payload:
            ep["bitmasks"].append(
                {"kind": "trigger", "event_id": eid, "at": at, "pos": pos,
                 "flags": payload.get("trigger_flags"),
                 "val": payload.get("trigger_val"),
                 "unknown_bits": payload.get("unknown_trigger_bits", 0)})
        elif "object_flags" in payload:
            ep["bitmasks"].append(
                {"kind": "object", "event_id": eid, "at": at, "pos": pos,
                 "flags": payload.get("object_flags"),
                 "val": payload.get("object_val"),
                 "unknown_bits": payload.get("unknown_object_bits", 0)})
    return sources, order


# --- failure naming (derived from the log alone) --------------------------------
def _moved_between(ep: dict, first: dict, repeat: dict) -> dict | None:
    """Did the episode move on between the two arrivals of one frame?

    Evidence of movement: a trigger/object mask that arrived strictly
    between the two frames whose value was not seen before the first
    arrival. Heartbeats and snapshots do not count — keepalives and
    stills are not the unit moving. Returns the evidence, or None.
    """
    prior_vals = {b["val"] for b in ep["bitmasks"] if b["pos"] < first["pos"]}
    for b in ep["bitmasks"]:
        if first["pos"] < b["pos"] < repeat["pos"] and b["val"] not in prior_vals:
            return {"event_id": b["event_id"], "at": b["at"],
                    "kind": b["kind"], "val": b["val"],
                    "prior_vals": sorted(prior_vals, key=repr)}
    return None


def _name_failures(sid: str, episodes: list[dict]) -> list[dict]:
    failures: list[dict] = []
    for ep in episodes:
        frames = [f for f in ep["frames"] if f["detections"]]
        if not frames:
            failures.append({
                "name": FAILURE_OCCLUSION_GAP,
                "source": sid,
                "episode": ep["episode"],
                "detail": ("alarm fired but no detection frame carried a "
                           "detection — the camera was blind for the "
                           "episode"),
                "evidence": {
                    "fire_event_id": ep["fire_event_id"],
                    "fire_at": ep["fire_at"],
                    "clear_event_id": ep["clear_event_id"],
                    "bitmask_events": [b["event_id"] for b in ep["bitmasks"]],
                    "detection_frames": len(frames),
                    "frames_received": len(ep["frames"]),
                    "snapshots": len(ep["snapshots"]),
                },
            })
            continue
        seen: dict[tuple, dict] = {}
        for f in frames:
            key = tuple(_det_key(d) for d in f["detections"])
            if key not in seen:
                seen[key] = f
                continue
            first = seen[key]
            moved = _moved_between(ep, first, f)
            if moved is None:
                name = FAILURE_DOUBLE_COUNT
                detail = ("the same detection frame arrived twice with "
                          "nothing moving in between — the overlapping-"
                          "camera signature")
            else:
                name = FAILURE_STALE_DETECTION
                detail = ("the same detection frame arrived again after "
                          "the episode moved on (a mask changed between "
                          "the arrivals) — the unit moved; the camera "
                          "kept reporting the old frame")
            failures.append({
                "name": name,
                "source": sid,
                "episode": ep["episode"],
                "detail": detail,
                "evidence": {
                    "first_event_id": first["event_id"],
                    "first_at": first["at"],
                    "repeat_event_id": f["event_id"],
                    "repeat_at": f["at"],
                    "moved_evidence": moved,
                },
            })
    return failures


# --- the doc ---------------------------------------------------------------------
def perception_doc(events: list[dict],
                   cameras: dict[str, registration.CameraModel] | None = None,
                   reid=None) -> dict:
    """Derive the perception doc. Pure: no clock, no state, no I/O.

    ``cameras`` maps cam_id → ``registration.CameraModel`` (floor
    registration per detection; None = no calibration anywhere).
    ``reid`` is the identity seam: a callable detection → unit_id (or
    None). When it assigns an id, the detection is flagged
    ``meta.source: "vision"`` — the fallback flag the convention
    demands (vision-pipeline.md); without it, detections carry
    ``meta.source: "wire"``.
    """
    sources, order = _collect(events)
    doc_sources: dict[str, dict] = {}
    all_failures: list[dict] = []

    for sid in order:
        src = sources[sid]
        model = (cameras or {}).get(sid)

        # An episode still open at the end of the log stays open — the
        # doc does not close what the log never closed.
        episodes = src["episodes"] + ([src["open"]] if src["open"] else [])

        failures = _name_failures(sid, episodes)
        all_failures.extend(failures)

        episode_docs = []
        n_frames = n_dets = n_snaps = 0
        for ep in episodes:
            frame_docs = []
            for f in ep["frames"]:
                det_docs = []
                for det in f["detections"]:
                    entry = {
                        "class": det.get("class"),
                        "confidence": det.get("confidence"),
                        "bbox": [det.get("x"), det.get("y"),
                                 det.get("w"), det.get("h")],
                        "camera_id": sid,
                        "ts": f["at"],
                        "frame_ref": f["event_id"],
                        "method": f["method"],
                        "meta": {"source": "wire"},
                        "floor": None,
                    }
                    if reid is not None:
                        unit_id = reid(det)
                        if unit_id:
                            entry["unit_id"] = unit_id
                            entry["meta"] = {"source": "vision",
                                             "reid": True}
                    if model is not None:
                        entry["floor"] = registration.localize_detection(
                            model, det)["floor"]
                    det_docs.append(entry)
                n_dets += len(det_docs)
                frame_docs.append({"event_id": f["event_id"], "at": f["at"],
                                   "method": f["method"],
                                   "malformed_slots": f["malformed_slots"],
                                   "pad_slots": f["pad_slots"],
                                   "detections": det_docs})
            n_frames += len(ep["frames"])
            n_snaps += len(ep["snapshots"])
            episode_docs.append({
                "episode": ep["episode"],
                "state": ep["state"],
                "fire_event_id": ep["fire_event_id"],
                "fire_at": ep["fire_at"],
                "clear_event_id": ep["clear_event_id"],
                "clear_at": ep["clear_at"],
                "bitmasks": [{"event_id": b["event_id"], "at": b["at"],
                              "kind": b["kind"], "flags": b["flags"],
                              "val": b["val"], "unknown_bits": b["unknown_bits"]}
                             for b in ep["bitmasks"]],
                "snapshots": [{"event_id": s["event_id"], "at": s["at"],
                               "sha256": s["sha256"], "bytes": s["bytes"],
                               "path": s["path"]}
                              for s in ep["snapshots"]],
                "frames": frame_docs,
            })

        doc_sources[sid] = {
            "calibrated": model is not None,
            "episodes": episode_docs,
            "failures": failures,
            "anomalies": src["anomalies"],
            "counts": {"episodes": len(episodes), "frames": n_frames,
                       "detections": n_dets, "snapshots": n_snaps,
                       "open": 1 if src["open"] else 0},
        }

    return {
        "conventions": CONVENTIONS,
        "sources": doc_sources,
        "failures": all_failures,
    }


# --- CLI --------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="m3-perception",
        description="Derived perception doc for the ingestion log "
                    "(pure reader): episodes, provenance, and the named "
                    "perception failures. Printed, never written.")
    parser.add_argument("--run-dir", default="run",
                        help="run directory holding ingest.jsonl "
                             "(default: run)")
    parser.add_argument("--cameras", default=None,
                        help="calibration file (default: package "
                             "cameras.json when present)")
    args = parser.parse_args(argv)

    log_path = Path(args.run_dir) / health.LOG_NAME
    events, torn_tail, corrupt_lines = health.read_ingest_log(log_path)

    cameras = None
    cam_path = (Path(args.cameras) if args.cameras
                else registration.CAMERAS_PATH)
    if cam_path.exists():
        cameras = registration.load_cameras(cam_path)

    doc = perception_doc(events, cameras=cameras)
    doc["log"] = str(log_path)
    doc["torn_tail"] = torn_tail
    doc["corrupt_lines"] = corrupt_lines
    json.dump(doc, sys.stdout, indent=2, sort_keys=False)
    print()

    if doc["failures"] or torn_tail or corrupt_lines:
        return 1  # named failures (caught and named) or dirty evidence
    return 0


if __name__ == "__main__":
    sys.exit(main())