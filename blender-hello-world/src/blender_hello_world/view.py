"""Render the Blender-exported factory mesh in the Rerun viewer.

Run after building the scene (``blender --background --python
blender/build_scene.py``):

    uv run blender-hello-world                    # spawns the viewer
    uv run blender-hello-world --save run/twin.rrd  # record only
"""

from __future__ import annotations

import argparse
import pathlib

import numpy as np

import rerun as rr
import rerun.blueprint as rrb

APP_ID = "blender_hello_world"
REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
MESH_PATH = REPO_ROOT / "run" / "mesh.npz"


def blueprint() -> rrb.Blueprint:
    return rrb.Blueprint(
        rrb.Spatial3DView(origin="world", name="Factory"),
        rrb.TimePanel(state="Expanded"),
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Blender hello-world in Rerun")
    rr.script_add_args(parser)
    args = parser.parse_args(argv)

    if not MESH_PATH.exists():
        raise SystemExit(
            f"missing {MESH_PATH} - build it first:\n"
            "  blender --background --python blender/build_scene.py"
        )

    rr.script_setup(args, APP_ID, default_blueprint=blueprint())

    data = np.load(MESH_PATH)
    rr.log("world", rr.ViewCoordinates.RIGHT_HAND_Z_UP, static=True)
    rr.log(
        "world/mesh",
        rr.Mesh3D(vertex_positions=data["xyz"], vertex_colors=data["colors"]),
        static=True,
    )
    print(
        f"[view] logged world/mesh: {len(data['xyz'])} verts, "
        f"{len(data['colors'])} vertex colors"
    )

    rr.script_teardown(args)


if __name__ == "__main__":
    main()