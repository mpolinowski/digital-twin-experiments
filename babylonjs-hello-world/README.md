# Babylon.js Hello World

Second de-risking leg of the food-factory digital twin: prove the
**Python data → browser render → interactive timeline → deterministic
replay** loop in Babylon.js, mirroring what rerun-hello-world proved for
the Rerun viewer. One simulated shift: three totes walk the toy factory
flow (receiving → cold_store → process → pack → ship) while an orders
table, throughput scalars and a cold-store °C sparkline all update on
the **same clock** — scrub it and everything moves together, twice.

In twin vocabulary: same DTS slots as rerun-hello-world — data pipeline
(slot 4) + non-expert visualization (slot 6). The canonical event log
stays the source of truth; the browser is a derived view over it.

See `MISSION.md` for the B0–B4 plan and the verification log.

## Run it

```bash
uv sync                                        # once (Python 3.14, stdlib only)
cd web && npm install && npm run build && cd ..  # once (Node 20+, Babylon 9.40)

uv run babylonjs-hello-world                   # emit the shift (paced, ~30 s),
                                               # serve web/dist, open the browser
uv run babylonjs-hello-world --emit-only       # just write run/events.jsonl
uv run babylonjs-hello-world --no-pace         # write the log at once
uv run babylonjs-hello-world --no-browser      # serve without opening a tab

cd web && npm test                             # 18 headless tests, ~90 ms
```

Dev loop alternative: `cd web && npm run dev` (Vite on :5173, proxies
`/events.jsonl` to the Python server on :8000).

## What to look at

- **Floor** (top-down 2D plan): five zone pads with flat labels, flow
  lines, three colored tote tokens walking the flow. Camera is locked
  top-down — pan and zoom only, the milestone-2 N2 recipe.
- **Scrub bar**: drag it and the scene *and* all panels move together —
  one clock, one derivation, no second motion codepath. LIVE re-anchors
  to the log tail.
- **Orders panel**: table of order/tote/qty/status/current zone, derived
  from the log's order events.
- **Throughput**: shipped / WIP / arrivals scalars.
- **Cold store**: latest °C + sparkline + min/max, from the telemetry
  reads on the same timeline.

## Verified toolchain facts (Babylon 9.40, Vite 8.4.6, TS 7.1.2, Node 26)

Discovered while building this; recorded so milestone-2-app doesn't
re-derive them:

- **Deep-path imports need the `.js` extension** (`@babylonjs/core/Engines/engine.js`).
  Root imports (`@babylonjs/core`) pull the whole engine into the entry
  chunk; the aggregate `MeshBuilder` import does the same — use the
  `Meshes/Builders/*` deep paths.
- **Bundle**: entry chunk 1,215 kB / 293 kB gzip, ~35 lazy chunks
  (texture loaders, shader chunks), 1.7 MB total on disk, built in 280 ms.
  The texture-loader chunks are import side effects worth trimming later.
- **Node 26 strips TypeScript natively**: `node --test test/` discovers
  `.ts` test files — zero test-framework deps, ~90 ms per run. Pure
  derivation modules (no Babylon/DOM imports) are what make this work.
- **`allowImportingTsExtensions`** makes explicit `.ts` import specifiers
  legal under tsc, Vite and Node alike — one import style everywhere.
- **Locked top-down 2D camera**: ArcRotateCamera with `alpha = -π/2`,
  `beta ≈ 0.01`, both angle limits pinned to those values; pan + wheel
  zoom only. Renders a clean architectural plan view.
- **DynamicTexture floor labels** need no GUI dependency — fill + text in
  one texture per pad.
- **Python side stays stdlib**: `http.server` serves the built app plus
  `/events.jsonl` (no-store, flushed per line) and `/layout.json` (zones
  and totes as data — the client never hardcodes layout).

## B4 — Fit verdict

**Recommendation: LIFT into milestone-2-app** (adapt the details, keep
the shape). The milestone-2 MISSION's N1–N4 plan already assumes exactly
this shape, so no re-scope is needed.

What was easy:

- **Data-contract ergonomics.** Two routes, one log shape — identical to
  milestone-1-app's canonical log (`{at, event_id, type, payload}`), so
  the port is nearly free. Layout-as-data (`layout.json`) means scene
  changes never touch client code.
- **Timeline/scrub story.** One clock, pure `positionAt(stops, t)` —
  scrub-safety is structural. The Python-oracle parity test (241 samples
  × 3 totes, agreement to 1e-9) is the kind of guarantee Rerun never
  gives you because you can't see its interpolation code.
- **Test speed.** 18 headless tests in ~90 ms, no test framework. The
  pure-derivation split (position, panels) pays for itself immediately.
- **Determinism.** Same seed → byte-identical log; replay is read-only
  derivation over an append-only file. Recording *is* the log — no
  binary `.rrd` to explain.

What hurt (or cost something):

- **Bundle size vs Rerun.** 293 kB gzip of engine we mostly don't need
  for a 2D plan view — the v9 skill itself notes a 3D engine is overhead
  for 2D. Rerun's viewer binary is heavier still, but it arrives as one
  install instead of a build step. Acceptable for the twin's ambitions;
  worth re-checking if milestone-2 stays strictly 2D.
- **We build the chrome Rerun gives free.** Scrubber, panels, tooltips:
  a range input and DOM tables instead of Rerun's native time panel and
  blueprints. More code, full control, zero dependency — the right trade
  here, but it is code.
- **Import discipline is manual.** Deep paths with `.js`, side-effect
  imports for renderer features, no `MeshBuilder` shortcuts. The skill
  pack's gotchas are real; forgetting one shows up as a missing feature
  at runtime, not a compile error.

Versus the Rerun viewer experience (milestone-1-app M4): Rerun won on
time-to-first-pixel (zero frontend code) and gave a professional scrubber
and plotting for free; it lost on opacity (binary recording, entity-model
framing, Python-only data path), styling control, and testability. For a
web-facing twin that Mike will open in a browser, the Babylon leg is the
one that scales.

**Live push (one paragraph, no implementation).** This leg polls
`/events.jsonl` every 500 ms and re-reads the whole file — trivial at
167 events / 19 kB, and still trivial at milestone-2 scale (~80 entities,
246-minute shift: the file stays well under a megabyte). Polling keeps
the server stateless and the client in control, which matters because
the canonical log — not a socket — is the source of truth. A switch to
SSE (or WebSocket if bidirectional ever arrives) is a client-side
change only: same parse, same derivations, feed from a stream instead of
a fetch. Do it when a requirement appears (sub-second server-driven
latency, many concurrent viewers); not before.