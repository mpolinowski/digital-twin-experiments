"""Generate the position oracle for the TS tests (B2).

Python ``hello.positions_at()`` is the reference implementation of the
motion semantics; ``web/test/position.test.ts`` asserts the browser's
pure ``positionAt()`` agrees with it at every sample. Run from the
project root (the editable install makes the package importable):

    uv run python web/test/gen_oracle.py

Committed alongside the tests so ``npm test`` needs no Python.
"""
from __future__ import annotations

import json
from pathlib import Path

from babylonjs_hello_world import hello

OUT = Path(__file__).resolve().parent / "oracle.json"

SAMPLE_STEP_MIN = 0.5


def main() -> None:
    samples = []
    t = 0.0
    while t <= hello.SHIFT_LEN_MIN + 1e-9:
        positions = {}
        for tote_id, pos in hello.positions_at(t).items():
            positions[tote_id] = None if pos is None else [pos[0], pos[1]]
        samples.append({"t": round(t, 3), "positions": positions})
        t += SAMPLE_STEP_MIN

    payload = {"layout": hello.layout_json(), "samples": samples}
    OUT.write_text(json.dumps(payload, indent=1, sort_keys=True) + "\n")
    print(f"wrote {OUT} — {len(samples)} samples x {len(hello.TOTES)} totes")


if __name__ == "__main__":
    main()