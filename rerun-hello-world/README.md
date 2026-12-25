# Rerun Hello World

First step of the food-factory digital twin: prove the Rerun loop —
**log → view → record → replay** — before any Blender scene, detection or ERP
exists. One simulated shift: three totes walk the factory flow while a fake
camera feed, detection overlay, throughput scalars and an orders table all
update on the **same timeline**. That synchronization is the pattern the twin
will use for real cameras + ERP events.

In twin vocabulary: this repo de-risks the **data pipeline** and the
**visualization interfaces for non-experts** (DTS slots 4 + 6 [24]) —
the timeline sync that turns a static 3D model into something
twin-shaped (a 3D model alone is a *component* of a twin, not a twin
[23]).

See `MISSION.md` for the plan and success criteria.

## Run it

```bash
uv sync                                       # once (Python 3.14, rerun-sdk 0.47)

uv run rerun-hello-world                      # spawns the viewer, ~5 s animation
uv run rerun-hello-world --save run/hello.rrd # record without a window
uv run rerun run/hello.rrd                    # replay (streams into an open viewer)
```

Useful flags (from `rr.script_add_args`): `--headless` (log only, no GUI),
`--serve` (host web viewer), `--connect` (attach to external viewer).

![Rerun Hello World](./assets/rerun-hellow-world_01.jpg)

## What to look at

- **Floor** (3D): zone pads + stations (static), three colored tote points
  moving receiving → cold_store → process → pack → ship (temporal).
- **Camera C01** (2D): generated "feed" with a red detection box tracking the
  tote — same timeline as the 3D scene.
- **Throughput**: step plot of shipped orders.
- **Orders**: markdown table, statuses change as totes progress.
- **Time panel**: scrub it — 3D, feed, plot and table all move together.

## Verified API facts (rerun-sdk 0.47.0, Python 3.14)

Discovered while building this; recorded so the twin phases don't re-derive them:

- `rr.Scalars` (not `Scalar`).
- `Boxes2D(array_format=rr.Box2DFormat.XYWH)` — enum; bare strings raise.
- `ClassDescription(*, info=AnnotationInfo(...))` — 0.47 signature differs from
  older docs (no direct `name=`/`color=` kwargs).
- `script_setup`: default spawns the viewer; `--save` records file-only;
  `--headless` logs only. No `--spawn` flag exists.
- The `rerun` CLI ships inside the venv (`uv run rerun ...`), not on PATH.
- If a viewer already listens on `:9876`, `rerun file.rrd` **streams into it**
  instead of opening a new window (relay model — verified).
- `rrb.DataframeView` exists natively — candidate for ERP list views later.
- `Image(...).compress(jpeg_quality=85)` works out of the box.
