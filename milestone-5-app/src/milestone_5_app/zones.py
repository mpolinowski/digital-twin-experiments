"""Floor zones for the milestone-1-app digital twin (M4).

Six physical zones from the MISSION M4 spec — dock, cold store, cut,
canning, pack, load — plus a ship anchor where boxes park after
``order_shipped`` (the last recorded location; nothing vanishes).
Anchors are hand-placed along +x in meters; the log never records
coordinates, so the map is a presentation choice and the event trail
stays the truth (same convention as the erp leg's zones.py).

``cold_store`` is AMBIENT in the log: ``telemetry_read`` events carry a
temperature for the zone, but no entity event ever references it, so
nothing moves through it — rendering entity traffic there would be
fabricated motion (see motion.py: nothing fabricated).

No Blender mesh here: this app is self-contained. Zone pads (Boxes3D),
conveyor seams (LineStrips3D) and entity dots (Points3D) carry the
floor; the zone labels are labeled Points3D (the flow-graph trick from
the erp leg — Rerun renders 3D text at point positions).
"""

from __future__ import annotations

import hashlib

# zone_id -> (x, y, sRGB) — linear floor plan along +x, meters.
ZONES = {
    "dock": (-4.0, 0.0, (90, 140, 200)),         # receiving + quality/unpack
    "cold_store": (-1.5, 0.0, (120, 190, 230)),  # ambient telemetry only
    "cut": (1.0, 0.0, (230, 170, 90)),
    "canning": (3.5, 0.0, (200, 120, 160)),
    "pack": (6.0, 0.0, (150, 200, 120)),
    "load": (8.5, 0.0, (170, 150, 220)),
    "ship": (11.0, 0.0, (200, 120, 120)),
}

# Entity kinds -> sRGB. A can is steel wherever it stands: kind colour,
# not zone colour, so a pineapple visibly travelling dock->cut reads as
# fruit in motion.
KIND_RGB = {
    "box_in": (90, 140, 200),
    "pineapple": (235, 195, 80),
    "can": (175, 185, 200),
    "box_out": (150, 200, 120),
}

# step -> zone: where a step's events physically happen. The count
# steps map onto the six physical zones; ``shipped`` never maps (it is
# the floor exit, handled via order_shipped).
STEP_ZONE = {
    "receiving": "dock",
    "quality": "dock",
    "cut": "cut",
    "canning": "canning",
    "packing": "pack",
    "loading": "load",
}

# Zone pad half-extents (x, y, z), meters. Pads sit on z=0, entities
# float at UNIT_Z above them.
PAD_HALF = (0.9, 0.9, 0.15)

UNIT_Z = 0.45  # above the pads, clear of them


def unit_anchor(zone_id: str, unit_id: str) -> tuple[float, float, float]:
    """Deterministic parking spot: zone centre + hash jitter (no rng).

    Multiple entities in one zone must not overlap, so the jitter is a
    function of the entity id — same trick as the erp leg, same reason:
    deterministic replay, distinct dots.
    """
    x, y, _ = ZONES[zone_id]
    jx, jy = _jitter(unit_id)
    return (x + jx, y + jy, UNIT_Z)


def kind_rgb(kind: str) -> tuple[int, int, int]:
    return KIND_RGB.get(kind, (200, 200, 200))


def zone_rgb(zone_id: str) -> tuple[int, int, int]:
    return ZONES[zone_id][2]


def _jitter(unit_id: str, extent: float = 0.3) -> tuple[float, float]:
    digest = hashlib.sha256(unit_id.encode()).digest()
    return (
        (digest[0] / 127.5 - 1.0) * extent,
        (digest[1] / 127.5 - 1.0) * extent,
    )