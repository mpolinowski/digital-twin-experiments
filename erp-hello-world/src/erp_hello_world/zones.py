"""Zone layout shared with ../blender-hello-world (same ZONES, meters).

Units park on the zone pad OPPOSITE the machine so a tote marker never
sits inside an opaque machine box (Rerun hides points inside solid
geometry — see the creating-a-digital-twin skill pitfalls).
"""

from __future__ import annotations

import hashlib

# zone_id -> (x, plan-depth y, sRGB) — same frame as the Blender scene.
ZONES = {
    "receiving": (-8.0, 0.0, (90, 140, 200)),
    "cold_store": (-2.0, 5.0, (120, 190, 230)),
    "process": (4.0, 0.0, (230, 170, 90)),
    "pack": (4.0, -6.0, (150, 200, 120)),
    "ship": (-4.0, -6.0, (200, 120, 120)),
}

# zone_id -> (dx, dy, half_x, half_y): machine footprint relative to the
# zone center, same offsets as blender/build_scene.py MACHINES.
MACHINES = {
    "receiving": (-0.5, -0.8, 0.8, 0.6),
    "cold_store": (-0.6, 0.6, 0.7, 0.7),
    "process": (-0.5, -0.6, 0.6, 0.5),
    "pack": (-0.6, 0.5, 0.7, 0.45),
    "ship": (-0.4, -0.5, 1.0, 0.6),
}

# Above the 0.1 m pad, clear of station platforms (top 0.4 m) and the
# machine footprints (units park on the far side).
UNIT_Z = 0.65


def unit_anchor(zone_id: str, unit_id: str) -> tuple[float, float, float]:
    """Deterministic parking spot for a unit in a zone.

    Opposite the machine, plus a small per-unit jitter (hash of the id)
    so multiple totes in one zone don't overlap.
    """
    x, y, _ = ZONES[zone_id]
    dx, dy, _, _ = MACHINES[zone_id]
    jx, jy = _jitter(unit_id)
    return (x - dx * 0.9 + jx, y - dy * 0.9 + jy, UNIT_Z)


def zone_rgb(zone_id: str) -> tuple[int, int, int]:
    return ZONES[zone_id][2]


def _jitter(unit_id: str, extent: float = 0.25) -> tuple[float, float]:
    digest = hashlib.sha256(unit_id.encode()).digest()
    return (
        (digest[0] / 127.5 - 1.0) * extent,
        (digest[1] / 127.5 - 1.0) * extent,
    )