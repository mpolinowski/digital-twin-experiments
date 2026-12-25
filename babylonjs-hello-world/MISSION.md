# MISSION — babylonjs-hello-world

**Mission:** Prove the web loop — Python data → browser render (Babylon.js) → interactive timeline → deterministic replay — on this machine, using the same de-risking role rerun-hello-world played for the Rerun viewer, with the frontend replaced by a web-based one. The point is to judge whether Babylon.js fits as the production twin frontend *before* it gets lifted into milestone-2-app.

**Parent project:** `creating-a-digital-twin` (Hermes skill). Sibling legs: `rerun-hello-world` (proven viewer loop — this MISSION's structural template), `erp-hello-world` (data-contract patterns), `milestone-1-app` (the twin itself, Rerun viewer). Babylon.js knowledge: skill `babylonjs-frontend` (distilled patterns + curated reference pack).

**Twin vocabulary:** same DTS slots as rerun-hello-world — data pipeline (slot 4) + non-expert visualization (slot 6). The canonical event log stays the source of truth; the browser is a derived view over it. Kritzinger level: this leg is a **digital shadow** (replay only, no live data) — the live question (snapshot polling vs push) gets one paragraph in the B4 verdict, no implementation.

## Ground-truth facts (verified 2026-12-25)

1. Node **v26.14.0** + npm **11.21.3** available (mise) — Vite/TS route viable; CDN single-file fallback also works. Neither needs installing.
2. Scaffold exists: `pyproject.toml` declares `babylonjs-hello-world = "babylonjs_hello_world:main"` (uv_build, src layout, Python ≥ 3.14, deps empty). `src/babylonjs_hello_world/` is empty — B0 fills it in.
3. `rerun-hello-world/MISSION.md` is the structural template (H0–H3, all ✅): mirror its step-table + success-criteria shape; replace Rerun with Babylon. Its README shape is the README template too.
4. `milestone-1-app/src/milestone_1_app/motion.py` is the interpolation reference: dwell + straight-line travel, `TRAVEL_MIN`, `parse_ts` → naive UTC. Port the *semantics* to TS, not the code.
5. Babylon.js 8 skill pack: skill `babylonjs-frontend` — `references/` holds core-concepts, meshes, materials, gui, animation-loading, performance, procedural-parametric-modeling, doc-urls, plus `twin-data-patterns.md` (data contracts, replay/polling shapes, 2D camera, thin instances).
6. Event-log shape (from milestone-1-app `run/events.jsonl`): one JSON object per line — `at` (naive UTC ISO), `event_id` (EV-NNNNNN), `type`, `payload`. Clean + anomaly shift = 266 events. The web frontend consumes this shape or a toy subset of it (B1 uses 3 totes — same fictional flow as rerun-hello-world: receiving → cold_store → process → pack → ship).
7. Visual gate on this machine = Mike's eyes / screenshots (the agent harness has no GUI browser). Same rule as every leg: screenshots → `assets/`, never regenerated/renamed.

## Hello-world plan

| Step | What | Verify by | Status |
|---|---|---|---|
| **B0 — Env** | Pick the frontend shape (recommendation: Vite + TS in `web/`; fallback: CDN single HTML — decide and note why). Install `@babylonjs/core` (+ `@babylonjs/gui` if panels go that route). Python side stays stdlib (serves `web/` + emits data from the uv entry point). | Spinning Babylon scene renders in the browser; `npm run build` (if Vite) clean; console empty | ✅ 2026-12-25 — build clean; visual pass = Mike |
| **B1 — First scene** | 3 totes walk the toy factory flow (receiving → cold_store → process → pack → ship). Python emits snapshot/event JSON per tick; browser renders zones (ground pads + labels) + moving totes on a shared clock. | Totes visibly move between zones; zone labels render; console clean — Mike's eyes | ✅ 2026-12-25 — headless-verified; visual pass = Mike |
| **B2 — Record & replay** | Canonical append-only JSONL log (Python writes; `run/` gitignored). Frontend loads the log, derives per-tote positions, interpolates (dwell + travel — motion.py semantics), scrub bar drives one client clock. | Scrub back and forth: motion identical every time; position function is pure (exported, assertable headless if cheap) | ✅ 2026-12-25 — 13/13 headless tests incl. Python-oracle parity; visual pass = Mike |
| **B3 — Panels** | Order table + throughput scalars + cold-store °C line on the *same* timeline (GUI AdvancedDynamicTexture or DOM overlay — decided in B0, reason noted). | Scrub moves scene + all panels in sync; values match the log | ✅ 2026-12-25 — 18/18 headless tests; sync is structural; visual pass = Mike |
| **B4 — Fit verdict** | Write the evaluation (README + verification log): what was easy, what hurt — bundle size, dev speed, data-contract ergonomics, timeline/scrub story, panel story, recording story — vs the Rerun viewer experience (milestone-1-app M4). One paragraph on the live-push question (polling spike only, no implementation). Recommendation: lift into milestone-2-app, adapt, or drop. | Verdict committed; milestone-2-app MISSION re-scoped first if the recommendation changes the plan | ✅ 2026-12-25 — verdict: LIFT; no re-scope needed |

B1–B3 are one small app grown stepwise (or one script with flags) — throwaway-simple. The point is confidence in the loop and the data contract, not features.

## Success criteria

- [x] `uv run babylonjs-hello-world` opens the browser with totes walking the flow (B1) — exit 0 + scene renders; visual pass = Mike
- [x] Replay is deterministic: same log → same positions at any scrub time (B2) — scrub twice and compare; headless position-function test if cheap
- [x] Scene + panels scrub in sync on one timeline (B3)
- [x] B4 verdict written and committed (README + verification log) — includes the lift/adapt/drop recommendation for milestone-2-app
- [x] README filled in: what this leg proves, how to run B0–B4, verified API facts (mirror rerun-hello-world's README shape)

## Out of scope

Cameras/detection, ERP bridge, 3D factory models (Blender), live WebSocket/SSE implementation (one paragraph in B4 only), multi-shift, auth, touch/mobile. If a step starts needing them, it has grown past its mission — stop and re-scope.

## Conventions (carried from the other legs)

- Canonical log stays the source of truth; snapshots/views are derived and rebuildable.
- `run/` gitignored (artifacts, not source); `web/node_modules` + `web/dist` gitignored; lockfiles committed.
- Dependencies pinned when added; Python core stays stdlib (the web app is the only new runtime).
- Entity/zone naming follows milestone-1-app (`receiving`, `cold_store`, `cut`, `canning`, `pack`, `load`, `ship`) so the B4 verdict compares like with like.
- Mike's screenshots → `assets/`, never regenerated/renamed.
- Skill `babylonjs-frontend` governs all Babylon work (setup shapes, 2D/3D recipes, data patterns, gotchas).

## Verification log

**B0 — Env ✅ done 2026-12-25.** Decisions (the why, per the step):

- **Frontend shape: Vite + TS in `web/`** — not the CDN single-HTML fallback. The skill pack recommends Vite+TS for the production twin frontend, and milestone-2-app lifts this shape, so this leg must prove the shape that gets lifted, not a throwaway spike. The v9 skill in `~/Downloads/Babylon.js_Skills/skills-main/skills/babylonjs/` settles it independently: "CDN scripts are not for production — bundle or self-host for a live site." Node v26.14.0 + npm 11.21.3 (mise) verified present; nothing installed system-wide.
- **Panels: DOM overlay, not Babylon GUI** (`AdvancedDynamicTexture`). B3's panels are tables, scalars and a °C line — regular HTML/CSS is faster to build, accessible, and testable; the v9 skill's own guideline says "for forms and long text use regular HTML over the canvas." Consequence: **no `@babylonjs/gui` dependency at all** — bundle stays lean; that trade is a B4 verdict input.
- **In-scene labels: `CreateGround`/plane + `DynamicTexture`** (skill's floor-label option) — zero extra deps, text lies flat on the plan like an architectural drawing. GUI TextBlocks remain the fallback if labels ever need screen-space tracking.
- **Camera: the skill's locked top-down 2D recipe** (ArcRotateCamera, `alpha=-π/2`, `beta≈0.01`, tilt locked, pan+zoom only) — proves exactly what milestone-2 N2 needs instead of a generic 3D spike.
- **Version reality check:** the hermes skill pack is Babylon.js **8**-era (May 2026); npm serves **9.x**. Installed `@babylonjs/core@9.40.0` (+ `vite@8.4.6`, `typescript@7.1.2`, `@types/node@26.6.12`, all pinned exact; lockfile committed). The 8-era recipes still hold, with one correction from the v9 skill: **deep-path imports carry the `.js` extension** (`@babylonjs/core/Engines/engine.js`) — root imports pull the whole engine into the entry chunk. Used the `.js` form throughout.
- **Build:** `npm run build` (tsc --noEmit + vite) clean in ~250 ms; entry chunk 1,146 kB / 274 kB gzip with the engine code-split into builder chunks (B4 bundle datapoint). Spinning-box scene = toolchain proof only, replaced in B1.
- **Python side:** stdlib only, entry point runs (`uv run babylonjs-hello-world` → exit 0). Real CLI (emit + serve) lands in B1. `run/`, `web/node_modules`, `web/dist` gitignored from day one.
- **Headless test plan (B2):** position/panel derivations live in pure TS modules with no Babylon imports → `node --test` runs them under Node 26's native type-stripping. No test framework dependency.
- **Source pack checked** (`~/Downloads/Babylon.js_Skills`): `Babylonjs-Skill-main` = the pack's source (full 11-gotchas list read; #5 TransformNode-for-grouping, #8 thin-instance limits noted for milestone-2's ~80 tokens); `map-editor-tool` = the grid-JSON prior art the MISSION cites (tiles + waypoint schedules — milestone-2's `layout.json` takes the project-specific contract from `twin-data-patterns.md`, which is `zones.py`-aligned); `skills-main`/`agent-skills-main` = generic web-dev collections, only the babylonjs v9 skill relevant.

**B1 — First scene ✅ done 2026-12-25** (headless verification; the visual pass is Mike's, deferred per plan).

- **Data core** (`src/babylonjs_hello_world/hello.py`): pure schedule → canonical log. 167 events, `{at, event_id, type, payload}`, naive-UTC ISO, monotonic `EV-NNNNNN`, `sort_keys=True` JSON lines. Toy frame: 3 totes staggered 0/12/24 shift-min (rerun-hello-world parity), 5 zones × (15 min dwell + 5 min travel) → all shipped by min 109; cold-store telemetry every 10 min through `random.Random(42)` (scenarios.py pattern); one `shift_tick` per minute as the timeline spine. **Determinism proven: two `--emit-only` runs → byte-identical log** (`diff` clean).
- **Server** (`serve.py`, stdlib `ThreadingHTTPServer`): serves `web/dist` + `/events.jsonl` (no-store, flushed per line by the paced emitter) + `/layout.json` (zones/totes/shift frame as data — client never hardcodes layout). Poll noise kept out of the access log. Verified with curl: index 200, layout parses with all 5 zones, events 200 (19,199 B), unknown path 404, `Cache-Control: no-store` on the log route. Fun fact: port 8123 is occupied by ClickHouse on this box — default port is 8000, no collision there.
- **Scene** (`web/src/main.ts`): locked top-down ArcRotateCamera (alpha/beta pinned, pan+zoom only — the N2 recipe, proven here first), zone pads = `CreateGround` + `DynamicTexture` (fill + label in one texture, zero deps), flow path = `CreateLines` through zone anchors, 3 tote boxes with per-tote color. Totes `setEnabled(false)` while off-floor, driven every frame by the pure `positionAt()`.
- **Live clock**: client anchors to the log tail and advances at the server's emit pace (`paceSPerMin` from layout.json), so scene and log grow together (~30 s shift). Poll every 500 ms; rebuild only when the tail event changes. This is the "clock follows the log" discipline milestone-2 keeps.
- **`position.ts`**: pure TS mirror of `hello.py:positions_at()` — dwell + straight-line travel, travel window ends exactly at next arrival and compresses on short gaps, off-floor before first stop, parks after last. No Babylon/DOM imports → headless-testable (the B2 oracle test lands next).
- **Build**: clean, 236 ms. `allowImportingTsExtensions` enabled so `.ts` import extensions work under both tsc and Node's type-stripping (the `node --test` plan from B0). One stumble fixed: `MeshBuilder` aggregate import would have pulled the whole engine back in — deep-path builders only.
- **Deferred to Mike**: eyeball the scene (pads/labels/motion/console). Headless checks all pass; nothing in the build suggests it won't render.

**B2 — Record & replay ✅ done 2026-12-25** (13/13 headless tests; the scrub feel is Mike's, deferred per plan).

- **Scrub bar**: one client clock, two modes. Live mode follows the log tail at the server's emit pace; dragging the range input flips to scrub and drives the *same* `positionAt()` the render loop uses — one derivation, two clocks, no second motion codepath. LIVE button re-anchors to the tail; the badge says which mode is running; the bar tracks the live clock while live.
- **Position purity proven, not asserted**: `positionAt()` is a pure function of (stops, t) — scrubbing twice to the same minute lands on the same numbers by construction, and the test suite enforces it (repeat-call deep-equality + the oracle below).
- **Python-oracle parity**: `hello.positions_at()` is the reference implementation; `web/test/gen_oracle.py` dumps 241 samples (0.5-min steps over the 120-min shift) × 3 totes to committed `test/oracle.json` (so `npm test` needs no Python; regenerate after schedule/layout changes). `position.test.ts` asserts the TS mirror matches every sample to 1e-9 — **13/13 pass**, including the synthetic motion rules: off-floor before first arrival, dwell holds the anchor, straight-line travel with exact window midpoint, travel window ends exactly at the next arrival, parks at the final anchor, and the compresses-on-short-gap rule (gap 18 → travelLen 3).
- **Parsing discipline tested**: naive `at` parses as UTC (the `parse_ts` lesson from milestone-1-app), tz-aware honored, garbage throws; `parseLog` tolerates a truncated *last* line (mid-write flush race) but throws on mid-file corruption — never silently swallow real damage.
- **Layout contract grew one field**: totes now carry `startMin` (the oracle test rebuilds stops from the layout alone; the client gets the schedule frame for free). Python `layout_json()` and `layout.ts` updated together.
- **Toolchain note**: `node --test test/` discovers `.ts` test files on Node 26 (native type stripping) — zero test-framework deps, `npm test` runs in ~90 ms. `allowImportingTsExtensions` makes the `.ts` import extensions legal under tsc + Vite + Node alike.
- **Deferred to Mike**: scrub feel (bar drag vs live, LIVE re-anchor, badge). Logic is test-proven; pixels are not.
**B3 — Panels ✅ done 2026-12-25** (18/18 headless tests; the panel look is Mike's, deferred per plan).

- **DOM overlay, as decided in B0** — no `@babylonjs/gui` anywhere in the project. Right-hand `<aside>`: orders table (order/tote/qty/status/zone), throughput scalars (shipped / WIP / arrivals), cold-store card (latest °C, SVG sparkline, min/max + reading count). 300 px, scrolls if it ever outgrows the viewport.
- **Sync is structural, not synchronized-by-hand**: scene and panels read the *same* minute from the *same* clock and recompute from the *whole* log at t. Panels are pure functions — `ordersState/throughput/coldStore(events, t, t0)` in `panels.ts`, no DOM, no state. Scrub back and forth and every panel shows exactly what it showed before; the test suite proves it (recompute-at-t equality + "the two minutes really differ" guard).
- **Values match the log by construction**: order rows come from `order_placed`/`tote_arrived`/`order_shipped` payloads (the client never hardcodes the order list); WIP = arrived-but-not-shipped totes; the °C series filters `telemetry_read` by sensor and time. 6 new headless tests on a hand-countable fixture (1 tote, 1 order, 2 zones, 4 telemetry reads).
- **Order of operations fix caught in review**: the table rebuild needed `replaceChildren()` — without it, rows piled up every 0.1 min. Also killed a `pts.split(",")` hack for the single-point sparkline (a stub segment instead — one point draws nothing as a polyline).
- **Refresh throttling**: panels rebuild at 0.1-min granularity, scene stays per-frame. The table DOM rebuild is the expensive part; 10 Hz is more than enough and keeps the render loop cheap.
- **`minuteOf` reuses `parseAtMs`** instead of re-inventing timestamp parsing — one discipline, tested once (B2), applied everywhere.
- **Deferred to Mike**: panel legibility, sparkline shape, table density. Logic is test-proven; layout taste is not.

**B4 — Fit verdict ✅ done 2026-12-25.** Full verdict in `README.md` ("B4 — Fit verdict"); the short version:

- **Recommendation: LIFT** into milestone-2-app — keep the shape (Vite+TS in `web/`, canonical JSONL + `layout.json`, pure derivations, DOM-overlay panels, one clock), adapt the details (milestone-2's kind-change entity lineage, compressed travel clock, WIP targets). The milestone-2 MISSION's N1–N4 plan already assumes this shape, so **no re-scope needed** — the gate condition ("re-scope first if the recommendation changes the plan") is not triggered.
- **Easy**: data-contract ergonomics (log shape identical to milestone-1-app's → port is nearly free), scrub-safety by construction (pure `positionAt`, oracle parity to 1e-9 over 241×3 samples), test speed (18 tests / ~90 ms / no framework), determinism (byte-identical logs; recording *is* the log).
- **Hurt**: 293 kB gzip of engine for what is mostly a 2D plan view (the v9 skill says so itself — honest datapoint); we build the chrome Rerun gives free (scrubber, panels); manual import discipline (deep `.js` paths, side-effect imports — missing one = runtime, not compile error).
- **vs Rerun (M4)**: Rerun won time-to-first-pixel and a professional scrubber/plotting for free; it lost opacity (binary `.rrd`, entity-model framing, Python-only path), styling control, testability. For a browser-facing twin, Babylon scales.
- **Live push**: polling spike only, as scoped — 500 ms whole-file re-reads are trivial at this scale and at milestone-2 scale; SSE is a client-side-only change when (not if) a requirement appears. One paragraph in the README, no implementation, per the MISSION.
- **Bundle numbers recorded for milestone-2's N2**: entry 1,215 kB / 293 kB gzip, ~35 lazy chunks, 1.7 MB dist, 280 ms build; texture-loader chunks are trim candidates if milestone-2 stays 2D.
- **Hello-world is done.** All five steps committed (B0 `a4ca1f5`, B1 `e97d48c`, B2 `d0348dc`, B3 `f778932`, B4 this commit). Remaining open items are Mike's visual passes (B1 scene, B2 scrub feel, B3 panels) — logic is test-proven throughout; pixels are not.
