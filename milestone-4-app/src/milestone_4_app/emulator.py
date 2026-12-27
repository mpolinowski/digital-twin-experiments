"""Seeded camera emulator — stands in for the INSTAR cam in every test.

The emulator speaks the *observed wire contract* (``{"val": ...}`` wrapper,
bitmask strings, 8-slot YOLO arrays, base64-JPEG snapshots, ``mute/state/*``
heartbeats) and is fully deterministic: same seed + scenario → same message
stream, every time. It never touches a network, a broker, or the log — it
yields ``(topic, payload_str)`` pairs, and the caller decides where they go
(the pipeline in tests, a real broker in evidence runs).

Perception failures are **planted on demand** at the wire level (MISSION
L2); naming them is a read-side concern (L3 lifecycle, L4 perception):

- ``occlusion`` — the alarm fires and the trigger/object bitmasks arrive,
  but the detection array and snapshot never do: the camera was blind for
  the episode. The log shows fire-without-evidence.
- ``double`` — the same detection frame arrives twice back-to-back: the
  overlap-camera artifact, before any dedup exists.
- ``stale`` — the detection freezes while the episode evolves around it
  (triggers change, heartbeats flip, the bbox never moves): the unit moved
  but the camera kept reporting the old frame.

The snapshot fixture is a *structurally* valid JFIF (SOI/APP0/EOI), not a
renderable image: the decoder's contract is magic bytes + length + sha256,
not pixels. The live camera's snapshots are real JPEGs.
"""
from __future__ import annotations

import base64
import json
import random
from typing import Iterator

# Structurally valid JFIF: SOI + APP0 + EOI. Magic-checked by the adapter,
# never decoded as pixels at L2.
_JPEG_FIXTURE = (b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01"
                 b"\x00\x00\xff\xd9")

_CLASSES = ("person", "vehicle", "animal")
_TRIGGER_CHOICES = (16, 128, 257, 6, 4095)   # pir, manual, area1+5, area2+3, all
_OBJECT_CHOICES = (1, 2, 4, 3, 5)            # person, vehicle, animal, pairs
_SCENARIOS = ("nominal", "occlusion", "double", "stale")


class CameraEmulator:
    """One seeded camera source. ``messages()`` is the full wire stream."""

    def __init__(self, seed: int = 42, scenario: str = "nominal",
                 mqtt_id: str = "224") -> None:
        if scenario not in _SCENARIOS:
            raise ValueError(f"unknown scenario {scenario!r}; "
                             f"choose from {list(_SCENARIOS)}")
        self.seed = seed
        self.scenario = scenario
        self.mqtt_id = mqtt_id
        self._root = f"cameras/{mqtt_id}"

    # -- content generation (seeded, deterministic) ---------------------------
    def _detection_frame(self, rng: random.Random) -> str:
        """One 8-slot YOLO frame: k valid detections + 'none' padding."""
        n_valid = rng.randint(1, 3)
        slots = []
        for _ in range(n_valid):
            slots.append({
                "class": rng.choice(_CLASSES),
                "confidence": round(rng.uniform(0.55, 0.99), 2),
                "x": rng.randint(0, 300), "y": rng.randint(0, 300),
                "w": rng.randint(20, 120), "h": rng.randint(20, 120),
            })
        slots.extend({"class": "none", "confidence": 0.0,
                      "x": 0, "y": 0, "w": 0, "h": 0}
                     for _ in range(8 - n_valid))
        return json.dumps(slots)

    def _val(self, value) -> str:
        return json.dumps({"val": str(value)})

    # -- the stream ------------------------------------------------------------
    def messages(self) -> Iterator[tuple[str, str]]:
        rng = random.Random(self.seed)
        root = self._root
        frame_a = self._detection_frame(rng)
        frame_b = self._detection_frame(rng)
        first_triggers = rng.choice(_TRIGGER_CHOICES)
        triggers = self._val(first_triggers)
        objects_mask = self._val(rng.choice(_OBJECT_CHOICES))
        snapshot = self._val("data:image/jpeg;base64,"
                             + base64.b64encode(_JPEG_FIXTURE).decode())

        stream = [
            (f"{root}/mute/state/motion", self._val("0")),
            (f"{root}/status/alarm/triggered", self._val("1")),       # fire
            (f"{root}/status/alarm/triggered/triggers", triggers),
            (f"{root}/status/alarm/triggered/object", objects_mask),
            (f"{root}/status/alarm/triggered/objects", self._val(frame_a)),
            (f"{root}/status/task/photoseries/snap/base64", snapshot),
            (f"{root}/mute/state/motion", self._val("0")),
            (f"{root}/status/alarm/triggered/objects", self._val(frame_b)),
            (f"{root}/status/alarm/triggered", self._val("0")),       # clear
            (f"{root}/mute/state/motion", self._val("1")),
        ]

        if self.scenario == "occlusion":
            # The blind window: fire + bitmasks arrive, but the detection
            # array and the snapshot never do. Indices 4..7 dropped.
            stream = stream[:4] + stream[8:]
        elif self.scenario in ("double", "stale"):
            # The camera reports the same frame twice: the overlap artifact
            # (double) and the frozen detection (stale) both start here.
            stream[7] = (f"{root}/status/alarm/triggered/objects",
                         self._val(frame_a))
        if self.scenario == "stale":
            # ... while the episode moves around the frozen frame: the
            # heartbeat flips and a new trigger mask arrives, but the
            # detection never does.
            stream[6] = (f"{root}/mute/state/motion", self._val("1"))
            other = rng.choice([c for c in _TRIGGER_CHOICES
                                if c != first_triggers])
            stream.insert(7, (f"{root}/status/alarm/triggered/triggers",
                              self._val(other)))
        return iter(stream)


__all__ = ["CameraEmulator"]