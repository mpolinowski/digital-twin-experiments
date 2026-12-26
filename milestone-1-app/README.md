# Milestone-1 App — Pineapple factory digital twin (event-sourced)

**Status: M1–M4 complete — all gates passed; evidence committed (code + Mike's screenshots).**

One order flows through a pineapple factory — receiving, cold store, cut,
canning, packing, loading — with full lineage, count reconciliation, quality
gates, an exception loop that pages a human, a read-only watchdog that catches
what per-step gates structurally cannot, and a hand-rolled MCP tool surface an
agent can investigate with. Every resolution is approved by a human and
recorded as an event. A Rerun live view replays the whole shift — floor
motion, orders, WIP, telemetry, findings — from that same canonical log.

Stdlib-only core; the viewer layer adds `rerun-sdk` + `numpy`. No mocks,
anywhere: real sqlite files, real event logs, real stdio subprocesses in
the tests.

## Quickstart

```sh
uv sync

# clean cycle into ./run
.venv/bin/milestone-1-app --run-dir run

# cross-step injection: every per-step gate passes, watchdog catches it
.venv/bin/milestone-1-app --inject ts_desync --run-dir run-m3 --scan
.venv/bin/milestone-1-app --inject cold_drift --run-dir run-m3-cold --scan

# agent loop: spawn the real MCP server, investigate a watchdog finding,
# record the human resolution, verify closure in the store of record
.venv/bin/python -m milestone_1_app.agent_demo --run-dir run-m3

# standalone MCP server (stdio, newline-delimited JSON-RPC 2.0)
.venv/bin/mcp-server --run-dir run-m3

# live view: replay the canonical log into Rerun (Floor + ERP tabs)
.venv/bin/m1-viewer --run-dir run-m3

# …or record only, then verify
.venv/bin/m1-viewer --run-dir run-m3 --save run-m3/view.rrd --headless
.venv/bin/rerun rrd verify run/view.rrd run-m3/view.rrd

# tests
.venv/bin/python -m pytest tests/ -q        # 64 tests, no mocks
```

## Architecture

![milestone-1-app architecture — scenario engine driving the 12-step cycle into the canonical event log and SQL projection, a read-only watchdog feeding findings to the 10-tool MCP server and agent demo, and the Rerun viewer replaying the log as the twin](./assets/milestone-1-app_architecture.png)

The whole plant in one picture: seeded scenarios drive the engine, every
business fact lands in the canonical log, the watchdog scans it read-only,
agents interrogate it over MCP, and the Rerun viewer replays it as the twin.

**The event log is canonical; SQL is a projection.** Every business fact is an
event appended to `events.jsonl`; every event is projected into `plant.db`
with the `event_id` that created it. Replaying the log into a fresh database
reproduces the store of record row-for-row — proven by test, and why the
`.db` files are gitignored while the logs are committed evidence.

| Module | Role |
| --- | --- |
| `process.py` | the 12-step cycle: entities, counts, inspections, gates, exceptions |
| `quality.py` | deduction model → score → band (pass ≥ 7.0, conditional ≥ 5.0, fail) |
| `scenarios.py` | seeded data factory; `clean` + 5 per-step injections + 2 cross-step |
| `store.py` | single write path: events.jsonl + deterministic SQL projection |
| `watchdog.py` | read-only cross-step checks → findings sidecar + escalation events |
| `sentences.py` | violation → (sentence, first-inspection-action) routing table |
| `mcp_server.py` | hand-rolled stdio MCP, exactly 10 tools, result caps |
| `agent_demo.py` | the agent loop, end-to-end, against the real server |
| `viewer.py` | Rerun replay: Floor tab (zones + entity motion) + ERP tabs (orders, WIP, telemetry, findings) |
| `motion.py` | honest entity motion from the log — dwell + straight-line between zone anchors, nothing fabricated |
| `zones.py` | zone anchors: dock, cold store, cut, canning, pack, load, ship |

## The watchdog (M3's point)

Per-step gates check one entity at one step. Some failures only exist
*across* steps or entities — so the watchdog runs four read-only SQL checks
over the store of record and never writes the log:

1. **count_reconciliation** — every boundary still balances
2. **lineage_completeness** — no orphaned children, no broken parents
3. **timing_plausibility** — e.g. a can canned *before* its fruit was cut
4. **telemetry_quality_correlation** — e.g. cold-store warming ↔ quality drift

Findings land in the `findings.jsonl` sidecar (the agent's only write path)
and page a human via `escalation_opened` events. Dedup: once per
(kind, subject), ever — a resolved finding is never re-reported.

## Scenarios

| Scenario | Passes per-step gates? | Caught by |
| --- | --- | --- |
| `clean` | yes | nothing (watchdog silent) |
| M2 injections (`discolouration_lot`, `cut_binary`, `can_label`, `box_gate`, `ocr_confidence`, `cold_chain`) | no — trip their gate | the step that owns it |
| `ts_desync` | **yes** — counts reconcile, can passes its band | watchdog `timing_plausibility`: CAN-003 canned 4 min before PIN-003's cut |
| `cold_drift` | **yes** — 3.8→5.7 °C stays inside the 2.0–6.0 window, drift units score 9.0 pass | watchdog `telemetry_quality_correlation`: warming ↔ 6 discolouring units |

## MCP tool surface (10 tools)

8 read — `get_entity`, `get_lineage`, `get_inspections`, `get_inspection`,
`get_counts`, `get_escalations`, `get_findings`, `get_telemetry` — all
SELECT-only by construction, result-capped (default 200, hard cap 1000,
`truncated` flag on every list result).

2 write — `report_finding` (appends to the sidecar, mirrors into SQL, never
touches the event log) and `resolve_escalation` (the human decision:
`escalation_resolved` event, plus `finding_resolved` when the escalation
carries a finding — one decision closes both rows).

## Evidence (committed)

| Dir | Run | Events | Finding |
| --- | --- | --- | --- |
| `run/` | clean (M2 engine) | 263 | none |
| `run-m2/` | `discolouration_lot` | 369 | pool reorders, human-adjudicated |
| `run-m3/` | `ts_desync` + watchdog + agent demo | 266 | FND-W-001 timing_desync (high) → resolved by human via MCP |
| `run-m3-cold/` | `cold_drift` + watchdog | 264 | FND-W-001 telemetry_quality_drift (medium) → left open for the human |

![M4 gate — Floor tab at shift end: zones, entity dots, orders, findings](./assets/digital-twin-milestone1_01.jpg)

M4 gate — Floor tab. All seven zone pads labeled; entity dots appear only in the four zones holding inventory at shift end (dock, cut, pack, ship) and are absent from cold store, canning and loading — consistent with the `[2, 24, 0, 24, 0, 4]` WIP bars on the ERP tab (dots sharing an anchor overlap into a few pixels; the numbers are the evidence). The Orders panel shows ORD-2026-0001 closed; Findings shows FND-W-001 RESOLVED with its evidence refs — the log-beats-sidecar merge on screen — beside ESC-W-001 (high, CAN-003, timing_plausibility). Every `erp/` stream in the tree carries data ticks: the canonical log drives the whole view.

![M4 gate — ERP tab: WIP bars, quality gates, telemetry and throughput](./assets/digital-twin-milestone1_02.jpg)

M4 gate — ERP tab. WIP bars at the end-state heights; quality gates "pass 80 · conditional 0 · fail 0 — all inspections passed"; cold-store °C against the 2–6 gate window and cumulative throughput per step render on the same timeline. Known deviation, documented in MISSION: at the captured cursor the two line charts are empty — the `TimeSeriesView` pinning kwarg is a silent no-op in rerun-sdk 0.47, so they fall back to the ~1-minute window around the cursor. Data arrival is proven independently (stream ticks in the Floor shot, 64/64 tests asserting exact values); the `overrides={entity_path}` fix path is tracked as follow-up.

## Conventions

- **Stdlib-only core** — the app core (process, store, watchdog, mcp_server)
  has zero runtime dependencies; the viewer layer adds `rerun-sdk` +
  `numpy` for replay only — the engine never imports them.
- **Recordings are not evidence** — `.rrd` files are derived artifacts,
  rebuildable from the canonical log (`m1-viewer --save`) and gitignored,
  like `plant.db`. The committed visual evidence is Mike's screenshots in
  `assets/`.
- **No mocks** — tests run the real engine against real sqlite/log files;
  the MCP e2e test spawns a real subprocess server.
- **Committed evidence is the event log** — `events.jsonl` + `findings.jsonl`
  are the canonical record; `plant.db` is a derived projection, rebuildable
  by replay, and gitignored.
- **The watchdog never writes the log** — its outputs are sidecar findings +
  `escalation_opened` events; process findings arrive as `finding_reported`
  events only.
- **Humans approve every resolution** — `resolve_escalation` is the only path
  that closes an escalation, and it is recorded.

## Tests

```
tests/test_m1.py   19   process core, schema, replay determinism, lineage;
                        store durability (torn tail, corrupt replay, drift)
tests/test_m2.py   22   quality gates, exception loop, pool identity, injections
tests/test_m3.py   22   cross-step watchdog, MCP surface + caps, resolution
                        lifecycle, replay determinism, stdio e2e; ID-collision
                        and wire-hardening cases
tests/test_m4.py   12   viewer replay, entity motion, panels, read-only
                        invariant, headless recording + rrd verify
```

Run: `.venv/bin/python -m pytest tests/ -q` → **75 passed**.

## M4 — live view (built; gate passed — evidence above)

`m1-viewer --run-dir run-m3` replays the canonical log into Rerun:
**Floor tab** — zone pads, labeled anchors, conveyor seams, entity motion
from events — plus Orders / Findings / Escalations panels; **ERP tab** —
cold-store °C against the 2–6 gate window, cumulative throughput per
step, WIP bars, quality gates. Both committed runs record + verify clean
(`run/view.rrd`, `run-m3/view.rrd` — gitignored, rebuildable). The
findings panel merges process `finding_reported` events with the
watchdog sidecar; the log's `finding_resolved` outranks the sidecar's
status. Gate passed 2026-12-25: Mike's screenshots in `assets/`,
vision-verified against the criteria (embedded above). See
`MISSION.md` → `### M4`.
