"""Floor zones for the milestone-2-app digital twin (M4).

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


# ---------------------------------------------------------------------------
# Floor plan (N2) — the architectural 2D plan, still zones.py's business:
# layout is data, not code, on both the Rerun and the Babylon side.
#
# Geometry frame: plan coordinates in meters, +x east, +y north. The web
# client maps (x, y) -> Babylon (x, z); Python never sees Babylon.
#
# The six motion zones keep their ZONES anchors on the y=0 line (motion.py
# owns those — the log never records coordinates). The floor plan adds the
# architecture around them: annex rooms for the paperwork-only steps, the
# quality lab and the ambient cold store, partitions with conveyor doors,
# and the conveyor seams themselves.
#
# Note: cold_store's ROOM is a north annex, but ZONES["cold_store"] keeps
# its (-1.5, 0) anchor — no entity ever dwells there (ambient telemetry
# only, see the module docstring), so the anchor stays a harmless formality.
# ---------------------------------------------------------------------------

# room_id -> (x0, y0, x1, y1, sRGB)
FLOOR_ROOMS = {
    # the strip: the six motion zones, tiled west -> east on the conveyor line
    "dock": (-5.2, -1.5, -1.5, 1.5, (90, 140, 200)),
    "cut": (-1.5, -1.5, 2.25, 1.5, (230, 170, 90)),
    "canning": (2.25, -1.5, 4.75, 1.5, (200, 120, 160)),
    "pack": (4.75, -1.5, 7.25, 1.5, (150, 200, 120)),
    "load": (7.25, -1.5, 9.75, 1.5, (170, 150, 220)),
    "ship": (9.75, -1.5, 12.2, 1.5, (200, 120, 120)),
    # north annexes: quality lab (step 7) + ambient cold store. Their x
    # ranges tile without a gap so the wall builder sees one shared wall,
    # not two parallel walls with a slit between them.
    "quality_lab": (-5.2, 1.5, -2.9, 3.7, (120, 190, 190)),
    "cold_store": (-2.9, 1.5, -0.1, 3.7, (120, 190, 230)),
    # south annex: paperwork-only steps 1-4 live here (panel layer, N4)
    "order_office": (-5.2, -3.7, -3.0, -1.5, (190, 190, 150)),
}

# (room_a, room_b, x, y) — a door is a gap in the shared edge of two rooms,
# at the given point on that edge. Strip partitions all carry a conveyor
# door on y=0; annex doors connect to the dock (nothing else adjoins them).
FLOOR_DOORS = [
    ("dock", "quality_lab", -4.05, 1.5),
    ("dock", "cold_store", -2.20, 1.5),
    ("dock", "order_office", -4.10, -1.5),
    ("dock", "cut", -1.50, 0.0),
    ("cut", "canning", 2.25, 0.0),
    ("canning", "pack", 4.75, 0.0),
    ("pack", "load", 7.25, 0.0),
    ("load", "ship", 9.75, 0.0),
]

DOOR_WIDTH = 1.0  # meters; conveyor doors must clear entity jitter (±0.3)

# Max jitter offset (meters) applied to an entity's parking spot — a pure
# function of the entity id (see _jitter), so replay is deterministic and
# co-located entities never overlap. Served in layout.json: the web client
# reproduces the same offsets from the same hash, and the number lives in
# the layout contract, not in two hard-coded places.
JITTER_EXTENT = 0.3

# Conveyor seams: straight travel lines between the motion anchors, in
# flow order. cold_store is NOT on the conveyor — it is ambient (its
# telemetry shows in the N4 panel, its room is architecture). Endpoints
# are the ZONES anchors, so seams and dwell anchors can never drift apart.
CONVEYOR = [
    (-4.0, 0.0),  # dock
    (1.0, 0.0),   # cut
    (3.5, 0.0),   # canning
    (6.0, 0.0),   # pack
    (8.5, 0.0),   # load
    (11.0, 0.0),  # ship
]

# Which canonical steps (MISSION table) a room hosts — the floor plan must
# make all 12 legible: steps 1-4 are paperwork in the order office, steps
# 5-12 are the physical flow. Quality events map to the dock anchor in
# motion (STEP_ZONE), but the quality lab room carries the step-7 label —
# the lab is where the work is read as happening.
STEP_OF_ROOM = {
    "order_office": "steps 1-4 · paperwork",
    "dock": "steps 5-6",
    "quality_lab": "step 7",
    "cut": "step 8",
    "canning": "step 9",
    "pack": "step 10",
    "load": "step 11",
    "ship": "step 12",
    "cold_store": "ambient · telemetry",
}

ROOM_LABEL = {
    "dock": "RECEIVING DOCK",
    "cut": "CUT",
    "canning": "CANNING",
    "pack": "PACKING",
    "load": "LOADING",
    "ship": "SHIP",
    "quality_lab": "QUALITY LAB",
    "cold_store": "COLD STORE",
    "order_office": "ORDER OFFICE",
}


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


def _jitter(unit_id: str, extent: float = JITTER_EXTENT) -> tuple[float, float]:
    digest = hashlib.sha256(unit_id.encode()).digest()
    return (
        (digest[0] / 127.5 - 1.0) * extent,
        (digest[1] / 127.5 - 1.0) * extent,
    )