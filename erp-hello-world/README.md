# ERP Hello World (P1)

The ERP → Rerun leg of the twin, proven at hello-world scale: a
simulated ERP export drop is normalized into the canonical event log,
and a Rerun viewer replays that log as orders, moving totes and
throughput — over the real Blender floor from `../blender-hello-world`
when its `run/mesh.npz` exists.

**ERP stays the system of record.** The twin is a read-only projection;
nothing here writes back.

## Quick start

```bash
uv sync

uv run erp-fake       # 1. write the simulated ERP export (run/erp-export.txt)
uv run erp-adapter    # 2. normalize -> canonical log (run/events.jsonl)
uv run erp-hello-world          # 3. replay into the Rerun viewer
uv run erp-hello-world --save run/erp.rrd   # …or record only

uv run pytest         # tests
```

The adapter is idempotent: re-running it against an unchanged export
adds nothing (byte-offset cursor in `run/cursor.json`). Replaced the
export file? `uv run erp-adapter --fresh`.

![ERP Hello World](./assets/erp-hello-world_01.jpg)

![ERP Hello World](./assets/erp-hello-world_02.jpg)

## The loop

```
ERP file drop ──► adapter ──► events.jsonl ──► viewer ──► Rerun
 (pipe-delimited)  normalize    canonical       replay     orders table
                   + cursor     JSONL log       on         unit markers
                   + alerts                     "shift"    throughput/WIP
```

Raw shape (deliberately NOT the canonical schema — normalizing it is
the adapter's job):

```
2026-12-24T09:25:00Z|STAGE_IN|TOTE-00417|order=SO-88123|zone=process|station=station_mixer_01
```

Canonical events follow the small vocabulary in the food-factory-twin
skill (`order.received`, `material.intake`, `unit.stage.enter/exit`,
`order.packed`, `order.shipped`, `alert.raised`). Unknown or malformed
lines become `alert.raised` events with the raw line in `meta` — never
dropped silently, never crash the adapter.

## What this proves

- a file-drop ERP adapter with an idempotent, replayable cursor
- the canonical event schema survives a realistic shift (2 orders,
  3 totes, a temperature alarm, and two bad lines)
- units move between zone anchors in the viewer; shipped orders
  remove their totes; orders/throughput/WIP/alerts update on the
  shared `shift` timeline
- the P0 Blender mesh loads as the floor the units move over

## Out of scope (later steps)

- motion interpolation between zone anchors (events are sparse;
  P2 adds the 2–5 s ease)
- real ERP connectors (DB view / API polling) — the fake export is
  the seam; swap `fake_erp` for a poller, adapter unchanged
- vision-derived unit ids, detection overlays (P1' / P2)

See `MISSION.md` for the plan, verified numbers and success criteria.
