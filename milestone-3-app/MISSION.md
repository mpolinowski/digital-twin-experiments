# MISSION — milestone-3-app · "The Honest Listener" · Stage 2 + P1′ perception

> Source of truth for the build. Drafted from `DRAFT.md` (Mike's seed, 2026-12-26)
> + `../ROADMAP.md` stage 2 + the repo foundations (skill `creating-a-digital-twin`
> → `references/ingestion-standards.md`, `asset-hierarchy.md`, `vision-pipeline.md`).
> Every gate below is verified with tool output before the phase closes — never
> self-certified. Keyword-packed on purpose: these are the goals.

## Mission

ROADMAP stage 2's goal, verbatim: **the twin never lies about what it doesn't
know.** The twin stops reading spreadsheet drops and starts **listening to the
factory**.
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

## Source interface specs (layer cake — written before the adapter exists)

AMS 300-1 convention: every source gets its interface spec down before a
line of adapter code. Three layers per source; INSTAR cam 224 is the first
(and only) source this leg, the seam stays per-source for the fleet
(open decision 4).

### Source: INSTAR cam 224 (`cameras/224/`)

**Layer 1 — physical connection.** IP camera on the plant LAN
(`CAM_1_IP`), powered 24/7. Publishes to — and only to — the shared MQTT
broker at `MQTT_BROKER:MQTT_PORT` (observed: same host as the camera,
192.168.2.224:1883). The broker is shared with other devices (~1743
topics): the twin subscribes **narrow** (`cameras/<mqtt_id>/status/#` +
`cameras/<mqtt_id>/mute/state/#`, QoS 1), never `#`.

**Layer 2 — reliable transmission.** MQTT 3.1.1 over plain TCP, username/
password auth (`MQTT_USER`/`MQTT_PASSWORD`). QoS 1 (at-least-once) for all
subscriptions. **No TLS on this source** — LAN-only broker, recorded as a
limitation, not glossed. Retained config tree (~660 topics under
`status/**`) replays on subscribe: a fresh twin gets full camera config
for free, and reconnects resync (subscribe happens in `on_connect`, so
retained state re-arrives on every reconnect — netops p2 discipline).
Per-source sequence numbers are stamped by the adapter at ingest (Sparkplug
discipline); gaps between consecutive seqs are L3's `source_gap` business.

**Layer 3 — function-access protocol.** Two directions:
- *Ingest (camera → twin):* topics `cameras/224/status/**` and
  `cameras/224/mute/state/**`. Payload contract (observed on the wire,
  never guessed): `{"val": "…"}` wrapper everywhere, **values are
  strings**; `triggers`/`object` are bitmasks (decode bitwise; unknown
  bits preserved and reported, never dropped); `objects` is the 8-slot
  YOLO array (`class`/`confidence`/`x`/`y`/`w`/`h`, `"none"` pads unused
  slots); `snap/base64` carries `data:image/jpeg;base64,…` data URIs;
  `mute/state/*` are keepalive heartbeats.
- *Injection (twin → camera, evidence runs only):*
  `GET /param.cgi?cmd=testmqtt&active=1&object=1` with HTTP Basic auth
  (`CAM_1_HTTP_USER`/`CAM_1_HTTP_PASSWORD`) → HTTP 200 `response="200"` →
  the camera publishes a simulated detection within seconds. This is the
  evidence-run trigger; **never a test dependency, never autonomous.**

**Fail-closed rules.** A message that cannot be decoded is recorded
loudly (stderr + counter), never silently dropped and never invented into
the log. A transmission gap is an event (L3), not a shrug. The adapter
writes to the canonical log and nowhere else — it never actuates the
camera (read-only shadow; the CGI injection is a human-triggered evidence
activity, not a loop).

**Canonical event mapping** (applied by `mapping.json`, data not code):

| Wire topic | Canonical event | Notes |
|---|---|---|
| `status/alarm/triggered` (`val` 1/0) | `detection_observed` | `alarm_state`: fire / clear — one class, the episode pair correlates at read time (L4) |
| `status/alarm/triggered/triggers` | `detection_observed` | bitmask → flags + `unknown_bits` preserved |
| `status/alarm/triggered/object` | `detection_observed` | bitmask → flags |
| `status/alarm/triggered/objects` (+ `/manual`) | `detection_observed` | decoded 8-slot array |
| `mute/state/*` | `heartbeat` | keepalive |
| `status/task/photoseries/snap/base64` | `snapshot_captured` | event cites sha256 + byte count; the JPEG lands in `run/snapshots/` (derived artifact, never the blob in the log) |

One canonical event per wire message — no adapter-side episode buffering:
the adapter holds no accumulated state, correlation is a read-side concern
(same discipline as `health.py` being a pure function of events).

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

- [x] `paho-mqtt` added as the **sole new runtime dependency** (pure Python, no
      native deps). **Deviation logged:** m1/m2 were stdlib-only; MQTT is the
      product here, a hand-rolled 3.1.1 client is ~400 lines of protocol code for
      zero product value. Pinned in `pyproject.toml` + `uv.lock`.
- [x] `adapter.py`: subscribe → declarative mapping table (`mapping.json`) →
      canonical events. Mapping is data, not code (Ditto declarative-payload
      precedent; Fischertechnik `GatewayServiceConfiguration`).
- [x] Sparkplug discipline for twin-internal sources: topic namespace
      `spBv1.0/{GroupID}/{Verb}/{EdgeNodeID}`, per-source sequence numbers,
      identity-vs-measurement separation. **Not** Sparkplug B protobuf on the wire.
- [x] Layer-cake interface spec per source written down **before** the adapter
      exists (AMS 300-1 interface requirements): physical connection → reliable
      transmission (TLS/QoS/retain) → function-access protocol. INSTAR topic
      schema documented from the live broker, not guessed.
- [x] `emulator.py`: deterministic (seeded), publishes camera topics, **plants
      perception failures on demand** (occlusion gap, double-count from overlapping
      cameras, stale detection after unit moved).
- [x] **Live-camera evidence run:** real INSTAR camera (192.168.2.224, verified up
      2026-12-26) plugs into the same seam as just another source. Credentials via
      env. Evidence = broker connection + topic subscription + events ingested.
      Never a test dependency.
- Gate: test output (emulator-driven, no network) + live-camera evidence-run log

### L3 — Lifecycle + health (2.3 + 2.4)

- [x] `lifecycle.py`: birth/death → `source_online`/`source_offline`; per-source
      sequence → gap detection → `source_gap` events; reconnect with backoff;
      **fail-closed** — on reconnect emit gap events + health update, never
      backfill silently (`ingestion-standards.md`).
- [x] **Trichotomy proven:** "camera offline" ≠ "broker down" ≠ "torn tail" —
      three planted scenarios, three distinct health states, each provable from
      the log alone (ROADMAP 2.3: the watchdog can tell them apart).
- [x] `health.py`: derived health doc (last-seen, birth/death state, gap count per
      source) = **pure function of (events, t)** — same discipline as m2's panels
      (scrub-safe, no accumulated state).
- [x] `viewer.py`: Rerun blueprint — health panel (per-source status + gaps) +
      floor + detection overlays. **Deviation logged** vs ROADMAP 2.4's "Babylon.js
      panel" wording: Rerun is the perception-native viewer (H1 recipe:
      `cam/<id>/image` + `Boxes2D` detections on a shared timeline); the health
      doc's discipline is renderer-agnostic, and the Babylon health panel is a
      later polish item (m4 consumer surface or post-6), not this leg's gate.
- [x] Exit-test seed: broker kill mid-shift → twin names which sources gapped and
      for how long → broker restart + source rebirth → replays clean.
- Gate: test output (trichotomy, gap accounting) + broker-kill demo transcript

### L4 — Perception (P1′ + P4 item 4)

- [x] `perception.py`: detections → canonical events with **provenance**
      (`camera_id`, ts, confidence, frame ref, `method`=emulator|camera).
      Vision-derived unit ids; barcode/QR/RFID remains primary identity, vision
      re-ID is fallback flagged `meta.source: "vision"` (`vision-pipeline.md`).
- [x] Detection overlays in the viewer: `cam/<cam_id>/image` +
      `cam/<cam_id>/detections` (Boxes2D, same timestamp) — H1 recipe; one shared
      `shift` timeline scrubs feed + boxes + floor together. *("Same timestamp"
      deviation logged at the L4 verification entry: the wire carries no
      snapshot↔frame correlation id, so pairing would be fabrication; each
      record logs at its own timestamp on the one shared `shift` timeline.)*
- [x] `registration.py`: camera↔scene — floor homography per camera → project
      detections onto the floor; `cameras.json` `{cam_id, K, distortion, R, t,
      frame}`. **Acceptance:** reprojection error < ~5 px on test points; 10
      detections land on the right floor zones before wiring into the twin
      (`vision-pipeline.md` acceptance gate).
- [x] **Planted perception failures** (each caught and named, per run — m1's
      "injection passes gates, watchdog catches" discipline extended to
      perception): double-count from two overlapping cameras; detection arriving
      after the unit moved; occlusion gap. The twin names **which** it caught.
- Gate: test output (each planted failure caught + named) + detection-overlay
  recording + registration check (reprojection-error numbers)

### L5 — Retention design (2.5)

- [x] `retention.py`: per-event-class retention policy (design + doc now;
      **enforcement/drills land in milestone-6-app 5.5**).
- [x] Compaction + snapshot boundary semantics documented; recovery = replay
      (rehearse on a real snapshot: compacted snapshot replays to identical state).
- Gate: test output (snapshot→replay reproduces) + retention policy doc committed

## Exit test (whole app)

- [x] Broker kill mid-shift → twin names which sources gapped and for how long,
      replays clean afterwards.
- [x] "camera offline" ≠ "broker down" ≠ "torn tail" — all three distinguishable
      from the log alone.
- [x] One planted perception failure per run, caught and named.

## Success criteria (whole app)

- [x] The twin listens over MQTT with Sparkplug-style discipline: declarative
      mapping, per-source sequence, birth/death lifecycle, gap events (L2–L3).
- [x] The health doc is a pure function of (events, t) and renders in the viewer
      (L3).
- [x] Perception: detections carry provenance, overlay the feed, register to the
      scene, and the planted perception failures are each caught and named (L4).
- [x] Retention policy designed + snapshot/replay rehearsed (L5).
- [x] pytest green at every phase; emulator-driven tests network-free; read-only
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

- pytest **10/10 green** (`tests/test_l1.py`): ported modules byte-identical to
  m1 (7 files, `cmp`-pinned); registry dump versioned + JSON-serializable;
  registry covers the full m1 emitter vocabulary and its declared telemetry
  matches the quality model (both added when the model was finalized at L2 —
  the original L1 commit carried 8 tests);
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
  *(Model finalized at L2 → **3.1.0**: `detection` re-framed as
  camera_source telemetry, `snapshot_captured` declared, entity-ref
  validation hardened — see the L2 entry.)*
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

### L2 — MQTT adapter + camera emulator (2026-12-26)

- pytest **34/34 green** (L1 10 + L2 24, `tests/test_l2.py`): no mocks, no
  network. Recorded wire fixtures (the observed INSTAR contract: `{"val"}`
  single-key wrapper, trigger/object bitmasks, 8-slot YOLO arrays,
  base64-JPEG snapshots) run through the **real** `IngestPipeline` on real
  `tmp_path` files; the paho shell itself is proven only by the live run
  below — the camera is never a test dependency.
- **Registry finalized at 3.1.0** (MINOR per its own bump policy): 5 kinds,
  **34 classes** (28 plant + 6 ingestion). `detection` is NOT an entity kind
  — a detection has no lifecycle and no lineage; correlation is a read-side
  concern, so `detection_observed` carries family=`camera_source`.
  `snapshot_captured` declared. Entity-ref validation hardened: every
  `entity_id`/`parent_id`/`box_out_id`/`can_id`/`source_entity_id` must
  resolve to a declared kind prefix. No committed log contains ingestion
  events → nothing stops validating.
- `mapping.json` (routing is data): exact/prefix rules, first match wins,
  named decode vocabulary in code; refuses a stale `registry_version` and a
  bare `#` subscription at load. The retained config tree (~660 topics) is
  counted-and-ignored by design — the mapping declares interest, nothing else.
- `adapter.py`: pure `IngestPipeline` core (no MQTT near it) + thin paho 2.x
  shell (`CallbackAPIVersion.VERSION2`, `ReasonCode.is_failure` — never
  `int(reason_code)`; narrow subscribe `cameras/<id>/status/#` +
  `mute/state/#` QoS 1 in `on_connect`). Decode is fail-closed: `ParseError`
  counted, printed to stderr, run exits non-zero — nothing invented into the
  log. Per-source `seq` + `ING-` event ids resume from the log (a restart
  never renumbers). Snapshots: JPEG to `run/snapshots/<sha256>.jpg`, event
  cites sha256 + byte count + relative path; the blob never enters the log.
- **Ingestion write path (documented divergence):** `Store.emit()` rejects
  event types without a projector (the store is byte-identical to m1,
  test-pinned — it will not be bent), so ingestion events cannot flow
  through it. The adapter owns a second canonical stream, `ingest.jsonl`:
  append-only, same torn-tail discipline (`iter_jsonl`), validated against
  the **same** registry (`validate_log` in every summary), no projection of
  its own (consumers read events directly — same philosophy as `plant.db`
  being rebuildable). One discipline, two streams.
- Sparkplug checkbox, precisely: per-source sequence numbers and
  identity-vs-measurement separation are implemented (seq per source; the
  heartbeat's `val` is the measurement). The `spBv1.0/...` wire namespace is
  for future twin-internal sources — none exist yet; the camera's wire is
  the camera's wire, not renamed.
- `emulator.py`: seeded + deterministic; 4 scenarios plant perception
  failures **at the wire level** (naming them is L3/L4's read-side job):
  `occlusion` → fire + bitmasks arrive, detection array and snapshot never
  do; `double` → same frame twice back-to-back; `stale` → detection frozen
  while trigger masks and heartbeats move on. Evidence (all four, seed 42):
  10/6/10/11 ingested, 0 decode failures, 0 registry violations.
- **Live-camera evidence run** (2026-12-26, `m3-adapter --live`, 45 s
  window, credentials from gitignored `.env`): CGI `testmqtt` → HTTP 200;
  both narrow subscriptions confirmed on connect; **11 real events**
  (6 `detection_observed`, 5 `snapshot_captured`), **0 decode failures**,
  0 registry violations; 725 retained-config topics counted-and-ignored;
  real fire→clear lifecycle in the log (`ING-000002` fire → `ING-000006`
  clear); decoded real bitmasks (triggers `area1`, object `person`, 0
  unknown bits); **5/5 snapshot sha256 citations verified** against real
  1280×720 JPEGs on disk (`run/ingest.jsonl` + `run/snapshots/` committed —
  the citations must resolve inside the repo). The `objects` YOLO array was
  not published by `testmqtt` in this window; that path is proven by
  fixtures + emulator instead, and the log records what actually arrived.
- Deviation (logged at build, unchanged): paho-mqtt is the sole new runtime
  dep; env naming follows `.env.example` (`MQTT_BROKER`, `CAM_1_MQTT_ID`, …)
  which supersedes the MISSION's `INSTAR_MQTT_*` wording.

Gate status: **L2 VERIFIED** — proceeding to L3.

### L3 — Lifecycle + health (2026-12-27)

- pytest **57/57 green** (L1 10 + L2 24 + L3 23): no network, no MQTT, no
  mocks — the REAL `LifecycleMonitor` + `IngestPipeline` drive real
  `tmp_path` logs, read back with the REAL `health` reader. The monitor is
  steered through its seams (`transport_connected`/`transport_lost`/
  `check_silence`/`ingest`) with a fake float clock; birth/death/gap facts
  are written down, and every verdict is re-derived from records alone.
- **Trichotomy proven from the log alone:** three planted scenarios → three
  distinct states. `camera_offline` — transport story intact, source silent
  (declared `silent_camera`, or derived from the silence threshold when no
  declaration stands); `broker_down` — the connection side declared
  `broker_disconnect`, not yet reborn; `torn` — torn tail AND no complete
  trailing death declaration, so state is unknowable. A complete trailing
  `source_offline` still stands under a torn log: the doc flags `log_torn`
  instead of overriding the declaration.
- Gap accounting is fail-closed: `transport_blind` (broker-caused) and
  `camera_silent` (camera-caused) keep their own reasons; the window is
  `gap_start`→`gap_end` (measurable in seconds) and the missed count is
  honestly noted "unmeasurable: the wire carries no sequence" — the window
  itself is the evidence, never a backfill. `seq_hole` is named against the
  log's real seq set (not a stale in-memory counter); the resume-scan dedups
  already-named ranges by overlap, so restart never duplicates accounting.
- `health.health_doc(events, t, silence_threshold_s, torn_tail)` is a
  **pure function**: same inputs → same JSON-serializable doc, no clock/IO/
  state inside; `t` is a real input — scrubbing changes derived silence,
  never history. `read_ingest_log` reports torn/corrupt lines **as data**
  (deliberate deviation from `store.iter_jsonl`, which raises: the observer
  must not die on dirt). `m3-health` CLI: doc + exit codes.
- **Broker-kill exit-test demo** (host mosquitto on 18883, REAL paho
  `MqttSource`, the emulator as wire publisher — nothing mocked): SIGKILL
  mid-shift → `source_offline(broker_disconnect)`; restart → backoff
  reconnect → first wire message → `source_gap(transport_blind)` recorded
  BEFORE `source_online(rebirth)`. **14/14 assertions PASS, exit 0.**
  The canonical log, the whole incident in order:

      ING-000001  heartbeat            seq=1
      ING-000002  source_online        reason=birth
      ING-000003  detection_observed   seq=2
      ING-000004  detection_observed   seq=3
      ING-000005  detection_observed   seq=4
      ING-000006  detection_observed   seq=5
      ING-000007  snapshot_captured    seq=6
      ING-000008  heartbeat            seq=7
      ING-000009  source_offline       reason=broker_disconnect
      ING-000010  detection_observed   seq=8    <- first wire msg after rebirth
      ING-000011  source_gap           reason=transport_blind  window 16:09:41->16:09:48 (7 s blind)
      ING-000012  source_online        reason=rebirth
      ING-000013  detection_observed   seq=9
      ING-000014  heartbeat            seq=10

  Assertions: one broker_disconnect declaration; one transport_blind gap
  with a measurable window; missed count unmeasurable; gap recorded before
  the rebirth (accounting first); exactly one birth; wire seq contiguous
  1..10 — nothing fabricated in the blind window; final state `online`,
  zero open gaps; registry clean; scrub to t+1h → history immutable,
  derived verdict tracks the silence (`camera_offline`/`silence_threshold`
  — the pure function doing its job, not a stale "online"); headless viewer
  replays the incident log cleanly (14 events, exit 0). Transcript:
  `/tmp/opencode/m3-brokerkill/transcript.txt` — a one-off evidence run in
  the same category as L2's live-camera run; the re-runnable proof of the
  same behaviour is `tests/test_l3.py` (no network).
- Backoff: paho `reconnect_delay_set(min_delay=1, max_delay=30)`; a
  `_stopping` flag separates planned shutdown (clean DISCONNECT, not a
  fault) from unplanned drops (which the monitor records with the reason).
- `viewer.py` (Rerun 0.47): the H1 camera recipe — `cam/<id>/image`
  (`rr.EncodedImage(path=...)`; `rr.Image(bytes)` fails on encoded JPEG) +
  `cam/<id>/detections` `Boxes2D` (XYWH enum) on one shared `feed`
  timeline; the 2D view's origin is the CAMERA ROOT so the image and its
  sibling boxes share one subtree (an image-path origin silently drops the
  boxes). Static floor from `zones.py` (pads, labels, conveyor seams — m3
  ingests camera data, not entity events, so no entity dots; rendering them
  would be invented). Health panel = `health_doc` at the end of the replay,
  a markdown `TextDocument`. The wire carries **no correlation id** between
  a snapshot and a detection frame → each is logged at its own timestamp;
  pairing them would be fabrication (landing detections on the floor is
  L4's `registration.py` job). **Deviation (logged):** ROADMAP 2.4's
  "Babylon.js panel" → Rerun is the perception-native viewer; the health
  doc's discipline is renderer-agnostic.
- Registry: **no bump** — 3.1.0 stands. The trichotomy rides on `reason`
  inside the existing `source_online`/`source_offline`/`source_gap` classes;
  `validate_record` has no per-class payload schema for ingestion classes,
  so lifecycle payloads validate freely as long as `source_entity_id`
  resolves to a `CAM-` prefix. A full lifecycle episode (birth → broker
  down → rebirth) validates clean: 0 violations, 0 undeclared types.
- Known limit, documented in `lifecycle.py`: an adapter that dies *silently*
  (SIGKILL) leaves no disconnect record — from the log alone that is
  indistinguishable from a silent camera. That is why the exit test runs a
  real broker against the real adapter process, and why `health.py` reports
  `silent_for` as a number, not just a verdict.
- README synced: registry reference 3.0.0 → 3.1.0 (the model was finalized
  at L2; the README carried the stale number).

Gate status: **L3 VERIFIED** — proceeding to L4.

### L4 — Perception (2026-12-27)

- pytest **90/90 green** (L1 10 + L2 24 + L3 23 + L4 33): same discipline —
  no network, no MQTT, no mocks. Every test drives the REAL
  `IngestPipeline` (emulator scenarios or synthetic wire frames) against a
  temp log, and the read side (`perception_doc`) is a pure function of the
  records read back — same inputs → byte-identical doc (pinned).
- **Registration acceptance gate (vision-pipeline.md), as numbers:**
  `cameras.json` ships a verified synthetic calibration for CAM-224
  (look-at basis; the fail-closed loader enforces det(R)=+1, 5 distortion
  coeffs, frame ∈ {world, camera_link}, non-zero focal, unique cam_id —
  each rejection is a test). `m3-registration` on the standard test points
  (7 zone centres + 4 pad corners each = 35 points): **35/35 resolved,
  max re-projection 5.7e-14 px** (mean 3.2e-15; floor round-trip
  2.3e-15 m) — machine precision because the synthetic lens is
  zero-distortion; the distortion path is proven **live**, not dead code,
  by its own test: a warped model shifts zone-centre pixels by 9.3 px and
  still round-trips at 3e-12 px. Homography ≡ full pinhole model on z=0
  to 1.1e-13 px (one geometry, two paths). Horizon rays near the 200 m
  bound get `None`, never a fabricated floor hit.
- **The 10-detection zone gate, through the whole path:** 10 ground-truth
  floor points (7 zone centres + 3 in-pad jitter) forward-projected into
  wire-exact bboxes → written through the REAL pipeline (registry-validated
  canonical log) → back-projected by the read side: **10/10 land on their
  ground-truth zone**. Asserted both directly (`localize_detection`) and
  through wire→log→doc, so the gate tests the shipped calibration, not a
  private copy of the math.
- **Provenance:** every detection carries `camera_id`, `ts`, `confidence`,
  `frame_ref` (resolves to the real `detection_observed` record, ts equal
  to its `at`), and `method` — stamped by the adapter at ingest (the
  pipeline knows its own mode; the `None` default keeps pre-L4 callers and
  their logs byte-identical). Records from before the stamp report
  `unattributed` — honestly, never guessed (pinned). The reid seam flags
  `meta.source: "vision"` (vision-pipeline.md convention: barcode primary,
  vision re-ID fallback flagged); the seam exists before the fallback does,
  so nothing gets retro-fitted later.
- **Pads are not sightings:** the wire's 8-slot YOLO arrays use `"none"`
  slots as padding (L2 contract: the canonical log preserves every slot —
  evidence stays raw). The read side separates: pads are counted per frame
  as `pad_slots`, never a detection, never overlaid, never back-projected
  (a zero-area pad box would draw a fake floor hit at pixel (0,0)). The
  viewer applies the same split; a test pins log-vs-doc pad accounting on a
  real run.
- **Planted failures — each caught AND named, per run** (seed 42, one run +
  one doc per scenario; CLI exit codes match): `occlusion` →
  **occlusion_gap**, exit 1 (evidence: fire/clear ids, both bitmask events,
  0 detection frames); `double` → **double_count**, exit 1 (both arrival
  event ids, `moved_evidence: null` — nothing moved between, the
  overlapping-camera signature); `stale` → **stale_detection**, exit 1 (the
  failure names the trigger-mask change that arrived *between* the two
  arrivals of the frozen frame — the movement evidence, not just "it
  repeated"); `nominal` → clean, exit 0. Naming is pure read-side
  derivation from the log alone: the emulator plants wire-level facts, the
  read side names them (m1's discipline extended). Episode correlation
  (fire→clear) happens at read time — the adapter holds no state; a clear
  without fire is an anomaly, never smoothed into an episode; an episode the
  log never closes stays open.
- **Viewer (Rerun 0.47):** the shared **`shift`** timeline replaces L3's
  `feed` — image + boxes + floor hits + health scrub together (pinned:
  every `set_time` call in a replay names `shift`, nothing else). Floor
  hits land under `world/cam/<id>/floor_detections` as `Points3D` at
  z=0.2 (pad top + margin), zone-coloured, off-pad grey, labelled
  `"class @zone"` / `"class (off-pad)"`. Evidence run (nominal, seed 42):
  `events=11 cameras=1 calibrated=1 floor_hits=4 torn=False` — the 4 are
  honest: emulator random bboxes mostly miss the narrow floor band
  (v∈[231.5, 272.6] px); 3 resolve off-pad (grey), 1 lands on `canning`.
  Overlay recording `/tmp/opencode/m3-l4/view.rrd` + screenshot
  `overlay-2d.png` (detection box over the camera view, `shift` timeline,
  health panel, entity tree `cam/` + `world/cam/` + `world/zones`);
  transcript `/tmp/opencode/m3-l4/transcript.txt` (registration numbers +
  all four scenario runs). The re-runnable proof of the same behaviour is
  `tests/test_l4.py` (no network) — same evidence category as L3's
  broker-kill demo.
  - **Deviation (logged):** the gate wording says image + Boxes2D "same
    timestamp", but the wire carries **no correlation id** between a
    snapshot and a detection frame (L3's finding) — pairing them would be
    fabrication. Each record logs at its own record's timestamp on the one
    shared `shift` timeline; the timeline is the synchronisation, not a
    fake pairing.
- **Registry: no bump — 3.1.0 stands.** Failure naming adds no entity kinds
  and no event classes; the `method` payload key rides the existing
  `detection_observed` class (`validate_record` tolerates extra payload
  keys; read-side docs are printed, never written into the log — pinned:
  the CLI leaves the run dir untouched). Pinned by test.
- CLI: `m3-registration` (calibration report; exit 1 if any test point is
  unresolved or ≥ 5 px), `m3-perception` (doc; exit 1 on named failures,
  torn tail, or corrupt records).

Gate status: **L4 VERIFIED** — proceeding to L5.

### L5 — Retention design (2026-12-27)

- pytest **113/113 green** (L1 10 + L2 24 + L3 23 + L4 33 + L5 23): no
  mocks, no network — real sqlite files, real event logs. Every rehearsal
  compares a full state fingerprint: all 15 tables, order-insensitive row
  lists, duplicates included. "Identical state" means the same facts, not
  the same physical order — and the tests hold both paths to it.
- **Policy design (ROADMAP 2.5):** `ClassPolicy` for every declared
  registry class, fail-closed — `policy_for` raises on an undeclared class
  (no silent default). Three tiers: **ledger** (27 business-fact classes,
  every line is evidence), **telemetry** (4), **lifecycle** (3). `state`
  is `projected` (has a projector; folds into snapshots losslessly) vs
  `log-only` (state lives in read-side pure docs; recovery is a full
  re-read) — pinned to the store's `PROJECTORS` table by the consistency
  check, so policy/registry/store cannot drift apart silently
  (`m3-retention policy --check`). `log_retention = forever` for EVERY
  class: append-only is an invariant, not a per-class choice — in an
  append-only world the only storage retention can reclaim is
  payload-adjacent blobs: `snapshot_captured` JPEGs, 30 days hot
  (2 592 000 s) for operational runs; committed evidence runs pin their
  blobs in the repo and are never expired; expiry (m6 enforces) is
  recorded, never silent, and a citation degrades to "blob expired" —
  never a broken citation. Enforcement (cadence, expiry, drills) is
  milestone-6-app 5.5, whose MISSION already pins the shape: compaction
  writes a NEW snapshot, the store stays append-only.
- **Snapshot boundary semantics:** a snapshot is a NEW file
  (`SNAP-<seq>-<sha8>.json`) citing its derivation — boundary event
  id/seq, covered lines + bytes, sha256 of the covered prefix, registry +
  retention versions, findings-sidecar state at snapshot time. The dump
  is **data-only** (INSERTs, FK-topological table order —
  `PRAGMA foreign_keys = ON`): the schema is the store's own contract and
  `Store` applies it on restore; a full `iterdump` would collide with it,
  and a snapshot embedding the schema invites exactly the drift the
  version checks exist to catch. Snapshots are new files only — re-taking
  at an existing boundary is refused, never overwritten; the physical log
  is byte-pinned before/after in tests and sha256-identical in the
  evidence run.
- **Recovery = replay, rehearsed on real logs (the headline):** snapshot
  → restore → replay the tail after the boundary → state-identical to a
  full replay of the same log, all 15 tables:
  - committed m1 log (263 events, final boundary, empty tail): 155 rows,
    `identical: true`;
  - **run-m3 pair** (266 events + findings sidecar whose one finding is
    resolved THROUGH the log at EV-000266), boundary EV-000133: 133 tail
    events, 157 rows, `identical: true` — the ON CONFLICT /
    resolved-protection path proven end-to-end: the sidecar says `open`
    (append-only, never rewritten), the dump carries the open mirror, the
    tail resolves it, the final re-sync does not reopen it — FND-W-001
    lands `resolved`, `event_id NULL` (sidecar-mirrored);
  - seeded scenario log, mid boundary EV-000160: 103 tail events,
    `identical: true`;
  - plus a finding opened before the boundary and resolved AFTER it
    (planted sidecar + `finding_resolved` EV-000264, boundary 263):
    recovery reproduces the full replay's row exactly.
- **Refusals are loud and name the fallback — full replay from the log,
  which always works:** log truncated below the boundary; one byte
  altered inside the covered prefix (the prefix hash catches it); foreign
  snapshot format / retention major / registry version (m6's 5.6 schema
  versioning is the seam that will relax the registry pin with
  migrations); recovery into an existing database (recovery builds a
  fresh projection, never patches); boundary that is not a committed
  record. A **torn tail after the boundary** is not a refusal: the
  store's quarantine discipline applies (debris → `.torn`, announced),
  recovery still equals the full replay of the healed log — pinned.
- **CLI:** `m3-retention policy [--check]` — one mode, one JSON document
  (the evidence run caught the first cut printing two documents back to
  back — hostile to piping; fixed + pinned); `snapshot --events
  [--boundary-seq] [--out-dir]`; `rehearse --events --snapshot` (exit 0
  only when `identical`). Default snapshot placement:
  `run/entity-snapshots/` — a newly declared location (`run/snapshots/`
  belongs to the ingest stream's camera blobs, L2; the run/ layout names
  files, not directories, so the directory is declared here).
- **Registry: no bump — 3.1.0 stands.** Retention adds no kinds and no
  classes; the policy table keys off the declared 34, and its consistency
  report pins it to the store's projector table.
- Decisions logged: (1) data-only dump vs full `iterdump` — rationale
  above; (2) the six ingestion-lifecycle classes live in the ingest
  stream (`ING-` ids, adapter-written): the policy covers the declared
  vocabulary, snapshots cover the entity log — snapshotting an ingest log
  fails loudly at replay (no projector), not silently; (3) the policy
  doc is the module docstring + this entry (the entity map carries
  `retention.py` as the module; no separate doc file was planned).
- **Success-criteria status:** five of six checked — each proven by tool
  output in the entries above. The sixth (evidence → `assets/`) stays
  open by design: canonical logs + snapshot blobs are committed (L2),
  demo transcripts are evidence-run artifacts referenced from this file
  (repo convention — evidence runs live in `/tmp/opencode/` and are
  quoted here), and the recordings are Mike's per the split (agent
  produces screenshots + transcripts; video stays with Mike).

Gate status: **L5 VERIFIED** — all legs + exit test proven; milestone-3
build complete (pending Mike's review + `assets/` recordings).

---

## Review verification pass (2026-12-27)

`REVIEW.md` (Mike's) — every claim verified with tool output, nothing
self-certified. Confirmed issues fixed; suite re-run green.

- **Verified — suite:** 113 passing at review time (5 files, real files,
  no mocks). Re-run after fixes: **114 passed** (113 + the new regression
  test `test_resume_truncates_the_uncommitted_torn_tail`).
- **Verified — store lineage:** `store.py` byte-identical to
  milestone-1-app's (diff-verified); durability trio present. Untouched
  by this pass — the m1 lineage is sacred.
- **Verified — structural references:** health.py:59–63 declares the five
  states (online / camera_offline / broker_down / torn / unknown);
  retention.py:44–57 carries the snapshot-as-optimization framing with
  the full-replay fallback that "always works."
- **Verified — oracle:** `uv run m6-versioning replay
  ../milestone-3-app/run/events.jsonl` → REPLAYABLE, 263 events. Oracle
  sha256 `2a50445c…d6d40` unchanged (re-checked at pass end).
- **Fixed (High) — writer fused a torn tail on restart:** the adapter now
  truncates the uncommitted tail before its first append on resume
  (`_truncate_uncommitted_tail` — m6's reference implementation, ported
  byte-identical), so a post-crash restart cannot fuse the next record
  onto a fragment and silently drop a committed record. Pinned by the new
  test: seeded torn log → resume → ingest → fragment gone, committed
  record stands, fresh record joins as a complete parseable line, ids
  continue from the log. The same backport landed in the milestone-4/5
  adapters (byte-identical files) with a regression test in each app.
- **Fixed (Low) — .env credentials:** sanitized to obviously-dev
  placeholders (the m4/m6 `.env.example` pattern). The prior values were
  camera/broker admin credentials for 192.168.2.224 — they read as
  factory defaults, but were backed up to `/tmp/opencode/m3-review/
  env.backup` before the overwrite. **Rotation is Mike's call** —
  hardware credentials can't be rotated from here; rotate if they were
  ever real.
- **Fixed (Low) — run artifact inside the source tree:** `run/events.jsonl`
  added to `.gitignore` with the reconciliation written down: the oracle
  is regenerable and sha-pinned by the verification log (the m5 suite
  re-checks the digest against a freshly generated log); the tracked
  evidence remains `run/ingest.jsonl` + `run/snapshots/`. The oracle is
  deliberately never committed.
- **Noted:** the review's "113 tests" count is pre-fix; the suite is 114
  now. Every other claim in the review holds under tool output.

Gate status: **REVIEW VERIFIED (m3)** — 114/114 green; torn-tail writer
heal + credentials hygiene + gitignore reconciliation shipped; sacred
digests unchanged (m1 `b828439a…7c1`, m3 oracle `2a50445c…d6d40`).
