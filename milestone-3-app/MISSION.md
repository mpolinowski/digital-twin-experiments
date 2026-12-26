# MISSION — milestone-3-app · "The Honest Listener" · Stage 2 + P1′ perception

> Source of truth for the build. Drafted from `DRAFT.md` (Mike's seed, 2026-12-26)
> + `../ROADMAP.md` stage 2 + the repo foundations (skill `creating-a-digital-twin`
> → `references/ingestion-standards.md`, `asset-hierarchy.md`, `vision-pipeline.md`).
> Every gate below is verified with tool output before the phase closes — never
> self-certified. Keyword-packed on purpose: these are the goals.

## Mission

The twin stops reading spreadsheet drops and starts **listening to the factory**.
Build the ingestion layer: a formal asset model, a thin MQTT adapter with
Sparkplug-style discipline, source lifecycle (birth/death, gap events), a derived
health panel, retention design — plus the **perception phase (P1′)**: camera
detections as canonical events with provenance, detection overlays, and
camera↔scene registration.

The first source is a **deterministic camera emulator** (seeded, plants perception
failures on demand). The real INSTAR cameras plug into the same adapter seam as
just another source — they already speak MQTT (verified 2026-12-26: broker auth +
subscribe + CGI injection + full alarm lifecycle observed on the wire — see
"Camera ground truth"). Emulator-first keeps the test suite deterministic and
network-free; the live camera is an **evidence run**, never a test dependency.

**Naming guard:** the plant is never named — "Food Processing Plant" only.
**Stance:** read-only digital shadow (Kritzinger 1–3). The twin never writes back.

## Relation to milestone-1/2-app

The canonical log contract, the 12-step process core, and the evidence rules are
inherited from `milestone-1-app/MISSION.md` (read it first — it defines the cycle,
the gates, and the non-negotiables this mission inherits). m3 **ports m1's process
core scoped** (see L1) so the leg can run a live shift; quality/watchdog/MCP stay
in m1/m2 — m3 does not re-prove them. The adapter seam and the lifecycle layer are
genuinely new: this is the leg where the twin hears the floor.

Grounding decisions already recorded (do not re-litigate):
- **Sparkplug B: ADOPT as a guideline, not a runtime** (`../ROADMAP.md` §3, commit
  `9e07fe6`). Topic discipline + birth/death + per-source sequence + gap events;
  cameras keep native INSTAR topics, mapped declaratively. Not speaking Sparkplug
  B protobuf on the wire.
- **Eclipse Ditto: do not run; steal the concepts** (policy-as-data, declarative
  payload mapping, attributes/features split).
- **Transport is not the bottleneck** (Cho & Noh 2024: 12.4 ms avg edge→server on
  plain MQTT). The hard part is state management — lifecycle, sequencing, gaps.

## Camera ground truth (observed 2026-12-26 — not guessed)

Verified against the live broker + camera before the build started (evidence in
the verification log below). The reference integration
(`~/Projects/rag-experiments/netops_iot_alarmserver_agent`, probes in
`docs/probes/2026-12-19/`) proves the same wire contract and is the pattern
source for `adapter.py`/`mapping.json` — port the contract, not the code.

**Observed on the wire (broker 192.168.2.224:1883, cam `cameras/224/`):**
- Topic layout: retained config tree under `status/**` (~660 topics: alarm
  schedules, area polygons, object-detection settings, multimedia/network config)
  + live **non-retained** events. Retained state replays on subscribe — a fresh
  twin gets the full config tree for free on connect.
- Live alarm lifecycle caught end-to-end: `status/alarm/triggered` 1→0,
  `…/triggered/triggers` (bitmask), `…/triggered/object` (bitmask) —
  fire → mute → clear, all observable from the log.
- **CGI injection lever works:** `GET /param.cgi?cmd=testmqtt&active=1&object=1`
  → HTTP 200 `response="200"` → camera publishes a simulated detection within
  seconds. This is the evidence-run trigger; no physical motion needed.
- Payload contract (everywhere): `{"val": "…"}` wrapper, **values are strings**;
  bitmasks on triggers/object; 8-slot YOLO arrays on
  `status/alarm/triggered/objects` (+ `/objects/manual`); base64-JPEG data URIs
  on `status/task/photoseries/snap/base64`; `mute/state/*` keepalive heartbeats.
- **The broker is shared** (openHAB + Home Assistant discovery topics from other
  devices, ~1743 distinct topics broker-wide). The adapter subscribes **narrow**
  (`cameras/<id>/status/#`, QoS 1), never `#`.
- A second camera (`cameras/155`, same model) publishes on the same broker —
  not in m3's first source; the seam is per-source (open decision 4).

**Env convention (`.env.example` supersedes the `INSTAR_MQTT_*` wording —
deviation logged):** `MQTT_BROKER` / `MQTT_PORT` / `MQTT_USER` / `MQTT_PASSWORD`
(global broker login) + per-camera `CAM_<n>_IP` / `CAM_<n>_HTTP_USER` /
`CAM_<n>_HTTP_PASSWORD` / `CAM_<n>_MQTT_ID`. `.env` is gitignored; creds are
never echoed, logged, or recalled from memory.

## Non-negotiables (inherited + new for this leg)

Inherited verbatim from milestone-1-app:
- **Motion honesty, extended to perception:** every finding, detection and health
  claim cites the events it derives from. Evidence rows, not verdicts.
- **Read-only shadow:** the canonical event log is append-only and never mutated;
  the adapter never writes to the plant; nothing executes autonomously.
- **Tests via extracted helpers, no mocks.** Assert against real sqlite files and
  real event logs. **No network in tests** — the emulator stands in for every live
  source; the real camera is evidence, not CI.
- **Entity-map discipline:** paths fixed below; never improvise mid-project.
- **Mike's files:** screenshots/recordings land in `assets/`, never regenerated or
  renamed by the agent.
- **Keyword-packed docs:** README + this MISSION point at the goals above.

New for this leg:
- **Fail-closed ingestion:** on reconnect emit gap events + health update; never
  backfill silently. A gap is recorded, named, and accounted for — the twin never
  lies about what it doesn't know (ROADMAP stage 2 goal).
- **Mapping is data, not code:** one declarative table per source (topic → event
  family, field → payload path, units, asset id). Control-vs-input classification
  for every field (NIST AMS 300-1 convention): controls = invariant per run
  (recipe, setpoints); inputs = per-instance data (lot ID, sensor samples).
- **Credentials via env only** (`INSTAR_MQTT_*`), never hardcoded, never recalled
  from memory or previous conversations (instar-camera skill guardrail). Camera
  topics documented from the live broker (observation), not guessed.

## Entity map (fixed)

```
milestone-3-app/
├── MISSION.md                  ← this file; gates + verification log
├── README.md                   ← keyword-packed, points at MISSION goals
├── pyproject.toml              ← uv; paho-mqtt (sole new dep, logged); console scripts per phase
├── src/milestone_3_app/
│   ├── registry.py             ← formal asset model (2.1): types, attrs vs telemetry, version key
│   ├── adapter.py              ← MQTT adapter (2.2): subscribe → declarative map → canonical events
│   ├── mapping.json            ← declarative topic→event tables (data, not code)
│   ├── lifecycle.py            ← birth/death, per-source seq, gap events (2.3)
│   ├── health.py               ← derived health doc = pure f(events, t) (2.4)
│   ├── emulator.py             ← deterministic camera source; plantable perception failures
│   ├── perception.py           ← detections → canonical events with provenance (P1′)
│   ├── registration.py         ← camera↔scene: homography, reprojection check (P4 item 4)
│   ├── retention.py            ← retention policy per event class (2.5, design now)
│   ├── store.py                ← ported from m1 (scoped): events.jsonl + SQL sink
│   ├── process.py              ← ported from m1 (scoped): 12-step emitter, seeded RNG
│   ├── zones.py / motion.py / schema.sql  ← ported from m1 (scoped)
│   └── viewer.py               ← Rerun blueprint: floor + detections + health panel
├── tests/                      ← pytest, one file per phase; no network
├── run/                        ← events.jsonl, plant.db, health.jsonl
└── assets/                     ← Mike's evidence screenshots/recordings
```

## Phase gates

### L1 — Ported process core + formal asset model (2.1)

- [x] Scoped port from milestone-1-app: `process.py`, `store.py`, `zones.py`,
      `motion.py`, `schema.sql` — enough to run a canonical shift with entity
      trails. **Deviation (resolved at build):** `process.py`'s module-level
      imports force verbatim ports of `quality.py` + `scenarios.py` (the
      dependency closure — restructuring into seams would be a redesign, and
      "port, not redesign" governs). `sentences.py` was not needed (process
      never imports it); `watchdog`/`mcp_server` stay in m1/m2 (the cycle
      does not need them). Ports are byte-identical (test-pinned); m1 remains
      the canonical home; m3 does not re-prove their suites (same "ported
      suite = contract" discipline as m2 N1).
- [x] `registry.py`: declared registry — entity types, **static attributes vs
      dynamic telemetry** (Ditto's attributes/features split), hierarchy
      constraints, **versioning key** (ROADMAP 2.1: "the schema everything else
      keys off"). Version `3.0.0`; 6 entity kinds (4 plant floor + 2 ingestion,
      declared ahead of L2/L3); 33 event classes (28 plant emitter vocabulary +
      5 ingestion lifecycle). `m3-registry --dump` is the gate artifact.
- [x] Control-vs-input classification documented for every adapter field
      (NIST AMS 300-1 convention; `ingestion-standards.md`). Convention
      declared in `registry.py` (`CONTROL`/`INPUT` + the dump's `conventions`
      block); per-field application lands in `mapping.json` at L2, where the
      adapter fields actually exist.
- [x] **Migration test:** replay m1's committed `run/events.jsonl` through m3's
      registry + store — row-for-row identical, no replay breakage (ROADMAP §5
      item 2: "migrate existing entities into it without breaking replay").
- Gate: test output + registry dump (data phase — no viewer shot yet)

### L2 — MQTT adapter + camera emulator (2.2)

- [ ] `paho-mqtt` added as the **sole new runtime dependency** (pure Python, no
      native deps). **Deviation logged:** m1/m2 were stdlib-only; MQTT is the
      product here, a hand-rolled 3.1.1 client is ~400 lines of protocol code for
      zero product value. Pinned in `pyproject.toml` + `uv.lock`.
- [ ] `adapter.py`: subscribe → declarative mapping table (`mapping.json`) →
      canonical events. Mapping is data, not code (Ditto declarative-payload
      precedent; Fischertechnik `GatewayServiceConfiguration`).
- [ ] Sparkplug discipline for twin-internal sources: topic namespace
      `spBv1.0/{GroupID}/{Verb}/{EdgeNodeID}`, per-source sequence numbers,
      identity-vs-measurement separation. **Not** Sparkplug B protobuf on the wire.
- [ ] Layer-cake interface spec per source written down **before** the adapter
      exists (AMS 300-1 interface requirements): physical connection → reliable
      transmission (TLS/QoS/retain) → function-access protocol. INSTAR topic
      schema documented from the live broker, not guessed.
- [ ] `emulator.py`: deterministic (seeded), publishes camera topics, **plants
      perception failures on demand** (occlusion gap, double-count from overlapping
      cameras, stale detection after unit moved).
- [ ] **Live-camera evidence run:** real INSTAR camera (192.168.2.224, verified up
      2026-12-26) plugs into the same seam as just another source. Credentials via
      env. Evidence = broker connection + topic subscription + events ingested.
      Never a test dependency.
- Gate: test output (emulator-driven, no network) + live-camera evidence-run log

### L3 — Lifecycle + health (2.3 + 2.4)

- [ ] `lifecycle.py`: birth/death → `source_online`/`source_offline`; per-source
      sequence → gap detection → `source_gap` events; reconnect with backoff;
      **fail-closed** — on reconnect emit gap events + health update, never
      backfill silently (`ingestion-standards.md`).
- [ ] **Trichotomy proven:** "camera offline" ≠ "broker down" ≠ "torn tail" —
      three planted scenarios, three distinct health states, each provable from
      the log alone (ROADMAP 2.3: the watchdog can tell them apart).
- [ ] `health.py`: derived health doc (last-seen, birth/death state, gap count per
      source) = **pure function of (events, t)** — same discipline as m2's panels
      (scrub-safe, no accumulated state).
- [ ] `viewer.py`: Rerun blueprint — health panel (per-source status + gaps) +
      floor + detection overlays. **Deviation logged** vs ROADMAP 2.4's "Babylon.js
      panel" wording: Rerun is the perception-native viewer (H1 recipe:
      `cam/<id>/image` + `Boxes2D` detections on a shared timeline); the health
      doc's discipline is renderer-agnostic, and the Babylon health panel is a
      later polish item (m4 consumer surface or post-6), not this leg's gate.
- [ ] Exit-test seed: broker kill mid-shift → twin names which sources gapped and
      for how long → broker restart + source rebirth → replays clean.
- Gate: test output (trichotomy, gap accounting) + broker-kill demo transcript

### L4 — Perception (P1′ + P4 item 4)

- [ ] `perception.py`: detections → canonical events with **provenance**
      (`camera_id`, ts, confidence, frame ref, `method`=emulator|camera).
      Vision-derived unit ids; barcode/QR/RFID remains primary identity, vision
      re-ID is fallback flagged `meta.source: "vision"` (`vision-pipeline.md`).
- [ ] Detection overlays in the viewer: `cam/<cam_id>/image` +
      `cam/<cam_id>/detections` (Boxes2D, same timestamp) — H1 recipe; one shared
      `shift` timeline scrubs feed + boxes + floor together.
- [ ] `registration.py`: camera↔scene — floor homography per camera → project
      detections onto the floor; `cameras.json` `{cam_id, K, distortion, R, t,
      frame}`. **Acceptance:** reprojection error < ~5 px on test points; 10
      detections land on the right floor zones before wiring into the twin
      (`vision-pipeline.md` acceptance gate).
- [ ] **Planted perception failures** (each caught and named, per run — m1's
      "injection passes gates, watchdog catches" discipline extended to
      perception): double-count from two overlapping cameras; detection arriving
      after the unit moved; occlusion gap. The twin names **which** it caught.
- Gate: test output (each planted failure caught + named) + detection-overlay
  recording + registration check (reprojection-error numbers)

### L5 — Retention design (2.5)

- [ ] `retention.py`: per-event-class retention policy (design + doc now;
      **enforcement/drills land in milestone-6-app 5.5**).
- [ ] Compaction + snapshot boundary semantics documented; recovery = replay
      (rehearse on a real snapshot: compacted snapshot replays to identical state).
- Gate: test output (snapshot→replay reproduces) + retention policy doc committed

## Exit test (whole app)

- [ ] Broker kill mid-shift → twin names which sources gapped and for how long,
      replays clean afterwards.
- [ ] "camera offline" ≠ "broker down" ≠ "torn tail" — all three distinguishable
      from the log alone.
- [ ] One planted perception failure per run, caught and named.

## Success criteria (whole app)

- [ ] The twin listens over MQTT with Sparkplug-style discipline: declarative
      mapping, per-source sequence, birth/death lifecycle, gap events (L2–L3).
- [ ] The health doc is a pure function of (events, t) and renders in the viewer
      (L3).
- [ ] Perception: detections carry provenance, overlay the feed, register to the
      scene, and the planted perception failures are each caught and named (L4).
- [ ] Retention policy designed + snapshot/replay rehearsed (L5).
- [ ] pytest green at every phase; emulator-driven tests network-free; read-only
      invariant never broken.
- [ ] Evidence committed: canonical logs, demo transcripts, Mike's recordings →
      `assets/`.

## Media (for the series)

- Detection-overlay + camera↔scene registration recording (post 4 — "camera is a
  sensor").
- Trichotomy demo as a short clip + broker-kill transcript (post 5 — MQTT anchor,
  chaos half).

## Out of scope (later seams)

- Real CV models / real detection — the emulator stands in; the seam is the model
  interface (`vision-pipeline.md` is the documented upgrade path: RF-DETR/YOLO
  family, fine-tune on our footage before trusting any class).
- Retention **enforcement** + backup/recovery drills (milestone-6-app 5.5).
- Actual Sparkplug B on the wire (real edge devices via Tahu clients later — the
  adapter already understands the lifecycle).
- Broker TLS/auth hardening (milestone-6-app 5.2).
- Multi-site, multi-broker federation.
- Write-back / closed-loop control (Kritzinger 4 — not this milestone, by stance).
- Babylon.js health panel (later polish; Rerun carries this leg's evidence).

## Open decisions (flagged for Mike — override before building)

1. **Viewer = Rerun** (recommended) vs ROADMAP 2.4's "Babylon.js panel" wording.
   Rerun is perception-native (image + Boxes2D + shared timeline, H1 recipe proven
   in rerun-hello-world/erp legs); the health doc's pure-function discipline is
   renderer-agnostic. If you want the web app as the production surface, the
   Babylon health panel lands in m4's consumer or as post-6 polish — not here.
2. **paho-mqtt** (recommended) vs hand-rolled stdlib MQTT client. m1/m2 stdlib-only
   stance broken deliberately; logged as deviation.
3. **Port scope:** ~~process/store/zones/motion/schema only~~ — **resolved at
   build:** `quality.py`/`scenarios.py` ported verbatim (process.py's dependency
   closure; byte-identity test-pinned); `watchdog`/`mcp_server` stay in m1/m2.
   See L1 verification log.

## Conventions (inherited)

- One discrete commit per milestone; explicit-path `git add`; docs synced
  alongside.
- uv; `run/` gitignored; `assets/` = Mike's screenshots/recordings only.
- Skill `creating-a-digital-twin` governs viewer + ingestion work
  (`references/ingestion-standards.md`, `asset-hierarchy.md`,
  `vision-pipeline.md`, `rerun-viewer.md`).
- Verification log at the bottom of this file; gate-status line always current.

## Verification log

*(filled per phase: date, commits, gate evidence, deviations — never
self-certified without tool output)*

### L1 — Ported process core + formal asset model (2026-12-26)

- pytest **8/8 green** (`tests/test_l1.py`): ported modules byte-identical to
  m1 (7 files, `cmp`-pinned); registry dump versioned + JSON-serializable;
  committed m1 log validates against the model (263 events, 0 violations,
  0 undeclared types); hierarchy constraint bites a planted violation (can
  parented to box_in lot → rejected) and passes a valid one; **migration A/B
  replay** — m1's committed `run/events.jsonl` through BOTH stores produces
  identical rows in all 15 tables incl. the meta projection horizon
  (`projection_seq = 263`, 54 entities); **event-for-event regeneration** —
  ported core, same scenario + seed, reproduces the committed log's ids,
  types, payloads and instants (the one normalized difference is the
  documented naive→aware UTC timestamp-form migration, `at` + `certified_at`);
  shift runner runs a clean cycle + validates; refuses a colliding run-dir.
- `m3-registry --dump`: version **3.0.0**, 6 entity kinds (`box_in`,
  `pineapple`, `can`, `box_out`, `camera_source`, `detection` — last two
  declared ahead of L2/L3 so the schema keys off them from day one), 33 event
  classes (28 plant emitter vocabulary + 5 ingestion lifecycle).
  Control-vs-input convention (AMS 300-1) declared in the dump's
  `conventions` block; per-field application lands in `mapping.json` at L2.
- Console-script evidence: `milestone-3-app` clean cycle → 263 events,
  order ORD-2026-0001 closed, lineage 2 box_in → 24 PIN → 24 CAN → 4 BOXOUT,
  0 registry violations; `--inject mislabel --seed 7` → 3 escalations
  resolved, 3 disposals, 0 violations (exception machinery honours the model
  too).
- **Deviation (resolved at build):** `quality.py` + `scenarios.py` ported
  verbatim — `process.py` imports both at module level, and restructuring
  into seams would be a redesign ("port, not redesign" governs). Ports are
  byte-identical (test-pinned); m1 remains the canonical home; m3 does not
  re-prove their suites. `sentences.py` was not needed; `watchdog`/
  `mcp_server` stay in m1/m2. Open decision 3 updated accordingly.
- Replay mechanics noted for L3: a fresh DB has no horizon, so `Store()`
  open() projects nothing — `replay()` is the explicit recovery path. The
  migration test takes it deliberately on both stores.

Gate status: **L1 VERIFIED** — proceeding to L2.
