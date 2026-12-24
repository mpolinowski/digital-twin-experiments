"""First log for the food-factory digital twin hello-world.

One simulated shift: three totes walk the factory flow (receiving ->
cold_store -> process -> pack -> ship) while a fake camera feed, its
detection overlay, throughput scalars and an orders table all update on
the SAME "frame" timeline. That synchronization is the pattern the twin
will use for real cameras + ERP events. See MISSION.md.

Run interactively (spawns the viewer):
    uv run rerun-hello-world
Record without a viewer:
    uv run rerun-hello-world --save run/hello.rrd
Replay a recording:
    rerun run/hello.rrd
"""

from __future__ import annotations

import argparse
import time

import numpy as np

import rerun as rr
import rerun.blueprint as rrb

APP_ID = "rerun_hello_world"
FRAMES = 90          # simulated shift length
PACE_S = 0.05        # sleep per frame so the viewer shows motion

# zone_id -> (x, z, rgb). Meters, Z-up, origin at factory center —
# the same frame the Blender scene will use later (P0).
ZONES = {
    "receiving":  (-8.0,   0.0, (90, 140, 200)),
    "cold_store": (-2.0,   5.0, (120, 190, 230)),
    "process":    ( 4.0,   0.0, (230, 170,  90)),
    "pack":       ( 4.0,  -6.0, (150, 200, 120)),
    "ship":       (-4.0,  -6.0, (200, 120, 120)),
}
FLOW = ["receiving", "cold_store", "process", "pack", "ship"]

UNITS = [
    {"id": "TOTE-01", "color": (255, 200,  60), "start":  0, "duration": 60},
    {"id": "TOTE-02", "color": (120, 220, 130), "start": 12, "duration": 60},
    {"id": "TOTE-03", "color": (230, 130, 200), "start": 24, "duration": 60},
]

ORDERS = [
    {"id": "SO-88121", "unit": "TOTE-01", "sku": "SKU-1123", "qty": 24},
    {"id": "SO-88122", "unit": "TOTE-02", "sku": "SKU-2087", "qty": 12},
    {"id": "SO-88123", "unit": "TOTE-03", "sku": "SKU-3301", "qty": 48},
]


def zone_position(zone_id: str) -> np.ndarray:
    x, z, _ = ZONES[zone_id]
    return np.array([x, 0.5, z])


def unit_progress(unit: dict, frame: int) -> float:
    """0.0 before start, 1.0 once the flow is finished, linear in between."""
    local = frame - unit["start"]
    if local < 0:
        return 0.0
    return min(local / unit["duration"], 1.0)


def unit_position(unit: dict, frame: int) -> np.ndarray | None:
    """Piecewise-linear walk through the flow waypoints; None before start."""
    if frame < unit["start"]:
        return None
    pos = unit_progress(unit, frame) * (len(FLOW) - 1)
    leg = min(int(pos), len(FLOW) - 2)
    frac = pos - leg
    return zone_position(FLOW[leg]) + (zone_position(FLOW[leg + 1]) - zone_position(FLOW[leg])) * frac


def order_status(order: dict, frame: int) -> str:
    unit = next(u for u in UNITS if u["id"] == order["unit"])
    if frame < unit["start"]:
        return "queued"
    pos = unit_progress(unit, frame) * (len(FLOW) - 1)
    reached = FLOW[min(int(pos), len(FLOW) - 1)]
    if reached == "ship" and unit_progress(unit, frame) >= 1.0:
        return "shipped"
    return f"in {reached}"


def orders_table(frame: int) -> str:
    rows = ["| Order | Unit | SKU | Qty | Status |", "|---|---|---|---|---|"]
    for order in ORDERS:
        rows.append(
            f"| {order['id']} | {order['unit']} | {order['sku']} "
            f"| {order['qty']} | {order_status(order, frame)} |"
        )
    return "\n".join(rows)


def fake_feed(frame: int) -> tuple[np.ndarray, list[dict]]:
    """320x240 RGB 'camera feed': a tote slides across, plus sensor noise."""
    height, width = 240, 320
    img = np.full((height, width, 3), 55, dtype=np.uint8)
    img[160:, :] = 75  # floor band
    rng = np.random.default_rng(seed=frame // 5)  # slow-changing noise
    img = np.clip(img.astype(np.int16) + rng.integers(-6, 7, img.shape), 0, 255).astype(np.uint8)

    x = int(10 + unit_progress(UNITS[0], frame) * (width - 70))
    y, box_w, box_h = 90, 40, 30
    img[y : y + box_h, x : x + box_w] = UNITS[0]["color"]
    return img, [{"label": "tote", "box": [x, y, box_w, box_h]}]


def log_static() -> None:
    rr.log("world", rr.ViewCoordinates.RIGHT_HAND_Z_UP, static=True)

    # Zone pads: colored ground. No labels here — zone names live in their
    # own corner-anchored entity so they never collide with stations/totes.
    centers, sizes, colors = [], [], []
    for zone_id, (x, z, rgb) in ZONES.items():
        centers.append((x, 0.05, z))
        sizes.append((5.0, 0.1, 5.0))
        colors.append(rgb)
    rr.log(
        "world/zones",
        rr.Boxes3D(centers=centers, sizes=sizes, colors=colors, fill_mode="Solid"),
        static=True,
    )

    # Station platforms: far corner of each pad, low (top at y=0.4), no labels.
    centers, sizes, colors = [], [], []
    for zone_id, (x, z, rgb) in ZONES.items():
        centers.append((x + 1.4, 0.2, z + 1.4))
        sizes.append((1.0, 0.4, 1.0))
        colors.append(tuple(min(c + 60, 255) for c in rgb))
    rr.log(
        "world/stations",
        rr.Boxes3D(centers=centers, sizes=sizes, colors=colors, fill_mode="Solid"),
        static=True,
    )

    # Zone labels: small marker + text at the NEAR corner of each pad —
    # clear of the stations (far corner) and the tote route (middle).
    rr.log(
        "world/zone_labels",
        rr.Points3D(
            positions=[(x - 2.0, 0.1, z - 2.0) for (x, z, _) in ZONES.values()],
            radii=rr.Radius.ui_points(3),
            colors=[rgb for (_, _, rgb) in ZONES.values()],
            labels=list(ZONES.keys()),
        ),
        static=True,
    )


def log_frame(frame: int) -> None:
    rr.set_time("frame", sequence=frame)

    # --- units on the floor (one Points3D entity, labels per track) ---
    positions, colors, labels = [], [], []
    for unit in UNITS:
        pos = unit_position(unit, frame)
        if pos is None:
            continue
        positions.append(pos)
        colors.append(unit["color"])
        labels.append(unit["id"])
    if positions:
        rr.log(
            "world/floor/units",
            rr.Points3D(
                positions=positions, colors=colors, labels=labels,
                radii=rr.Radius.ui_points(6), show_labels=False,
            ),
        )

    # --- camera feed + detection overlay (same timeline as the 3D scene) ---
    img, detections = fake_feed(frame)
    rr.log("cam/C01/image", rr.Image(img, color_model="RGB").compress(jpeg_quality=85))
    rr.log(
        "cam/C01/detections",
        rr.Boxes2D(
            array=[d["box"] for d in detections], array_format=rr.Box2DFormat.XYWH,
            labels=[d["label"] for d in detections],
            colors=[(255, 80, 80)] * len(detections),
            radii=rr.Radius.ui_points(1.5),
        ),
    )

    # --- ERP side: throughput scalars + orders table ---
    shipped = sum(1 for o in ORDERS if order_status(o, frame) == "shipped")
    rr.log("erp/throughput", rr.Scalars([shipped]))
    if frame % 10 == 0:
        rr.log(
            "erp/orders",
            rr.TextDocument(orders_table(frame), media_type=rr.MediaType.MARKDOWN),
        )


def blueprint() -> rrb.Blueprint:
    return rrb.Blueprint(
        rrb.Horizontal(
            rrb.Spatial3DView(origin="world", name="Floor"),
            rrb.Vertical(
                # origin = camera root, so image AND detection boxes share the view
                rrb.Spatial2DView(origin="cam/C01", name="Camera C01"),
                rrb.Horizontal(
                    rrb.TimeSeriesView(origin="erp/throughput", name="Throughput"),
                    rrb.TextDocumentView(origin="erp/orders", name="Orders"),
                ),
            ),
            column_shares=[2.5, 1.0],
        ),
        rrb.TimePanel(state="Expanded"),
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    rr.script_add_args(parser)  # --headless --connect --serve --url --save --stdout
    args = parser.parse_args(argv)

    # No flag -> spawns the viewer. --save -> records only, no window.
    rr.script_setup(args, APP_ID, default_blueprint=blueprint())
    try:
        log_static()
        for frame in range(FRAMES):
            log_frame(frame)
            time.sleep(PACE_S)
    finally:
        rr.script_teardown(args)


if __name__ == "__main__":
    main()