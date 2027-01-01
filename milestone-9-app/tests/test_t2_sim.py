"""The sim's wire contract — the sensors' declared vocabulary, pinned.

These tests hold the line between "the sim says it walks" and "the
wire actually carries it": every metric a device's NBIRTH declares
must be a metric its NDATA carries, and each metric's VALUE must be
the kind its profile declares. The regression these guard (Mike,
2027-01-01): the camera's snapshot metric once rode a PATH STRING
("sim/trigger-0000.jpg") where the camera's own wire vocabulary is a
base64-JPEG frame — every surface that rendered it showed a broken
image. A fixture frame is a real image or the sim refuses by name.
"""

import base64
import pathlib

import pytest

from milestone_9_app.sim import build_sensors

JFIF_SOI = b"\xff\xd8\xff"  # every real JPEG starts here


def _sample_by_name(sensor) -> dict:
    return {m["name"]: m["value"] for m in sensor.sample()}


class TestSensorVocabulary:
    def test_every_birth_declares_exactly_the_metrics_its_data_carries(self):
        for sensor in build_sensors():
            sample = _sample_by_name(sensor)
            assert sensor.birth_payload()["metrics"] == list(sample), (
                f"{sensor.device_id}: birth and NDATA disagree"
            )

    def test_camera_snapshot_is_a_real_jpeg_frame_not_a_path(self):
        camera = next(
            s for s in build_sensors() if s.device_id == "SIM-VISION-CAM"
        )
        value = _sample_by_name(camera)["snapshot"]
        raw = base64.b64decode(value, validate=True)
        assert raw[:3] == JFIF_SOI, "snapshot is not a JPEG frame"

    def test_camera_snapshot_is_the_same_frame_every_cycle(self):
        # The fixture is a fixture: the camera keeps seeing the same
        # scene until the real device arrives — never a per-cycle
        # fetch, never a fabricated sequence.
        camera = next(
            s for s in build_sensors() if s.device_id == "SIM-VISION-CAM"
        )
        frames = {
            _sample_by_name(camera)["snapshot"] for _ in range(3)
        }
        assert len(frames) == 1

    def test_vibration_walks_inside_its_declared_band(self):
        # The profile declares 0.0–50.0 mm/s; the sim's walk stays in
        # its own band — a value outside it would be the sim lying.
        vib = next(
            s
            for s in build_sensors()
            if s.device_id == "SIM-WORK-CENTER-VIBRATION"
        )
        for _ in range(50):
            value = _sample_by_name(vib)["vibration"]
            assert 0.1 <= value <= 8.0

    def test_missing_camera_fixture_is_a_named_error_not_a_fake_frame(self):
        with pytest.raises(OSError):
            build_sensors(snapshot_path=pathlib.Path("/nonexistent/x.jpg"))