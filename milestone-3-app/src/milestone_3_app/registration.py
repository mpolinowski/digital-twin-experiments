"""Camera↔scene registration (MISSION L4, P4 item 4).

Ground truth is data, not code: ``cameras.json`` carries the per-camera
calibration (``cam_id, K, distortion, R, t, frame``) — same tier as
``mapping.json``. Model: OpenCV pinhole. World → camera is
``p_cam = R @ P + t`` (camera looks along +z, image v grows downward);
the floor homography maps the z=0 plane through
``H = K @ [r1 r2 t]``. Back-projection undoes distortion first (fixed-
point iteration), then intersects the camera ray with z=0.

Acceptance gate (``vision-pipeline.md``: "reprojection error < ~5 px on
test points; 10 detections land on the right floor zones before wiring
the twin") is re-proved by ``tests/test_l4.py`` against ``cameras.json``,
and by the CLI below:

    m3-registration --cam CAM-224      # reprojection-error report

Registration is a library: the perception doc (``perception.py``) and
the viewer (``viewer.py``) consume it; there is no write path here and
nothing here ever touches the canonical log.
"""
from __future__ import annotations

import argparse
import json
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import zones

CAMERAS_PATH = Path(__file__).with_name("cameras.json")

# The only world frame the homography knows: the zones.py floor plan,
# z=0 the ground plane. A calibration for another frame is refused, not
# silently reinterpreted.
FLOOR_FRAME = "floor_z0"

# A "floor hit" beyond this is horizon noise (a ray nearly parallel to
# the plane intersects tens of kilometres away) — reported as None,
# never dressed up as a registered position.
MAX_FLOOR_M = 200.0


class CalibrationError(ValueError):
    """A cameras.json entry does not match the declared schema."""


@dataclass(frozen=True)
class CameraModel:
    """One calibrated camera. Arrays are validated at load time."""

    cam_id: str
    image_size: tuple[int, int]          # (width, height) in pixels
    K: np.ndarray                        # (3, 3) intrinsics
    distortion: tuple[float, ...]        # k1, k2, p1, p2, k3 (OpenCV order)
    R: np.ndarray                        # (3, 3) world -> camera rotation
    t: np.ndarray                        # (3,)  world -> camera translation
    frame: str                           # world frame the extrinsics refer to

    @property
    def width(self) -> int:
        return self.image_size[0]

    @property
    def height(self) -> int:
        return self.image_size[1]


# --- loading + validation (fail closed on bad calibration) -------------------
def load_cameras(path: Path | None = None) -> dict[str, CameraModel]:
    """Parse + validate cameras.json → {cam_id: CameraModel}."""
    path = path or CAMERAS_PATH
    data = json.loads(path.read_text())
    entries = data.get("cameras")
    if not isinstance(entries, list) or not entries:
        raise CalibrationError(f"{path}: declares no cameras")
    models: dict[str, CameraModel] = {}
    for entry in entries:
        model = _validate_entry(entry, str(path))
        if model.cam_id in models:
            raise CalibrationError(f"{path}: duplicate cam_id "
                                   f"{model.cam_id!r}")
        models[model.cam_id] = model
    return models


def _validate_entry(entry: dict, where: str) -> CameraModel:
    def require(cond: bool, msg: str) -> None:
        if not cond:
            raise CalibrationError(f"{where}: {msg}")

    require(isinstance(entry, dict), "entry is not an object")
    cam_id = entry.get("cam_id")
    require(isinstance(cam_id, str) and cam_id.startswith("CAM-"),
            f"cam_id {cam_id!r} is not a registry camera_source id")
    for key in ("image_size", "K", "distortion", "R", "t", "frame"):
        require(key in entry, f"missing required key {key!r}")

    frame = entry["frame"]
    require(frame == FLOOR_FRAME,
            f"unknown frame {frame!r} — registration only knows "
            f"{FLOOR_FRAME!r} (the zones.py floor plan)")

    size = entry["image_size"]
    require(isinstance(size, list) and len(size) == 2
            and all(isinstance(s, int) and s > 0 for s in size),
            f"image_size {size!r} is not [width, height] of positive ints")

    K = np.array(entry["K"], dtype=float)
    R = np.array(entry["R"], dtype=float)
    t = np.array(entry["t"], dtype=float)
    require(K.shape == (3, 3), f"K has shape {K.shape}, expected (3, 3)")
    require(R.shape == (3, 3), f"R has shape {R.shape}, expected (3, 3)")
    require(t.shape == (3,), f"t has shape {t.shape}, expected (3,)")

    dist = entry["distortion"]
    require(isinstance(dist, list) and len(dist) == 5
            and all(isinstance(c, (int, float)) and not isinstance(c, bool)
                    for c in dist),
            f"distortion {dist!r} is not 5 numbers (k1, k2, p1, p2, k3)")

    require(K[0, 0] > 0 and K[1, 1] > 0, "K focal terms must be positive")
    require(np.allclose(R @ R.T, np.eye(3), atol=1e-9),
            "R is not orthonormal — it is not a rotation")
    require(abs(float(np.linalg.det(R)) - 1.0) < 1e-9,
            f"det(R) = {np.linalg.det(R):.6f} — a reflection, not a "
            f"rotation; the extrinsics would mirror the floor")
    require(np.all(np.isfinite(K)) and np.all(np.isfinite(R))
            and np.all(np.isfinite(t)), "non-finite numbers in K/R/t")

    return CameraModel(cam_id=cam_id,
                       image_size=(size[0], size[1]),
                       K=K, distortion=tuple(float(c) for c in dist),
                       R=R, t=t, frame=frame)


# --- forward projection (world -> image) --------------------------------------
def project_point(model: CameraModel, P) -> tuple[float, float] | None:
    """World point (x, y, z) → image (u, v), distortion included.

    None when the point is behind the camera (z_cam <= 0) — a projection
    of a point behind the lens is not a pixel, it is a division by a
    negative depth.
    """
    pc = model.R @ np.asarray(P, dtype=float) + model.t
    if pc[2] <= 0:
        return None
    x, y = pc[0] / pc[2], pc[1] / pc[2]
    k1, k2, p1, p2, k3 = model.distortion
    r2 = x * x + y * y
    radial = 1.0 + k1 * r2 + k2 * r2 * r2 + k3 * r2 ** 3
    xd = x * radial + 2.0 * p1 * x * y + p2 * (r2 + 2.0 * x * x)
    yd = y * radial + p1 * (r2 + 2.0 * y * y) + 2.0 * p2 * x * y
    return float(model.K[0, 0] * xd + model.K[0, 2]), \
        float(model.K[1, 1] * yd + model.K[1, 2])


def project_floor(model: CameraModel, xy) -> tuple[float, float] | None:
    """A point on the z=0 floor plane → image (u, v)."""
    return project_point(model, (float(xy[0]), float(xy[1]), 0.0))


def homography(model: CameraModel) -> np.ndarray:
    """The z=0 plane homography: (x, y, 1) → (u, v, 1) in pixels.

    Exact for the full pinhole model on the floor plane (the camera
    model and the homography agree to floating-point noise there —
    test_l4 pins this), and the cheap path for floor→image everywhere.
    """
    return model.K @ np.stack([model.R[:, 0], model.R[:, 1], model.t],
                              axis=1)


# --- back-projection (image -> floor) -----------------------------------------
def undistort(model: CameraModel, uv) -> tuple[float, float]:
    """Image (u, v) → normalized *undistorted* camera coordinates (x, y).

    Fixed-point iteration on the OpenCV distortion model; converges to
    machine precision for the coefficient magnitudes this project uses.
    Zero distortion short-circuits to the pinhole divide.
    """
    fx, fy = model.K[0, 0], model.K[1, 1]
    cx, cy = model.K[0, 2], model.K[1, 2]
    xd, yd = (uv[0] - cx) / fx, (uv[1] - cy) / fy
    if not any(model.distortion):
        return float(xd), float(yd)
    k1, k2, p1, p2, k3 = model.distortion
    xu, yu = xd, yd
    for _ in range(64):
        r2 = xu * xu + yu * yu
        radial = 1.0 + k1 * r2 + k2 * r2 * r2 + k3 * r2 ** 3
        dx = xu * radial + 2.0 * p1 * xu * yu + p2 * (r2 + 2.0 * xu * xu) - xd
        dy = yu * radial + p1 * (r2 + 2.0 * yu * yu) + 2.0 * p2 * xu * yu - yd
        xu -= dx
        yu -= dy
        if abs(dx) < 1e-13 and abs(dy) < 1e-13:
            break
    return float(xu), float(yu)


def image_to_floor(model: CameraModel, uv) -> tuple[float, float] | None:
    """Image (u, v) → floor (x, y) at z=0, or None.

    None means the ray never meets the floor in front of the camera
    (parallel or upward) or the intersection is beyond MAX_FLOOR_M —
    horizon noise, not a registered position.
    """
    x, y = undistort(model, uv)
    d = np.array([x, y, 1.0])
    rt_t = model.R.T @ model.t
    rt_d = model.R.T @ d
    denom = float(rt_d[2])
    if denom >= -1e-9:
        return None  # ray points up or runs parallel to the floor plane
    s = float(rt_t[2]) / denom
    if s <= 0:
        return None  # intersection behind the camera
    P = s * rt_d - rt_t
    if max(abs(P[0]), abs(P[1])) > MAX_FLOOR_M:
        return None
    return float(P[0]), float(P[1])


# --- the acceptance gate, as numbers ------------------------------------------
def reprojection_error(model: CameraModel, points) -> dict:
    """Round-trip every world point: project → back-project → reproject.

    The gate metric (``vision-pipeline.md``: < ~5 px on test points) is
    ``max_px``. ``floor_err_m`` is the same round-trip in metres — a
    registration that reprojects clean but lands metres off is still
    broken, so both numbers are reported.
    """
    per_point: list[dict] = []
    errs: list[float] = []
    floor_errs: list[float] = []
    for P in points:
        P = tuple(float(c) for c in P)
        entry: dict = {"world": [round(c, 6) for c in P],
                       "uv": None, "floor": None,
                       "reproject_err_px": None, "floor_err_m": None,
                       "note": None}
        uv = project_point(model, P)
        if uv is None:
            entry["note"] = "behind camera"
            per_point.append(entry)
            continue
        entry["uv"] = [round(uv[0], 3), round(uv[1], 3)]
        floor = image_to_floor(model, uv)
        if floor is None:
            entry["note"] = "no floor intersection within bounds"
            per_point.append(entry)
            continue
        entry["floor"] = [round(floor[0], 6), round(floor[1], 6)]
        uv2 = project_floor(model, floor)
        err = math.hypot(uv[0] - uv2[0], uv[1] - uv2[1])
        ferr = math.hypot(floor[0] - P[0], floor[1] - P[1])
        entry["reproject_err_px"] = err
        entry["floor_err_m"] = ferr
        errs.append(err)
        floor_errs.append(ferr)
        per_point.append(entry)
    return {
        "cam_id": model.cam_id,
        "points": len(points),
        "resolved": len(errs),
        "max_px": max(errs) if errs else None,
        "mean_px": sum(errs) / len(errs) if errs else None,
        "max_floor_err_m": max(floor_errs) if floor_errs else None,
        "per_point": per_point,
    }


def standard_test_points() -> list[tuple[float, float, float]]:
    """The gate's test points: every zone centre + every pad corner.

    Fixed geometry from zones.py — the same points every time, so the
    reprojection number is comparable across runs (and across cameras,
    once the fleet grows).
    """
    pts: list[tuple[float, float, float]] = []
    hx, hy, _ = zones.PAD_HALF
    for zx, zy, _rgb in zones.ZONES.values():
        pts.append((zx, zy, 0.0))
        for dx, dy in ((-hx, -hy), (hx, -hy), (-hx, hy), (hx, hy)):
            pts.append((zx + dx, zy + dy, 0.0))
    return pts


# --- zone localization ---------------------------------------------------------
def zone_at(x: float, y: float) -> str | None:
    """Which zone pad contains floor point (x, y) — None when off-pad.

    Point-in-pad test against zones.py geometry (the same pads the
    viewer draws); a point between pads belongs to no zone, and saying
    so is the honest answer.
    """
    hx, hy, _ = zones.PAD_HALF
    for zone_id, (zx, zy, _rgb) in zones.ZONES.items():
        if abs(x - zx) <= hx and abs(y - zy) <= hy:
            return zone_id
    return None


def localize_detection(model: CameraModel, det: dict) -> dict:
    """One YOLO-style detection → its registration on the floor.

    The bbox centre is the detection's floor anchor; the result carries
    the pixel it came from (``uv``) and the floor position + zone
    (``floor``, None when the ray misses the floor within bounds).
    """
    cx = float(det.get("x", 0)) + float(det.get("w", 0)) / 2.0
    cy = float(det.get("y", 0)) + float(det.get("h", 0)) / 2.0
    floor = image_to_floor(model, (cx, cy))
    return {
        "uv": [round(cx, 3), round(cy, 3)],
        "floor": ({"x": round(floor[0], 3), "y": round(floor[1], 3),
                   "zone": zone_at(*floor)} if floor is not None else None),
    }


# --- CLI (the gate, as a one-liner) --------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="m3-registration",
        description="Camera<->scene registration check (MISSION L4): "
                    "reprojection-error report on the standard test "
                    "points (zone centres + pad corners).")
    parser.add_argument("--cam", default=None,
                        help="cam_id to check (default: every calibrated "
                             "camera in cameras.json)")
    parser.add_argument("--cameras", default=None,
                        help="calibration file (default: package "
                             "cameras.json)")
    args = parser.parse_args(argv)

    models = load_cameras(Path(args.cameras) if args.cameras else None)
    if args.cam:
        if args.cam not in models:
            raise SystemExit(f"no calibration for {args.cam!r}; known: "
                             f"{sorted(models)}")
        models = {args.cam: models[args.cam]}

    points = standard_test_points()
    exit_code = 0
    for model in models.values():
        report = reprojection_error(model, points)
        print(json.dumps(report, indent=2))
        # The acceptance gate: < ~5 px, and every point resolved.
        if (report["max_px"] is None or report["max_px"] >= 5.0
                or report["resolved"] != report["points"]):
            exit_code = 1
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())