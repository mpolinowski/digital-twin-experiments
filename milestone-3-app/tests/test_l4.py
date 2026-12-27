"""L4 — perception provenance, registration, and the planted failures.

Discipline (same as L2/L3): no network, no MQTT, no mocks. Every test
drives the REAL ``IngestPipeline`` (emulator or synthetic wire frames)
against a temp log, and the read side (``perception_doc``) is the pure
function of the events it reads back. The registration acceptance gate
(vision-pipeline.md: reprojection < ~5 px; 10 detections land on the
right floor zones) is proved against the real ``cameras.json``, through
the whole wire→log→doc path, not against a private copy of the math.

The planted perception failures are caught AND named per run — each
scenario gets its own run, its own doc, and the doc says which failure
it saw (m1's "injection passes gates, watchdog catches", extended to
perception).
"""
from __future__ import annotations

import dataclasses
import json
import pathlib

import numpy as np
import pytest
import rerun as rr

from milestone_3_app import (
    health,
    perception,
    registry,
    registration,
    viewer,
    zones,
)
from milestone_3_app.adapter import (
    METHOD_CAMERA,
    METHOD_EMULATOR,
    IngestPipeline,
)
from milestone_3_app.emulator import CameraEmulator

MQTT_ID = "224"
SID = "CAM-224"

# A minimal valid YOLO wire frame (one detection, no padding).
_ONE_SLOT = [{"class": "person", "confidence": 0.8,
              "x": 10, "y": 10, "w": 40, "h": 40}]


# --- helpers ------------------------------------------------------------------
def _ingest(tmp_path, scenario: str, method: str | None = METHOD_EMULATOR):
    """Run one emulator scenario through the REAL pipeline → events."""
    emu = CameraEmulator(seed=42, scenario=scenario)
    pipe = IngestPipeline(tmp_path / "run", emu.mqtt_id, method=method)
    for topic, payload in emu.messages():
        pipe.ingest(topic, payload)
    events, torn, corrupt = health.read_ingest_log(pipe.log_path)
    assert not torn and not corrupt
    return events


def _wire_frame(detections: list[dict]) -> tuple[str, str]:
    """The objects topic carrying one YOLO array frame, wire-exact."""
    return (f"cameras/{MQTT_ID}/status/alarm/triggered/objects",
            json.dumps({"val": json.dumps(detections)}))


def _ground_truth_points() -> list[tuple[float, float]]:
    """10 known floor points: every zone centre + 3 jittered pad points.

    Zone centres first (the 7 zones), then one point 0.3 m off-centre in
    dock/canning/ship — inside every pad, so each has a ground-truth
    zone by construction.
    """
    pts = [(x, y) for x, y, _ in zones.ZONES.values()]
    for zone_id in ("dock", "canning", "ship"):
        zx, zy, _ = zones.ZONES[zone_id]
        pts.append((zx + 0.3, zy - 0.3))
    assert len(pts) == 10
    return pts


def _ground_truth_run(tmp_path) -> "pathlib.Path":
    """A run dir whose log carries 10 detections whose bbox centres ARE
    the forward-projections of known floor points — the registration
    acceptance geometry, written through the REAL pipeline (registry-
    validated, canonical log), not pasted into a doc."""
    model = registration.load_cameras()[SID]
    pipe = IngestPipeline(tmp_path / "run", MQTT_ID, method=METHOD_EMULATOR)
    pipe.ingest(f"cameras/{MQTT_ID}/status/alarm/triggered",
                json.dumps({"val": "1"}))          # fire
    dets = []
    for x, y in _ground_truth_points():
        uv = registration.project_floor(model, (x, y))
        assert uv is not None, "ground-truth point must project in-frame"
        dets.append({"class": "person", "confidence": 0.9,
                     "x": max(0, int(round(uv[0])) - 15),
                     "y": max(0, int(round(uv[1])) - 10),
                     "w": 30, "h": 20})
    pipe.ingest(*_wire_frame(dets))
    pipe.ingest(f"cameras/{MQTT_ID}/status/alarm/triggered",
                json.dumps({"val": "0"}))          # clear
    return tmp_path / "run"


def _doc_detections(doc) -> list[dict]:
    entries = []
    for src in doc["sources"].values():
        for ep in src["episodes"]:
            for fr in ep["frames"]:
                entries.extend(fr["detections"])
    return entries


def _replay_with_capture(monkeypatch, run_dir):
    """Replay with rr.log/rr.set_time captured (m1's viewer-test
    pattern: no recording stream, no viewer, real replay()).

    Returns (calls, timelines): (entity_path, args) pairs and every
    timeline name set_time was called with.
    """
    calls: list[tuple[str, tuple]] = []
    timelines: list[str] = []
    monkeypatch.setattr(rr, "set_time",
                        lambda timeline, *a, **k: timelines.append(timeline))
    monkeypatch.setattr(
        rr, "log", lambda path, *a, **k: calls.append((path, a))
    )
    summary = viewer.replay(run_dir)
    return calls, timelines, summary


# --- registration: the acceptance gate, as numbers -----------------------------
def test_reprojection_error_under_5px_on_standard_test_points():
    # GIVEN the shipped calibration (cameras.json):
    model = registration.load_cameras()[SID]

    # WHEN the standard test points (zone centres + pad corners)
    # round-trip project → back-project → reproject:
    report = registration.reprojection_error(
        model, registration.standard_test_points())

    # THEN the gate metric holds, every point resolved, and the floor
    # round-trip is exact (zero distortion → machine precision):
    assert report["resolved"] == report["points"]
    assert report["max_px"] < 5.0
    assert report["max_floor_err_m"] < 1e-6


def test_reprojection_under_5px_with_nonzero_distortion():
    # GIVEN a warped calibration (the module's distortion path is live,
    # not dead code — CAM-224's synthetic lens is zero-distortion):
    model = registration.load_cameras()[SID]
    warped = dataclasses.replace(
        model, distortion=(-0.15, 0.05, 0.001, -0.001, 0.0))

    # WHEN the zone centres round-trip through the distorted model:
    centers = [(x, y, 0.0) for x, y, _ in zones.ZONES.values()]
    report = registration.reprojection_error(warped, centers)

    # THEN the fixed-point undistortion still reprojects well under the
    # gate, and every point resolved (the rays still meet the floor):
    assert report["resolved"] == report["points"]
    assert report["max_px"] < 5.0

    # AND the warp actually did something — the distorted projection
    # moves the pixels (a dead distortion path would reproject at
    # exactly the zero-distortion positions):
    clean = registration.load_cameras()[SID]
    uv_clean = registration.project_point(clean, centers[0])
    uv_warped = registration.project_point(warped, centers[0])
    assert uv_clean is not None and uv_warped is not None
    shift = np.hypot(uv_clean[0] - uv_warped[0], uv_clean[1] - uv_warped[1])
    assert shift > 1.0


def test_homography_matches_the_full_model_on_the_floor_plane():
    # The cheap floor→image path (H = K [r1 r2 t]) must agree with the
    # full pinhole model everywhere on z=0 — the two paths are one
    # geometry, and the doc claims they are.
    model = registration.load_cameras()[SID]
    H = registration.homography(model)
    for P in registration.standard_test_points():
        uv = registration.project_point(model, P)
        assert uv is not None
        xy1 = np.array([P[0], P[1], 1.0])
        uv_h = H @ xy1
        uv_h = uv_h[:2] / uv_h[2]
        assert np.allclose(uv, uv_h, atol=1e-9)


def test_horizon_rays_get_none_not_a_fabricated_floor_hit():
    # CAM-224's whole image sees the floor (the horizon, v≈-174, is
    # above the top edge) — but a ray near the horizon intersects the
    # plane beyond the 200 m bound: the honest answer is None, never a
    # dressed-up position tens of metres of noise away.
    model = registration.load_cameras()[SID]
    assert registration.image_to_floor(model, (320.0, -173.0)) is None
    # ... and an in-image pixel does resolve (the guard is not a rubber
    # stamp that rejects everything):
    assert registration.image_to_floor(model, (320.0, 240.0)) is not None


# --- registration: fail-closed calibration validation ---------------------------
@pytest.mark.parametrize("mutate", [
    pytest.param(lambda e: e.update(frame="camera_link"), id="unknown_frame"),
    pytest.param(lambda e: e.update(distortion=[0.1, 0.0, 0.0, 0.0]),
                 id="four_distortion_coeffs"),
    pytest.param(lambda e: e.update(t=[1.0, 2.0]), id="bad_t_shape"),
    pytest.param(lambda e: e.update(R=[[1, 0, 0], [0, -1, 0], [0, 0, 1]]),
                 id="reflection_not_rotation"),
    pytest.param(lambda e: e.update(image_size=[640]), id="bad_image_size"),
])
def test_calibration_refuses_bad_entries(tmp_path, mutate):
    data = json.loads(registration.CAMERAS_PATH.read_text())
    mutate(data["cameras"][0])
    path = tmp_path / "cameras.json"
    path.write_text(json.dumps(data))
    with pytest.raises(registration.CalibrationError):
        registration.load_cameras(path)


def test_zero_focal_is_refused(tmp_path):
    data = json.loads(registration.CAMERAS_PATH.read_text())
    data["cameras"][0]["K"][0][0] = 0.0
    path = tmp_path / "cameras.json"
    path.write_text(json.dumps(data))
    with pytest.raises(registration.CalibrationError):
        registration.load_cameras(path)


def test_duplicate_cam_id_is_refused(tmp_path):
    data = json.loads(registration.CAMERAS_PATH.read_text())
    data["cameras"].append(dict(data["cameras"][0]))
    path = tmp_path / "cameras.json"
    path.write_text(json.dumps(data))
    with pytest.raises(registration.CalibrationError):
        registration.load_cameras(path)


# --- registration: the 10-detection zone gate, through the whole read path ------
def test_ten_ground_truth_detections_land_on_the_right_zones():
    # GIVEN the shipped calibration:
    model = registration.load_cameras()[SID]

    # WHEN the 10 ground-truth floor points are forward-projected into
    # detections and back-projected (the gate's acceptance geometry):
    results = [registration.localize_detection(
        model,
        {"class": "person", "confidence": 0.9,
         "x": max(0, int(round(registration.project_floor(model, p)[0])) - 15),
         "y": max(0, int(round(registration.project_floor(model, p)[1])) - 10),
         "w": 30, "h": 20})
        for p in _ground_truth_points()]

    # THEN every detection lands on its ground-truth zone:
    expected = [registration.zone_at(x, y) for x, y in _ground_truth_points()]
    assert all(z is not None for z in expected)
    assert len(results) == 10
    for res, zone_id in zip(results, expected):
        assert res["floor"] is not None
        assert res["floor"]["zone"] == zone_id


def test_ten_detections_land_on_the_right_zones_through_wire_log_doc(tmp_path):
    # GIVEN a run whose log carries 10 detections projected from known
    # floor points, written through the REAL pipeline:
    run_dir = _ground_truth_run(tmp_path)
    events, torn, corrupt = health.read_ingest_log(run_dir / "ingest.jsonl")
    assert not torn and not corrupt

    # WHEN the pure read side derives the doc with the real calibration:
    doc = perception.perception_doc(events,
                                    cameras=registration.load_cameras())

    # THEN all 10 detections carry floor registration on the right zones:
    entries = _doc_detections(doc)
    assert len(entries) == 10
    expected = [registration.zone_at(x, y) for x, y in _ground_truth_points()]
    assert all(z is not None for z in expected)
    for det, zone_id in zip(entries, expected):
        assert det["floor"] is not None
        assert det["floor"]["zone"] == zone_id


# --- perception: provenance ------------------------------------------------------
def test_detection_carries_full_provenance(tmp_path):
    # GIVEN a nominal run through the REAL pipeline (method stamped):
    events = _ingest(tmp_path, "nominal")
    doc = perception.perception_doc(events)

    # WHEN the doc's detections are inspected:
    entries = _doc_detections(doc)
    assert entries

    # THEN every detection carries camera_id, ts, confidence, a frame
    # ref that resolves to a real wire record, and the ingest method —
    # provenance, not a guess (MISSION L4 gate):
    records = {e["event_id"]: e for e in events}
    for det in entries:
        assert det["camera_id"] == SID
        assert det["confidence"] > 0.0
        assert det["bbox"][2] > 0 and det["bbox"][3] > 0
        rec = records[det["frame_ref"]]
        assert rec["type"] == "detection_observed"
        assert det["ts"] == rec["at"]                 # frame ref resolves
        assert det["method"] == METHOD_EMULATOR
        assert det["meta"]["source"] == "wire"        # no reid seam here
        assert isinstance(rec["payload"].get("seq"), int)  # wire record


def test_method_stamp_is_ingest_time_camera_mode(tmp_path):
    # The pipeline knows its own mode; the log carries it:
    events = _ingest(tmp_path, "nominal", method=METHOD_CAMERA)
    doc = perception.perception_doc(events)
    entries = _doc_detections(doc)
    assert entries
    assert all(det["method"] == METHOD_CAMERA for det in entries)


def test_unstamped_records_report_unattributed_never_a_guess(tmp_path):
    # A pre-L4 pipeline (no method stamp) — the doc must say
    # "unattributed", not quietly claim "camera" or "emulator":
    emu = CameraEmulator(seed=42, scenario="nominal")
    pipe = IngestPipeline(tmp_path / "run", emu.mqtt_id)  # no method=
    for topic, payload in emu.messages():
        pipe.ingest(topic, payload)
    events, _, _ = health.read_ingest_log(pipe.log_path)
    doc = perception.perception_doc(events)
    entries = _doc_detections(doc)
    assert entries
    assert all(det["method"] == perception.METHOD_UNATTRIBUTED
               for det in entries)


def test_reid_seam_flags_the_vision_fallback(tmp_path):
    # GIVEN a nominal run and an identity seam (detection → unit id):
    events = _ingest(tmp_path, "nominal")

    # WHEN the seam assigns ids:
    doc = perception.perception_doc(events, reid=lambda det: "PIN-042")

    # THEN every detection is flagged as the vision fallback — the
    # convention (vision-pipeline.md: barcode primary, vision re-ID
    # fallback flagged meta.source "vision") is honored before the
    # fallback exists, so nothing gets retro-fitted later:
    entries = _doc_detections(doc)
    assert entries
    for det in entries:
        assert det["unit_id"] == "PIN-042"
        assert det["meta"] == {"source": "vision", "reid": True}


def test_none_pads_are_accounted_never_sighted(tmp_path):
    # GIVEN a nominal run: the wire's 8-slot frames carry "none" pads,
    # and the L2 contract preserves every slot in the canonical log:
    events = _ingest(tmp_path, "nominal")
    raw_frames = [e["payload"]["detections"] for e in events
                  if isinstance(e.get("payload"), dict)
                  and "detections" in e["payload"]]
    assert raw_frames
    assert any(d.get("class") == "none" for f in raw_frames for d in f)

    # WHEN the read side derives the doc:
    doc = perception.perception_doc(events)

    # THEN the pads are counted per frame as pad_slots, never as
    # detections — the log keeps the raw evidence, the doc interprets:
    frames = [fr for ep in doc["sources"][SID]["episodes"]
              for fr in ep["frames"]]
    assert frames
    for raw, framed in zip(raw_frames, frames):
        pads_in_raw = sum(1 for d in raw if d.get("class") == "none")
        assert framed["pad_slots"] == pads_in_raw
        assert all(d["class"] != "none" for d in framed["detections"])
        assert len(framed["detections"]) == len(raw) - pads_in_raw


# --- perception: episode correlation (read time, adapter holds no state) ---------
def test_episode_correlates_fire_to_clear_at_read_time(tmp_path):
    # GIVEN a nominal run (fire ... bitmasks + 2 frames + snapshot ... clear):
    events = _ingest(tmp_path, "nominal")

    # WHEN the doc correlates episodes at read time:
    doc = perception.perception_doc(events)
    src = doc["sources"][SID]

    # THEN one closed episode, with everything that arrived between
    # fire and clear attributed to it (mapping.json's note):
    assert src["counts"]["episodes"] == 1
    assert src["counts"]["open"] == 0
    ep = src["episodes"][0]
    assert ep["state"] == "closed"
    assert ep["fire_event_id"] and ep["clear_event_id"]
    assert [b["kind"] for b in ep["bitmasks"]] == ["trigger", "object"]
    assert len(ep["snapshots"]) == 1
    assert len(ep["frames"]) == 2


def test_episode_that_never_clears_stays_open(tmp_path):
    # GIVEN fire + evidence but no clear (the log ends mid-episode):
    pipe = IngestPipeline(tmp_path / "run", MQTT_ID, method=METHOD_EMULATOR)
    pipe.ingest(f"cameras/{MQTT_ID}/status/alarm/triggered",
                json.dumps({"val": "1"}))
    pipe.ingest(*_wire_frame(_ONE_SLOT))
    events, _, _ = health.read_ingest_log(pipe.log_path)

    # WHEN the doc derives:
    doc = perception.perception_doc(events)

    # THEN the episode stays open — the doc does not close what the log
    # never closed:
    src = doc["sources"][SID]
    assert src["counts"]["episodes"] == 1
    assert src["counts"]["open"] == 1
    assert src["episodes"][0]["state"] == "open"
    assert src["episodes"][0]["clear_event_id"] is None


def test_clear_without_fire_is_an_anomaly_not_an_episode(tmp_path):
    # GIVEN a clear with no fire before it (the log says something odd):
    pipe = IngestPipeline(tmp_path / "run", MQTT_ID, method=METHOD_EMULATOR)
    pipe.ingest(f"cameras/{MQTT_ID}/status/alarm/triggered",
                json.dumps({"val": "0"}))
    events, _, _ = health.read_ingest_log(pipe.log_path)

    # WHEN the doc derives:
    doc = perception.perception_doc(events)

    # THEN the anomaly is reported, never smoothed into an episode:
    src = doc["sources"][SID]
    assert src["counts"]["episodes"] == 0
    assert [a["kind"] for a in src["anomalies"]] == ["clear_without_fire"]


# --- perception: the planted failures, each caught AND named per run -------------
@pytest.mark.parametrize("scenario,exit_code,names", [
    ("nominal", 0, []),
    ("occlusion", 1, [perception.FAILURE_OCCLUSION_GAP]),
    ("double", 1, [perception.FAILURE_DOUBLE_COUNT]),
    ("stale", 1, [perception.FAILURE_STALE_DETECTION]),
])
def test_planted_failure_caught_and_named_per_run(tmp_path, capsys,
                                                  scenario, exit_code, names):
    # GIVEN one scenario run through the REAL pipeline:
    _ingest(tmp_path, scenario)

    # WHEN the perception CLI reads it:
    code = perception.main(["--run-dir", str(tmp_path / "run")])
    doc = json.loads(capsys.readouterr().out)

    # THEN the run's exit code and the named failures match exactly —
    # the twin says WHICH failure it caught, per run (MISSION L4 gate):
    assert code == exit_code
    assert [f["name"] for f in doc["failures"]] == names
    for failure in doc["failures"]:
        assert failure["source"] == SID
        assert failure["episode"] == 1
        assert failure["detail"]
        assert failure["evidence"]


def test_occlusion_gap_names_fire_without_evidence(tmp_path):
    # The blind window: fire + bitmasks arrived, detection never did.
    # The failure carries the fire/clear ids and zero frames as evidence:
    _ingest(tmp_path, "occlusion")
    doc = perception.perception_doc(_ingest_events(tmp_path))
    (failure,) = doc["failures"]
    assert failure["name"] == perception.FAILURE_OCCLUSION_GAP
    ev = failure["evidence"]
    assert ev["detection_frames"] == 0
    assert ev["fire_event_id"] and ev["clear_event_id"]
    assert len(ev["bitmask_events"]) == 2


def _ingest_events(tmp_path):
    events, _, _ = health.read_ingest_log(tmp_path / "run" / "ingest.jsonl")
    return events


def test_double_count_evidence_pairs_the_two_arrivals(tmp_path):
    # The overlap-camera signature: same frame twice, nothing moving
    # between — the failure carries both event ids and no movement:
    _ingest(tmp_path, "double")
    doc = perception.perception_doc(_ingest_events(tmp_path))
    (failure,) = doc["failures"]
    assert failure["name"] == perception.FAILURE_DOUBLE_COUNT
    ev = failure["evidence"]
    assert ev["first_event_id"] != ev["repeat_event_id"]
    assert ev["moved_evidence"] is None


def test_stale_detection_carries_the_movement_evidence(tmp_path):
    # The unit moved, the camera kept reporting the old frame: the
    # failure names the mask change that happened BETWEEN the two
    # arrivals of the frozen frame — not just "something repeated":
    _ingest(tmp_path, "stale")
    doc = perception.perception_doc(_ingest_events(tmp_path))
    (failure,) = doc["failures"]
    assert failure["name"] == perception.FAILURE_STALE_DETECTION
    moved = failure["evidence"]["moved_evidence"]
    assert moved is not None
    assert moved["kind"] == "trigger"
    assert moved["val"] not in moved["prior_vals"]


# --- perception: purity + printed-never-written ---------------------------------
def test_perception_doc_is_pure(tmp_path):
    # Same inputs → same doc, byte for byte (the L3 health discipline):
    events = _ingest(tmp_path, "nominal")
    a = json.dumps(perception.perception_doc(events), sort_keys=True)
    b = json.dumps(perception.perception_doc(events), sort_keys=True)
    assert a == b


def test_perception_cli_prints_and_never_writes_a_derived_doc(tmp_path,
                                                              capsys):
    # GIVEN a nominal run:
    _ingest(tmp_path, "nominal")
    run_dir = tmp_path / "run"

    # WHEN the CLI runs:
    code = perception.main(["--run-dir", str(run_dir)])

    # THEN it prints the doc (exit 0 for a clean log) and writes no
    # derived file into the run dir — derived docs belong to the reader:
    assert code == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["failures"] == []
    written = sorted(p.name for p in run_dir.iterdir())
    assert written == ["ingest.jsonl", "snapshots"]


# --- viewer: shared shift timeline + registration overlay ------------------------
def test_viewer_overlay_uses_one_shared_shift_timeline(tmp_path, monkeypatch):
    # GIVEN a nominal run:
    _ingest(tmp_path, "nominal")

    # WHEN the viewer replays it (rr captured, real replay()):
    calls, timelines, summary = _replay_with_capture(
        monkeypatch, tmp_path / "run")

    # THEN image + boxes + floor + health all land, and every time
    # stamp is on the single shared "shift" timeline (L4 gate — L3's
    # "feed" timeline is gone; feed + boxes + floor scrub together):
    paths = {p for p, _ in calls}
    assert "cam/CAM-224/image" in paths
    assert "cam/CAM-224/detections" in paths
    assert "world/zones/pads" in paths
    assert "health/doc" in paths
    assert timelines
    assert set(timelines) == {"shift"}
    assert summary["events"] > 0


def test_viewer_logs_registered_floor_detections(tmp_path, monkeypatch):
    # GIVEN the 10-detection ground-truth run (all points in-frame):
    run_dir = _ground_truth_run(tmp_path)

    # WHEN the viewer replays it:
    calls, _timelines, summary = _replay_with_capture(monkeypatch, run_dir)

    # THEN every detection lands on the floor as a 3D point under the
    # world tree (not the 2D camera subtree), on the shared timeline:
    paths = {p for p, _ in calls}
    assert "world/cam/CAM-224/floor_detections" in paths
    assert summary["floor_hits"] == 10
    assert summary["calibrated"] == 1


# --- registry: L4 adds no event class, so no bump --------------------------------
def test_registry_unchanged_by_l4():
    # Failure naming is pure read-side derivation: no new entity kind,
    # no new event class — extra payload keys pass validate_record and
    # read-side docs never enter the log. Registry stays 3.1.0 (bump
    # policy: MINOR only for new entity kinds/event classes).
    assert registry.REGISTRY_VERSION == "3.1.0"