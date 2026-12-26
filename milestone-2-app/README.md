# Milestone-2 App — Pineapple factory digital shadow (Babylon.js web viewer)

**Status: N1–N4 complete — all gates passed; evidence committed (code + Mike's screenshots).**

One order flows through a pineapple factory — receiving, cold store, cut,
canning, packing, loading — with full lineage, count reconciliation, quality
gates, an exception loop that pages a human, a read-only watchdog that catches
what per-step gates structurally cannot, and a hand-rolled MCP tool surface an
agent can investigate with. The backend is a **port of milestone-1-app** —
same 12-step cycle, same tests, same data contract, same non-negotiables — and
the Rerun projection is replaced by a **Babylon.js 2D web app**: an
architectural floor plan, data-driven entity replay on a scrub timeline, and
DOM panels for WIP, throughput, quality gates, cold-store telemetry, orders,
findings and escalations.

On Kritzinger's ladder this is a **digital shadow**: automated
physical-to-virtual, no virtual-to-physical. Read-only is a design stance —
the viewer never writes, the twin is a projection, not a control plane.

Stdlib-only Python core; the web app is the only new runtime and it lives in
npm land (Vite + TypeScript, Babylon.js 9.40 pinned). No mocks, anywhere:
real sqlite files, real event logs, real stdio subprocesses in the tests.

## Quickstart

```sh
uv sync

# clean cycle into ./run
.venv/bin/milestone-2-app --run-dir run

# cross-step injection: every per-step gate passes, watchdog catches it
.venv/bin/milestone-2-app --inject ts_desync --seed 42 --run-dir run-findings --scan

# agent loop: spawn the real MCP server, investigate a watchdog finding,
# record the human resolution, verify closure in the store of record
.venv/bin/python -m milestone_2_app.agent_demo --run-dir run-findings

# standalone MCP server (stdio, newline-delimited JSON-RPC 2.0)
.venv/bin/mcp-server --run-dir run-findings

# web viewer: build once (Vite), then serve dist + the canonical log
cd web && npm install && npm run build && cd ..
.venv/bin/m2-viewer --run-dir run-findings                # :8000, opens a tab
.venv/bin/m2-viewer --run-dir run-findings --port 8789 --no-browser   # headless

# tests
.venv/bin/python -m pytest tests/ -q        # 65 tests, no mocks
cd web && npm test                          # 35 headless TS tests (node --test)
```

## Architecture

![milestone-2-app architecture — the milestone-1 backend ported as-is feeding the canonical event log, a read-only watchdog writing the findings sidecar, the MCP + agent layer, and the stdlib HTTP server serving the Babylon.js 2D web viewer](./assets/milestone-2-app_architecture.png)

The whole shadow in one picture: the milestone-1 backend ported as-is feeds
the canonical log, the stdlib HTTP server tails it to the Babylon.js web app,
and the read-only twin renders the floor plan with scrub + LIVE — no V2P,
ever.

**The event log is canonical; SQL is a projection.** Same discipline as
milestone-1-app: every business fact is an event appended to `events.jsonl`,
projected into `plant.db` with the `event_id` that created it. Replaying the
log into a fresh database reproduces the store of record row-for-row — proven
by test, and why the `.db` files are gitignored while the logs are committed
evidence. The web app never writes: it reads `/layout.json`, `/events.jsonl`
and `/findings.jsonl` and renders.

### Python (`src/milestone_2_app/`)

| Module | Role |
| --- | --- |
| `process.py` | the 12-step cycle: entities, counts, inspections, gates, exceptions (ported) |
| `quality.py` | deduction model → score → band (pass ≥ 7.0, conditional ≥ 5.0, fail) |
| `scenarios.py` | seeded data factory; `clean` + per-step injections + 2 cross-step |
| `store.py` | single write path: events.jsonl + deterministic SQL projection |
| `watchdog.py` | read-only cross-step checks → findings sidecar + escalation events |
| `sentences.py` | violation → (sentence, first-inspection-action) routing table |
| `mcp_server.py` | hand-rolled stdio MCP, exactly 10 tools, result caps |
| `agent_demo.py` | the agent loop, end-to-end, against the real server |
| `motion.py` | honest entity motion from the log — dwell + straight-line between zone anchors, nothing fabricated |
| `zones.py` | zone anchors + the 2D floor-layout contract (`FLOOR_ROOMS`/`FLOOR_DOORS`, `JITTER_EXTENT`) |
| `viewer.py` | HTTP server: `web/dist` + `/layout.json`, `/events.jsonl` (re-read per request — true live tail), `/findings.jsonl`, `/snapshot.json` |
| `snapshot.py` | server-side fold — kept as a tested diagnostic for headless consumers, not a render path |

### Web (`web/src/`)

| Module | Role |
| --- | --- |
| `layout.ts` | the `layout.json` contract — zones, anchors, step zones, jitter extent |
| `floorplan.ts` | wall derivation: rooms + doors → wall segments (pure, no Babylon/DOM) |
| `position.ts` | TS mirror of `motion.py` — deterministic SHA-256 jitter, byte-identical to Python |
| `panels.ts` | pure folds of (events, t): orders, WIP, throughput, gates, telemetry, findings, escalations |
| `log.ts` | log fetch + live-tail polling |
| `main.ts` | scene, entity tokens, scrub bar, LIVE mode, DOM panel wiring |

## The viewer — the actual work (N2–N4)

- **Layout is data, not code.** Python emits rooms and doors only; walls are
  *derived* in TypeScript (pure function, tested headless). The floor plan
  cannot drift from the layout contract — it is the layout contract.
- **Jitter is contract data.** Co-located entities separate under a
  deterministic ±0.3 m offset (`JITTER_EXTENT`, served in `layout.json`). TS
  reproduces Python's jitter byte-for-byte via async SHA-256 — same anchor,
  same spread, both sides, forever.
- **One clock, two modes.** The scrub bar steps 0.5 min over the committed
  log; LIVE mode polls the tail every 2 s, skips the rebuild when the last
  `event_id` is unchanged, and re-anchors to the true tail on LIVE.
- **Panels are pure functions of (events, t)** — scrub-safe by construction.
  DOM rebuilds are throttled to 0.1-min granularity and signature-gated.
- **A-vs-B verdict: A.** Client-side replay from the canonical log (Option A)
  and backend snapshot polling (Option B) both poll at 2 s, so staleness is
  identical; B has no scrub timeline and adds a second implementation that can
  drift. `/snapshot.json` stays as a tested diagnostic. Full evidence in
  `MISSION.md`'s verification log.

## The watchdog & agent loop (ported as-is)

Per-step gates check one entity at one step; some failures only exist
*across* steps or entities. The watchdog runs four read-only SQL checks over
the store of record and never writes the log: **count_reconciliation**,
**lineage_completeness**, **timing_plausibility**, **telemetry_quality_correlation**.
Findings land in the `findings.jsonl` sidecar (the agent's only write path)
and page a human via `escalation_opened` events. The MCP surface is exactly
10 tools — 8 SELECT-only reads, 2 writes (`report_finding`,
`resolve_escalation`). Behavior is identical to milestone-1-app — same
scenarios, same findings, same tests — which is the point of a port:

| Scenario | Passes per-step gates? | Caught by |
| --- | --- | --- |
| `clean` | yes | nothing (watchdog silent) |
| per-step injections | no — trip their gate | the step that owns it |
| `ts_desync` | **yes** — counts reconcile, can passes its band | watchdog `timing_plausibility` |
| `cold_drift` | **yes** — stays inside the 2.0–6.0 °C window | watchdog `telemetry_quality_correlation` |

## Evidence (committed)

| Dir | Run | Events | Finding |
| --- | --- | --- | --- |
| `run/` | clean | 263 | none |
| `run-findings/` | `ts_desync --seed 42` + watchdog + agent demo | 266 | FND-W-001 timing_plausibility (high) → resolved by human via MCP; the sidecar stays `open` — the log-beats-sidecar fixture |

## Screenshots — Mike's, vision-verified against the log fold

Each shot's cursor was re-folded from the committed `run-findings/events.jsonl`
with `motion.py` + the `panels.ts` semantics; every panel number in every
screenshot matches the fold to the digit (verification table in `MISSION.md`).
Committed as his files, as-is — never regenerated or renamed.

![06:00 — shift start: empty floor, order placed, finding already open](./assets/Digital_Shadow_Industrial_AI_01.png)

06:00 — shift start. The floor is empty and every counter reads zero, but the
panels are not empty by accident: ORD-2026-0001 is PLACED, and the watchdog
finding FND-W-001 is already OPEN — the sidecar is a whole-log fact by
contract, visible from every cursor. The cold store shows `--` because the
first telemetry read hasn't happened yet.

![07:15 — two inbound boxes parked at the dock](./assets/Digital_Shadow_Industrial_AI_02.png)

07:15 — the two inbound boxes (BOXIN-01/02) are parked at the receiving dock,
WIP dock 2. Nothing else has moved; the shift is pre-unpack.

![08:15 — cut in progress, first can through the line](./assets/Digital_Shadow_Industrial_AI_03.png)

08:15 — cutting is underway: 24 pineapples at the cut anchor, first can at
the canning line, gates 49 (quality 24 + cut 24 + canning 1). Cold store
3.9 °C from three reads, inside the 2.0–6.0 gate band. The yellow blob at CUT
is the jitter contract doing its job — 24 tokens dwelling at one anchor under
a ±0.3 m spread overlap; the numbers are the evidence, not the pixels.

![08:30 — the canning→packing handoff mid-flow](./assets/Digital_Shadow_Industrial_AI_04.png)

08:30 — mid-flow handoff: 6 cans at the canning line, 20 waiting at pack,
first box packed, gates 73. 52 units on the floor — the count reconciles at
every cursor, which is exactly what the watchdog checks and the panels show.

![09:36 — full floor, all 80 gates passed, order not yet shipped](./assets/Digital_Shadow_Industrial_AI_05.png)

09:36 — all 54 units on the floor: dock 2, cut 24, pack 24, loading bay 4.
All 80 quality gates pass. The order is still PLACED — it ships at 09:50, so
a CLOSED badge here would be a lie the log doesn't support.

![14:14 — log tail: order closed, end-state WIP, the honest OPEN finding](./assets/Digital_Shadow_Industrial_AI_06.png)

14:14 — the log tail. The order is CLOSED: shipped 09:50, cycle closed 10:06.
End-state WIP is {dock 2, cut 24, pack 24, ship 4} — the same end-state bars
as milestone-1's M4 gate, on screen, derived from the canonical log. One
honest wart, documented: the findings panel reads OPEN at this cursor because
the cursor is 14:14:00 while the `finding_resolved` event lands at 14:14:14 —
the 0.5-min scrub step cannot represent the last 14 seconds. LIVE mode
anchors at the exact tail and shows RESOLVED. (`MISSION.md` tracks the
follow-up: round the scrub max up to the step grid.)

## Conventions

- **Stdlib-only core** — the app core (process, store, watchdog, mcp_server,
  viewer) has zero runtime dependencies; the web app is the only new runtime
  and lives in npm land — the engine never imports it.
- **Committed evidence is the event log** — `events.jsonl` + `findings.jsonl`
  are the canonical record; `plant.db` is a derived projection, rebuildable by
  replay, and gitignored — as are `web/dist` and `web/node_modules`.
- **No mocks** — tests run the real engine against real sqlite/log files; the
  MCP e2e test spawns a real subprocess server. TS tests assert pure mirrors
  against committed JSON oracles dumped from the Python reference
  (1e-9 tolerance, `node --test`, zero test-framework deps).
- **Babylon deep-path imports only** — `@babylonjs/core/...` `.js` paths,
  never the `MeshBuilder` aggregate.
- **The watchdog never writes the log** — its outputs are sidecar findings +
  `escalation_opened` events; process findings arrive as `finding_reported`
  events only.
- **Humans approve every resolution** — `resolve_escalation` is the only path
  that closes an escalation, and it is recorded.
- **Screenshots are Mike's files** — committed as-is, never regenerated,
  renamed or "cleaned up".

## Tests

```
tests/test_m1.py    process core, schema, replay determinism, lineage
tests/test_m2.py    quality gates, exception loop, pool identity, injections
tests/test_m3.py    cross-step watchdog, MCP surface + caps, resolution
                    lifecycle, replay determinism, stdio e2e
tests/test_m4.py    viewer routes, snapshot fold (log-beats-sidecar),
                    read-only invariant — plus the docstring mapping every
                    deferred milestone-1 M4 viewer test to its replacement
web/test/           floorplan wall derivation, layout + position oracles
                    (committed JSON dumps from the Python reference),
                    panels — purity + scrub determinism over both evidence
                    dirs
```

Run: `.venv/bin/python -m pytest tests/ -q` → **76 passed**.
`cd web && npm test` → **43 passed**; `npm run build` → clean.
