#!/usr/bin/env python3
"""Build the hello-world factory scene and export the Rerun bridge files.

Runs INSIDE Blender (no GUI needed):

    blender --background --python blender/build_scene.py

Outputs into ``run/``:

* ``twin.blend`` - the scene itself, for inspection in Blender.
* ``mesh.npz``   - the bridge to Rerun (same contract as the warehouse
  digital twin): ``xyz`` float32 (N, 3) meters, Z-up, *triangle soup*
  (every consecutive triple of vertices is one triangle), plus ``colors``
  uint8 (N, 3) sRGB per vertex with a Lambertian shade baked in so the
  flat-colored mesh still reads as 3D in the viewer.

The scene uses the SAME zone layout as ../rerun-hello-world (same ZONES
coordinates in meters), so the two hello-worlds can be compared directly.
"""

import pathlib

import bpy
import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
OUT = HERE.parent / "run"

# Same layout as rerun-hello-world: zone -> (x, plan-depth, sRGB) in
# meters. This is a Z-up scene: plan-depth maps to Blender's Y.
ZONES = {
    "receiving": (-8.0, 0.0, (90, 140, 200)),
    "cold_store": (-2.0, 5.0, (120, 190, 230)),
    "process": (4.0, 0.0, (230, 170, 90)),
    "pack": (4.0, -6.0, (150, 200, 120)),
    "ship": (-4.0, -6.0, (200, 120, 120)),
}

FLOOR_RGB = (110, 112, 118)

# One simple machine per zone: shape, offset from zone center (dx, dz),
# size params, sRGB color. Box params are (width, height, depth) in
# meters and sit on the pad (top at z=0.1); cylinder params are
# (radius, depth) and stand upright (Blender's Z is up).
MACHINES = {
    "receiving": ("box", -0.5, -0.8, (1.6, 0.30, 1.2), (90, 110, 150)),
    "cold_store": ("cyl", -0.6, 0.6, (0.70, 1.80), (170, 175, 185)),
    "process": ("box", -0.5, -0.6, (1.2, 1.50, 1.0), (210, 120, 60)),
    "pack": ("box", -0.6, 0.5, (1.4, 0.90, 0.9), (110, 160, 90)),
    "ship": ("box", -0.4, -0.5, (2.0, 0.25, 1.2), (160, 110, 90)),
}


def srgb_to_linear(c):
    """sRGB 0..1 -> linear, so the exporter's linear->sRGB round-trips."""
    return tuple(
        ((x + 0.055) / 1.055) ** 2.4 if x > 0.04045 else x / 12.92 for x in c
    )


def make_material(name, rgb_srgb):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (*srgb_to_linear([c / 255.0 for c in rgb_srgb]), 1.0)
    return mat


def add_box(name, center, size, rgb):
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=center)
    obj = bpy.context.active_object
    obj.name = name
    obj.scale = size  # unit cube scaled = dimensions in meters
    obj.data.materials.append(make_material(f"mat_{name}", rgb))
    return obj


def add_cylinder(name, center, radius, depth, rgb):
    bpy.ops.mesh.primitive_cylinder_add(
        radius=radius, depth=depth, location=center, vertices=24
    )
    obj = bpy.context.active_object
    obj.name = name
    obj.data.materials.append(make_material(f"mat_{name}", rgb))
    return obj


def build_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)

    # Floor: 20 x 16 m, thin slab, top at z=0 (Blender is Z-up).
    add_box("Floor", (0.0, 0.0, -0.05), (20.0, 16.0, 0.1), FLOOR_RGB)

    for zone_id, (x, z, rgb) in ZONES.items():
        # Zone pad: 5 x 5 m, top at z=0.1. Plan-depth z -> Blender Y.
        add_box(f"pad_{zone_id}", (x, z, 0.05), (5.0, 5.0, 0.1), rgb)

        # Station platform: far corner of the pad (same layout as the
        # rerun hello-world), top at z=0.4.
        lighter = tuple(min(c + 60, 255) for c in rgb)
        add_box(
            f"station_{zone_id}", (x + 1.4, z + 1.4, 0.2), (1.0, 1.0, 0.4), lighter
        )

        # One machine per zone, standing on the pad.
        shape, dx, dz, params, mrgb = MACHINES[zone_id]
        if shape == "cyl":
            radius, depth = params
            add_cylinder(f"machine_{zone_id}", (x + dx, z + dz, 0.1 + depth / 2), radius, depth, mrgb)
        else:
            # params are (width, height, depth); Blender scale is (x, y, z)
            # = (width, depth, height) in this Z-up scene.
            sx, sy, sz = params
            add_box(f"machine_{zone_id}", (x + dx, z + dz, 0.1 + sy / 2), (sx, sz, sy), mrgb)


def export_mesh_npz(path):
    """Bake every mesh object into one triangle-soup buffer (warehouse pattern)."""
    depsgraph = bpy.context.evaluated_depsgraph_get()
    light = np.array([-0.4, -0.38, 0.83])
    light /= np.linalg.norm(light)

    points, colors = [], []
    n_objects = 0
    for obj in bpy.context.scene.objects:
        if obj.type != "MESH" or obj.hide_render:
            continue
        obj_eval = obj.evaluated_get(depsgraph)
        mesh = obj_eval.to_mesh()
        mesh.calc_loop_triangles()
        if not len(mesh.loop_triangles):
            obj_eval.to_mesh_clear()
            continue
        n_objects += 1

        xyz = np.empty(3 * len(mesh.vertices), "f4")
        mesh.vertices.foreach_get("co", xyz)
        tri_ids = np.empty(len(mesh.loop_triangles) * 3, "i4")
        mesh.loop_triangles.foreach_get("vertices", tri_ids)
        mat_ids = np.empty(len(mesh.loop_triangles), "i4")
        mesh.loop_triangles.foreach_get("material_index", mat_ids)

        # Material colors: linear -> sRGB (viewer shows sRGB).
        rgb = np.array(
            [m.diffuse_color[:3] if m else (0.5, 0.5, 0.5) for m in mesh.materials]
            or [(0.5, 0.5, 0.5)]
        )
        rgb = np.where(rgb <= 0.0031308, 12.92 * rgb, 1.055 * rgb ** (1 / 2.4) - 0.055)

        # Triangulate + bake a simple Lambertian shade into vertex colors.
        tri = xyz.reshape(-1, 3)[tri_ids].reshape(-1, 3, 3)
        normals = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-10)

        # World-space transform (row-major form of matrix_world). Use the
        # EVALUATED object's matrix: obj.matrix_world can be stale right
        # after creation (scale silently missing -> unit-cube export bug).
        m = np.array(obj_eval.matrix_world).T
        verts = tri.reshape(-1, 3)
        world = (verts @ m[:3, :3] + m[3, :3]).astype("f4")
        n_world = normals @ np.linalg.inv(m[:3, :3]).T
        n_world /= np.maximum(np.linalg.norm(n_world, axis=1, keepdims=True), 1e-10)
        shade = 0.69 + 0.31 * np.maximum(0.0, n_world @ light)
        face_colors = np.clip(rgb[mat_ids] * shade[:, None] * 255, 0, 255).astype("uint8")

        points.append(world)
        colors.append(np.repeat(face_colors, 3, axis=0))
        obj_eval.to_mesh_clear()

    np.savez_compressed(path, xyz=np.vstack(points), colors=np.vstack(colors))
    return n_objects


def main():
    OUT.mkdir(exist_ok=True)
    build_scene()
    bpy.ops.wm.save_as_mainfile(filepath=str(OUT / "twin.blend"), compress=True)

    n_objects = export_mesh_npz(OUT / "mesh.npz")
    data = np.load(OUT / "mesh.npz")
    xyz = data["xyz"]
    lo, hi = xyz.min(axis=0), xyz.max(axis=0)
    print(f"[build] objects={n_objects} verts={len(xyz)} tris={len(xyz) // 3}")
    print(f"[build] bounds x[{lo[0]:.2f}, {hi[0]:.2f}] "
          f"y[{lo[1]:.2f}, {hi[1]:.2f}] z[{lo[2]:.2f}, {hi[2]:.2f}]")
    print(f"[build] wrote {OUT / 'twin.blend'} and {OUT / 'mesh.npz'}")


if __name__ == "__main__":
    main()