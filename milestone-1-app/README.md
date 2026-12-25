# milestone-1-app — pineapple factory digital twin (event-sourced)

**Status: M1–M3 complete · M4 (live Rerun viewer) next.**

One order flows through a pineapple factory — receiving, cold store, cut,
canning, packing, loading — with full lineage, count reconciliation, quality
gates, an exception loop that pages a human, a read-only watchdog that catches
what per-step gates structurally cannot, and a hand-rolled MCP tool surface an
agent can investigate with. Every resolution is approved by a human and
recorded as an event.

Stdlib only. No mocks, anywhere: real sqlite files, real event logs, real
stdio subprocesses in the tests.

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

# tests
.venv/bin/python -m pytest tests/ -q        # 52 tests, no mocks
```

## Architecture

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

## Conventions

- **Stdlib only** — no runtime dependencies; `uv` is for the dev env only.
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
tests/test_m1.py   12   process core, schema, replay determinism, lineage
tests/test_m2.py   22   quality gates, exception loop, pool identity, injections
tests/test_m3.py   18   cross-step watchdog, MCP surface + caps, resolution
                        lifecycle, replay determinism, stdio e2e
```

Run: `.venv/bin/python -m pytest tests/ -q` → **52 passed**.

## Next: M4

Live Rerun view — Floor tab (zones + entity motion from events) and ERP tabs
(orders, gates, findings, telemetry), replay from `events.jsonl`, `rrd verify`
clean, Mike's evidence screenshots. See `MISSION.md` → `### M4`.