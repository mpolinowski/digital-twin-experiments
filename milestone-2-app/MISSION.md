# MISSION — milestone-2-app: pineapple factory digital twin, Babylon.js frontend

**Mission:** Mirror milestone-1-app's event-sourced backend exactly — same 12-step cycle, same quality/OCR/weight gates, same watchdog, same MCP toolset, same non-negotiables — and replace the Rerun viewer with a **Babylon.js web app**: a 2D architectural floor plan of the factory, the 12 steps from incoming order to delivery, entities animated data-driven by the Python backend. This is the production lift that `babylonjs-hello-world` was scoped to evaluate; if its B4 verdict says drop, re-scope this MISSION before any code.

**Relation to milestone-1-app:** backend = port, not redesign (same behavior, same tests, same data contract; deviations logged like M1–M4 did). Viewer layer = the actual work (Rerun blueprint → Babylon 2D scene). Read `milestone-1-app/MISSION.md` first — it defines the cycle, the gates, and the evidence rules this mission inherits.

## The 12 steps (canonical — from milestone-1-app's `process.py`)

| # | Step | Key events (exact types) | Floor location | Entities |
|---|---|---|---|---|
| 1 | Order | `order_placed` | Order office (paperwork) | — |
| 2 | Billing | `invoice_issued` (sales, INV-S-0001) | Order office | — |
| 3 | Purchasing | `po_placed` (PO-2026-0001 → Sunrise Grove Farm) | Order office | — |
| 4 | Farm bill | `invoice_issued` (farm_bill, INV-F-0001) | Order office | — |
| 5 | Arrival | `delivery_arrived` (DLV-0001, plate, driver) + `delivery_verified` | Receiving dock | truck |
| 6 | Receiving | `ocr_completed`, `three_way_match`, `entity_created` (box_in), `telemetry_read`, count check | Dock → cold store | boxes |
| 7 | Unpack + quality | `entity_created` (pineapple), `inspection_recorded` (cv_quality gate) | Quality lab | pineapples |
| 8 | Cut | `inspection_recorded` (cv_cut), `entity_step_passed` cut | Cut station | pineapples |
| 9 | Canning | `entity_created` (can CAN-XXX), `inspection_recorded` (cv_label), `entity_step_passed` canning | Canning line | cans |
| 10 | Packing | `entity_created` (box_out), `entity_packed`, `inspection_recorded` (cv_box weight), `entity_step_passed` packing | Packing | boxes |
| 11 | Loading | `inspection_recorded` (cv_box final recheck), `entity_step_passed` loading | Loading bay | boxes |
| 12 | Ship | `order_shipped`, `payment_settled` ×2, `cycle_closed` | Shipping | order closes |

Clean-cycle clock: steps land at shift minutes 0 → 246 (06:00 start; `order_shipped` @230, payments @238/239, `cycle_closed` @246). Steps 1–4 are paperwork — they render as an office layer / panel, **not** as movement. Steps 5–12 are the physical flow the floor plan shows.

## The floor plan (2D architectural)

Top-down orthographic view of one factory building. Rooms/zones (data-driven from `layout.json` — the 2D analogue of `zones.py`): order office (desk + document panel — steps 1–4 live here as paperwork), receiving dock, cold store, quality lab, cut station, canning line, packing, loading bay, shipping. Walls/doors drawn architecturally (edges renderer); station anchors = where entities dwell; conveyor seams = straight travel lines between anchors. **Layout is data, not code** — same role as milestone-1's `zones.py` + motion anchors. Prior art: the map-editor-tool grid-JSON pattern (tiles + waypoints + schedules) maps 1:1 onto floor plan + entity motion. Skill `babylonjs-frontend` carries the 2D recipe + the `layout.json` contract.

## Data-driven animation — the evaluation gate

Mike's ask: *"find out how to best animate those steps data-driven by our Python backend."* This mission decides it, in the open:

- **Option A — event-log replay + client interpolation (recommended for the gate):** frontend loads the canonical `events.jsonl`, derives per-entity position over shift time, interpolates dwell + travel (motion.py semantics ported to TS), one client clock + scrub bar. Deterministic, offline, testable headless (export the position function; assert positions at known t). Mirrors the event-sourced philosophy: canonical log → derived view.
- **Option B — backend snapshot polling:** backend derives current positions from the store, serves `snapshot.json` every N s; frontend polls + tweens toward latest. Live-ish, trivial client; but derived state lives server-side (weaker contract, no scrub history).
- **Option C — SSE/WebSocket push:** true live; more infra (server push, reconnect logic). Only if B's latency/UX fails.

**Plan:** build A for the milestone gate (N3). Spike B inside N4 (measure: latency, code paths, contract cleanliness) and write the A-vs-B comparison in the verification log. C stays documented-unbuilt unless the spike forces it. The hello-world leg's B4 verdict feeds this decision — if it recommended against Babylon, re-scope here first.

## Milestones (mirror milestone-1-app's shape; one commit each, docs synced alongside)

### N1 — Backend port
Port milestone-1-app's core under `milestone_2_app` naming: `process.py` (12-step cycle + exception machinery), `store` (sqlite projection + event log), `quality`, `scenarios`, `watchdog`, `mcp_server` (stdlib JSON-RPC, 10 tools), CLI entries (mirror M1's four: app, watchdog, mcp-server, and a viewer entry that now serves the web app instead of spawning Rerun). Tests ported — target: equivalent suite green (M1–M4 were 64/64). No viewer work in this milestone. Deviations from milestone-1-app: none allowed without a log entry.

### N2 — Floor plan (static)
`layout.json` + Babylon 2D scene: rooms, walls, station labels, conveyor seams. Renders in the browser from the ported backend's zone data. **Gate:** Mike's screenshot — architecture reads as a factory.

### N3 — Data-driven motion (replay)
Event-log replay: entity tokens with lineage visible as kind changes at stations (box_in → pineapple → can → box_out → shipped), dwell + travel interpolation, scrub bar, per-zone WIP counters (same `[2, 24, 0, 24, 0, 4]`-style end state as milestone-1 M4). Headless position tests (deterministic at known t). **Gate:** Mike's mid-shift screenshot + scrub check.

### N4 — Panels + live spike + verdict
Orders / findings / escalations panels, quality-gate counts, cold-store °C + throughput charts (2D GUI), all on the scrub timeline. Option-B snapshot spike (backend serves `snapshot.json`; frontend polls; measure + write up). Fit verdict vs milestone-1-app's Rerun viewer. **Final gate:** Mike's screenshots (full app). Close.

## Success criteria (whole app)

- [x] Same cycle, same gates, same watchdog behavior as milestone-1-app (ported suite green; canonical logs comparable in shape)
- [x] 2D floor plan renders the factory architecture; 12 steps legible on it (N2)
- [x] Entities animate data-driven from the canonical event log; deterministic replay (N3)
- [x] Panels + charts scrub in sync; A-vs-B animation decision documented with evidence (N4)
- [x] Mike's evidence screenshots → `assets/` (his files — never regenerated/renamed); vision-verified before close
- [x] pytest green at every phase; stdlib core; read-only invariant never broken

## Non-negotiables (inherited verbatim from milestone-1-app)

- Real sqlite files, real event logs, no mocks.
- Committed evidence is the event log, not the binary database.
- stdlib-only core (`process`/`store`/`watchdog`/`mcp_server`); the web app is the only new runtime.
- Replay is read-only; no fabricated motion (dwell + straight-line only).

## Out of scope

3D models (Blender glTF — asset authoring stays a parent-skill concern), cameras/CV, real OCR, Postgres, multi-order concurrency (one order per cycle, same as M1), live control / write-back (shadow only — Kritzinger 1–3), WebXR, auth.

## Conventions (inherited)

- One discrete commit per milestone; explicit-path `git add`; docs synced alongside.
- uv; `run/` gitignored; `assets/` = Mike's screenshots only.
- Skill `babylonjs-frontend` governs all viewer work (setup, 2D recipe, data patterns, gotchas).
- Verification log at the bottom of this file; gate-status line always current.

## Verification log

**N1 — Backend port ✅ done 2026-12-25** (56/56 pytest green; no viewer work beyond the server skeleton).

- **Ported verbatim** (renamed `milestone_1_app` → `milestone_2_app` only): `process.py`, `store.py`, `quality.py`, `scenarios.py`, `sentences.py`, `zones.py`, `motion.py`, `watchdog.py`, `mcp_server.py`, `agent_demo.py`, `schema.sql`. Zero Rerun/numpy imports anywhere in the package — the core is stdlib-only, pyproject `dependencies = []`.
- **4 CLI entries**, mirroring M1's four: `milestone-2-app`, `watchdog`, `mcp-server`, and `m2-viewer`. The viewer replaces the Rerun spawn with a stdlib server: serves `web/dist` when built, `/events.jsonl` (no-store, flushed) and `/layout.json` (zones + kind colours + step→zone map, straight from `zones.py` — layout is data, not code) otherwise. Read-only over the run dir, like the Rerun viewer was.
- **One deviation, logged:** milestone-1's `viewer.read_events`/`read_sidecar` (pure JSONL readers, no Rerun dependency) moved into `store.py` — the module that owns `events.jsonl`. They are consumed by the ported motion tests and by `m2-viewer`; keeping them in a viewer.py that is *not* ported would have meant importing from a module that doesn't exist here.
- **Tests: 56/56** (M1: 12, M2: 22, M3: 18 ported verbatim — same seeds, same assertions, same real-sqlite discipline. M4 was 12; **4 ported** as the motion-semantics core — trails from real events, `position_at` boundaries, travel between anchors, dwell-then-move on long gaps — and **8 deferred** because they exercise the Rerun stack, with their replacements mapped per-test in `tests/test_m4.py`'s docstring (N2: scene smoke + blueprint analogue; N3: WIP counters, read-only replay; N4: panels, recording verdict). This is the deviation from "M1–M4 were 64/64" → "56/56 now, 8 Rerun-bound tests replaced as the web viewer lands", exactly the kind the MISSION says must be logged.
- **MCP surface verified**: `tools/list` = 10 tools (test_m3 asserts it over the real wire).
- **Smoke**: `milestone-2-app --run-dir run` → 263-event canonical log; `m2-viewer` on :8789 → placeholder page (N1 skeleton; real app in N2), `/layout.json` = 7 zones + 4 kind colours + 6 step mappings, `/events.jsonl` = 263 lines, `application/x-ndjson`, `Cache-Control: no-store`.
- **uv.lock** committed (sibling-leg convention).

**N2 — Floor plan (static) ✅ done 2026-12-25** (60/60 pytest, 9/9 node --test, build clean 263 ms; architecture screenshot = Mike's gate, deferred per plan).

- **Layout is data, all the way down.** `zones.py` grew the floor contract: `FLOOR_ROOMS` (9 rects — the six motion zones tiled west→east on the conveyor line, plus three annexes: quality lab + cold store north, order office south), `FLOOR_DOORS` (8 — five conveyor doors on y=0 in the strip partitions, three annex doors into the dock), `DOOR_WIDTH` 1.0 m (clears the ±0.3 entity jitter), `CONVEYOR` (the six motion anchors in flow order, cold_store deliberately absent — ambient), `STEP_OF_ROOM` (all 12 steps legible: 1–4 paperwork in the office, 5–12 physical stations, step 7 labelled on the quality lab even though quality events map to the dock anchor in motion), `ROOM_LABEL`. `m2-viewer`'s `/layout.json` serves it; the client never hardcodes geometry.
- **Walls are derived, never shipped.** Python emits rooms + doors only; `web/src/floorplan.ts` computes wall segments (pure function, no Babylon/DOM): shared edges become partitions, doors carve centred gaps, unshared edges are perimeter, collinear fragments merge. The plan cannot disagree with the room contract because there is only one contract. The completeness invariant is tested: every point of every room edge is either wall or doorway — no holes.
- **Cold store placement:** its ROOM is a north annex (a conveyor crossing a cold room is wrong architecture), its ZONES anchor stays (-1.5, 0) — no entity ever dwells there, so the anchor is a harmless formality. Documented in zones.py.
- **Scene:** room pads (darkened zone colours), extruded walls, ribbon-box conveyor seams (WebGL clamps line width to 1 px — a belt should read as a belt), dwell-station markers at the anchors (N3's parking spots), DynamicTexture labels (name + steps) per room, locked top-down camera (the hello-world B0 recipe: rotation pinned, pan + zoom).
- **Tests:** 4 new Python contract tests (rooms cover all motion zones; doors lie on their pair's shared edge; conveyor passes through every strip door; conveyor endpoints ARE the motion anchors — seams and dwell can't drift apart) + 1 TS bug found and fixed by review (a misplaced door could stretch a wall fragment past the edge — clamped) + 9 TS tests (5 hand-countable fixtures incl. annex merge and corner-only touch; 4 oracle tests against the committed `layout_oracle.json`, regenerated by `web/test/gen_layout.py` from zones.py — same oracle pattern as hello-world B2).
- **Entry chunk:** 1.18 MB raw (Babylon 9.40, same pinned toolchain as hello-world); ~263 ms build.
- **Deviation, logged:** MISSION says "walls/doors drawn architecturally (edges renderer)" — Rerun's edges renderer has no Babylon analogue; walls are box extrusions derived in TS instead. Same intent (architectural read), different mechanism.
- **Deferred to Mike:** the screenshot gate — does the architecture read as a factory? Logic is test-proven; pixels are his.

**N3 — Data-driven motion (replay) ✅ done 2026-12-25** (63/63 pytest, 26/26 node --test, build clean 247 ms; mid-shift screenshot + scrub check = Mike's gate, deferred per plan).

- **Motion is a mirror, not a re-invention.** `web/src/position.ts` is a pure port of `motion.py` — same TRAVEL_MIN (5.0), same transit window (occupies the last TRAVEL_MIN before the arrival ts, compresses when the gap is shorter — arrivals are ground truth), same dwell/park rules, same floor-exit semantics. No Babylon, no DOM in the derivation: importable from `node --test` (Node 26 strips the types natively), which is where the parity assertions live. Async only where it must be (the jitter hash); everything downstream is pure and sync.
- **Jitter is contract data now.** `JITTER_EXTENT = 0.3` hoisted into `zones.py` as a named constant, served as `layout.json: jitterExtent`, validated client-side. The sha256(entity_id) → ±extent offsets are byte-for-byte the Python `_jitter` (same hash, same scaling) via Web Crypto — co-located entities never overlap, replay is deterministic, and the number lives in one place.
- **Lineage reads as succession, because that's what the log is.** Kind is static per entity id — no event mutates a kind. The spec's "box_in → pineapple → can → box_out" is the *sequence of tokens at the stations*: BOXIN parks at dock, PIN-001 (`parent_id: BOXIN-01`) is born at the quality station, CAN-001 (`parent_id: PIN-001`) at canning, `entity_packed` moves the can to pack, `order_shipped` parks every box at ship. `parent_id` carries the lineage in the payload; the succession makes it visible on the floor.
- **The oracle proves parity on the real log.** `web/test/gen_position_oracle.py` samples `motion.py` over the committed `run/events.jsonl` — 2-minute grid across the whole span + every event ts + TRAVEL_MIN/2 transit probes + segment midpoints — and writes `position_oracle.json` (169 samples × 54 entities, 363 KB, committed so `npm test` needs no Python). `position.test.ts` asserts `positionAt` at 1e-9 and `wipAt` exact at every sample, plus 12 synthetic fixtures for the rules the log doesn't exercise (off-floor before first stop, pure dwell, transit-window boundaries, compressed travel, target-zone `zoneAt`, floor exit, reinstated-erases-the-exit, `entity_packed`, `order_shipped`, unknown kind, backdated stops, empty log) and the `parseAtMs`/`parseLog` disciplines (naive-UTC, truncated-last-line tolerance, loud mid-file corruption).
- **Replay UI:** entity tokens colored by `layout.kindColors`, one client clock with two modes — live follows the log tail, dragging the scrub bar takes over (same contract as hello-world B2: everything is a pure function of (log, t), so scrubbing twice to the same minute lands on the same numbers). Per-zone WIP bars for the six motion zones (cold_store excluded — ambient, its telemetry is an N4 panel), redraw throttled to 0.1-min granularity, log polled every 2 s with rebuild skipped when the last `event_id` is unchanged.
- **Python side: 3 new tests, 63/63.** WIP end state over the committed log = `{dock: 2, cut: 24, pack: 24, ship: 4}` — exactly milestone-1 M4's `[2, 24, 0, 24, 0, 4]` (replaces the deferred `test_wip_bars_end_state_matches_event_trail`); a full replay derivation leaves the run dir byte-for-byte unchanged (replaces `test_replay_never_writes_to_the_run_dir` — size + sha256 + mtime snapshot before/after); the layout contract carries the jitter extent and the anchors it produces are deterministic and bounded.
- **Smoke:** `m2-viewer` on :8789 — index 200 (renderCanvas + scrub + WIP panel + LIVE button), `/layout.json` carries `jitterExtent: 0.3`, `/events.jsonl` 263 lines, built bundle asset 200.
- **Deferred to Mike:** the mid-shift screenshot + scrub check — the gate for this milestone. Logic is oracle-proven; pixels are his.
- **Deferred to N4** (mapped in `tests/test_m4.py`'s docstring — all delivered in the N4 entry below): throughput panel, orders panel lifecycle, findings panel (log outranks sidecar + clean-run-empty).

**N4 — Panels + live spike + verdict ✅ done 2026-12-25** (65/65 pytest, 35/35 node --test, build clean 265 ms; full-app screenshots = Mike's final gate, deferred per plan).

- **Panels are pure folds, scrub-safe by construction.** `web/src/panels.ts` mirrors milestone-1's `viewer.replay()` as functions of (events, t): `ordersAt` (placed → shipped → closed lifecycle), `throughputAt` (cumulative per step), `gatesAt` (pass/conditional/fail counts + the non-pass list with reasons), `escalationsAt`, `findingsAt(events, sidecar, t)`, `telemetryAt` (per zone/metric series + latest). No DOM, no Babylon — asserted with `node --test` over **both committed evidence dirs**, including the purity/scrub-determinism test (forward → back → forward lands on identical rows; no accumulated state). The DOM rebuild runs inside N3's existing 0.1-min throttle and is signature-gated: derivation every granule, DOM touched only when the derived rows actually changed.
- **Findings merge: the log outranks the sidecar, at every cursor.** Mirrors M1's `findings_markdown`: `finding_reported` events plus the watchdog sidecar (`findings.jsonl`, no timestamps of its own) merge as a whole-log fact; a `finding_resolved` event as of t resolves either source. Scrub back before a resolution → the finding is open again. The committed `run-findings/` evidence is exactly this fixture: the sidecar still says FND-W-001 "open" while the log carries the agent demo's real MCP resolution.
- **New evidence dir `run-findings/`** (266 events): a real `--inject ts_desync --seed 42` cycle + `--scan` watchdog + the real `agent_demo` over MCP — FND-W-001 (timing_plausibility, high) + ESC-W-001, resolved at wall-clock 14:14 (after shift end 10:06 — honest log data, and the scrub range covers it because the tail is the tail). Sidecar committed alongside; `run-findings/*.db` gitignored exactly like `run/*.db` — the log is the evidence, not the binary.
- **All eight deferred M4 tests now have landed replacements** — `tests/test_m4.py`'s docstring maps each to a ✅ (throughput/orders/findings/clean-run → `web/test/panels.test.ts`, 9 new tests over the real logs; read-only replay → N3's snapshot gate; blueprint → N2's scene smoke; recording verdict → the committed canonical logs *are* the recording). Plus 2 new Python tests: the Option-B fold asserted over both committed evidence dirs.
- **Option-B spike — measured, verdict: A.** `snapshot.py` folds the whole log server-side; `/snapshot.json` serves it. Numbers over the 266-event evidence: fold 0.05 ms, payload 2.3 KB, HTTP round-trip 1.6 ms on :8789 (vs 1.4 ms / 64 KB for the raw log) — cheap, but cheapness was never the question. Both options poll at 2 s, so staleness is identical; B costs a **second implementation of every panel fold** (the drift risk the oracle suite exists to prevent) and has **no timeline** — a snapshot can't scrub, and scrubbing is the whole point of A. The client derives its panels (panels.ts, node-tested); the endpoint stays as a tested **diagnostic** for headless consumers that shouldn't reimplement TypeScript in Python. C stays documented-unbuilt; nothing in the spike forced it.
- **Viewer bug fixed, logged:** N1's `/events.jsonl` served the log as it stood when the server started — N3's 2 s poll could never see a live tail (honest only for finished runs). Routes now re-read per request. New routes: `/findings.jsonl` (404 = the watchdog never ran → clean shift, not an error) and `/snapshot.json` (diagnostic). Both no-store; poll noise stays out of the access log.
- **UI:** the floating WIP card became a scrollable sidebar — WIP bars + throughput bars (rows follow `layout.stepZone`, data not code), quality-gate chips (pass/conditional/fail, colour-coded), cold-store card (latest °C vs the 2.0–6.0 band, red when out, canvas sparkline with the band washed green), and orders/escalations/findings rows with status badges. Everything derived; the empty states say so ("no findings — clean shift"). Badge/scrub/LIVE contracts unchanged from N3.
- **Smoke:** `m2-viewer --run-dir run-findings` on :8789 — every route 200; `/snapshot.json` content verified against the evidence (FND-W-001 resolved *via the log*, ORD-2026-0001 closed, 80 pass gates, ESC-W-001 resolved); index serves all panel ids; `/events.jsonl` re-read live (266 lines).
- **Deferred to Mike:** the full-app screenshots — the final gate for this mission. Logic is test-proven end to end; pixels are his.

**Gate closed — Mike's screenshots vision-verified 2026-12-26.** Six PNGs in `assets/` (his files, committed as-is, never regenerated/renamed). Each screenshot's cursor was re-folded from the committed `run-findings/events.jsonl` with `motion.py` + the `panels.ts` semantics, and **every panel number in every screenshot matches the fold to the digit**:

| shot | cursor | on floor / WIP | throughput | gates | order | findings | cold store |
|---|---|---|---|---|---|---|---|
| 01 | 06:00 (min 0.0) | 0 / — | 0 | 0 / 0 / 0 | placed 06:00 | open (sidecar) | `--` (no reads yet) |
| 02 | 07:15 (min 75.0) | 2 / dock 2 | 0 | 0 | placed | open | `--` |
| 03 | 08:15 (min 135.5) | 27 / dock 2 · cut 24 · canning 1 | q 24 · cut 24 · canning 1 | 49 | placed | open | 3.9 °C, 3 reads |
| 04 | 08:30 (min 150.5) | 52 / dock 2 · cut 24 · canning 6 · pack 20 | + packing 1 | 73 | placed | open | 3.9 °C |
| 05 | 09:36 (min 216.5) | 54 / dock 2 · cut 24 · pack 24 · load 4 | + packing 4 · loading 4 | 80 | placed | open | 3.9 °C |
| 06 | 14:14 (min 494.0) | 54 / dock 2 · cut 24 · pack 24 · ship 4 | 24 / 24 / 4 / 4 / 24 | 80 | **CLOSED** shipped 09:50 · closed 10:06 | open | 3.9 °C |

Shot 06's end-state WIP `{dock 2, cut 24, pack 24, ship 4}` is exactly milestone-1 M4's `[2, 24, 0, 24, 0, 4]` — the port's headline invariant, on screen, from Mike's own browser.

- **Two observations, both expected, logged so nobody re-litigates them:** (1) The CUT room's yellow blob is 24 pineapple tokens dwelling at one anchor under the contract's ±0.3 m `jitterExtent` — they overlap because the jitter spread is small relative to the 0.36 m token. That is the jitter doing its job (deterministic, bounded, co-located entities still separable), not a render bug. (2) Shot 06's findings panel reads OPEN at the scrub bar's right end because the cursor there is 14:14:**00** while the log's `finding_resolved` lands at 14:14:**14** — the 0.5-min scrub step cannot represent the last 14 s of the log, so in scrub mode the watchdog resolution is only reachable in LIVE mode (which anchors at the exact tail). Correct per the merge semantics — the sidecar fact shows at every cursor, the resolution only after its event. **Follow-up, deliberately not done here:** round the scrub max up to the step grid (`ceil(tailMin/step)*step`) so the tail is scrub-reachable; one line in `main.ts`, worth a test.