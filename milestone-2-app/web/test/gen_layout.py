"""Regenerate the committed layout oracle for the TS wall tests.

The oracle is the Python side of the layout contract — the same data
/layout.json serves at runtime. Run from the milestone-2-app root:

    uv run python web/test/gen_layout.py

Commit the result; the TS tests assert the wall derivation against it,
the way position.test.ts asserts against oracle.json.
"""
from __future__ import annotations

import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "src"))

from milestone_2_app.viewer import layout_json  # noqa: E402

OUT = pathlib.Path(__file__).with_name("layout_oracle.json")


def main() -> None:
    layout = layout_json()
    OUT.write_text(
        json.dumps(layout["floor"], indent=1, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    n_rooms = len(layout["floor"]["rooms"])
    n_doors = len(layout["floor"]["doors"])
    print(f"wrote {OUT.name}: {n_rooms} rooms, {n_doors} doors")


if __name__ == "__main__":
    main()