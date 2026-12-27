# Milestone 3 App — The Honest Listener

**Status: built and verified.** All five gates (L1–L5) passed with tool-output evidence recorded in [MISSION.md](MISSION.md); REVIEW hardening applied (`REVIEW.md`). Suite: **114 passed** (`uv run pytest tests/ -q`, no network, no mocks). Evidence artifacts regenerate under `run/` (gitignored) from the commands below.

MQTT ingestion with Sparkplug-style discipline, and the camera as a sensor —
the leg that turns the plant's event log into a **perception-native digital
shadow**: append-only canonical log, declarative topic→event mapping,
fail-closed source lifecycle (birth/death/gap, never silent backfill),
deterministic camera emulator with plantable perception failures, and a
read-only Rerun viewer.

Everything here honours the milestone-1 discipline: the canonical log is
append-only and never mutated, the SQL projection is a rebuildable derived
read side, tests use no mocks and no network, and every finding cites the
events it derives from. The ported plant core (process/store/zones/motion)
is byte-identical to milestone-1-app; the formal asset model
(`registry.py`, v3.1.0) is the schema everything else keys off.

**Gates, evidence, and deviations live in [MISSION.md](MISSION.md)** —
that file is the build spec and the verification log; this README points at
its goals, it does not restate them.

## Roadmap fit

Covers [ROADMAP](../ROADMAP.md) **Stage 2** plus **P1′** perception:

| ROADMAP item | Gate | Where |
|---|---|---|
| 2.1 asset model (static attributes vs dynamic telemetry) | L1 | `registry.py` v3.1.0 + `mapping.json` |
| 2.2 Sparkplug-style ingestion | L2 | `adapter.py` (NBIRTH/NDEATH/NDATA + LWT) |
| 2.3 lifecycle, gaps, the trichotomy | L3 | `lifecycle.py` + `health.py` |
| 2.4 health panel | L3/L4 | `viewer.py` — **Rerun, not the Babylon.js web viewer** the ROADMAP sketches; documented deviation in MISSION.md |
| 2.5 retention | L5 | `retention.py` |
| P1′ vision-derived units, provenance, registration, planted failures | L4 | `perception.py` + `registration.py` + `cameras.json` |

Exit test: broker killed mid-shift → the health doc **names the gapped
sources and the duration**, and the replay comes out clean. "Camera
offline" ≠ "broker down" ≠ "torn tail" — the trichotomy is proven, not asserted.

## Dependencies

Two, both deliberate (rationale commented in `pyproject.toml`):

- `paho-mqtt>=2,<3` — the sole new **core** runtime dep. The m1/m2 cores were
  stdlib-only; MQTT *is the product here*, and a hand-rolled client is ~400
  lines of protocol code for zero product value. Pure Python, no native deps.
- `rerun-sdk==0.47.*` — **viewer layer only** (m1 precedent). Nothing in the
  ingestion path imports rerun; a test proves the core stays stdlib + paho.

## Quickstart

    uv sync --group dev
    uv run pytest tests/            # 114 passed — no network, no mocks

    uv run milestone-3-app          # canonical shift -> run/events.jsonl
    uv run m3-registry --dump       # the declared asset model (L1)
    uv run m3-adapter               # live ingestion off the broker (L2)
    uv run m3-health                # derived health doc (L3)
    uv run m3-viewer                # Rerun: health panel + detection overlays (L3/L4)
    uv run m3-registration          # camera↔scene registration check (L4)
    uv run m3-perception            # detection events + planted failures (L4)
    uv run m3-retention             # retention policy + snapshot/replay rehearsal (L5)

Every tool takes `--help` for its flags; the MISSION verification log shows
the exact invocations used as evidence.

## Architecture

The canonical log (`run/events.jsonl`) is the single source of truth.
`plant.db` is a derived SQL projection — rebuildable by replay, never
authoritative, gitignored. The emulator stands in for the INSTAR cam in
every test; the real camera plugs into the same adapter seam as just
another source.

### Modules

| Module | Role |
|---|---|
| `registry.py` | Formal asset model — the schema everything else keys off (L1, ROADMAP 2.1) |
| `adapter.py` | MQTT adapter — the honest listener (L2): Sparkplug-style topics, birth/death/data, Last-Will |
| `emulator.py` | Seeded camera emulator — stands in for the INSTAR cam in every test |
| `lifecycle.py` | Connection lifecycle — birth, death, gaps (L3); gaps fail closed |
| `health.py` | Derived health — the read side of the trichotomy (L3, ROADMAP 2.3) |
| `perception.py` | Perception doc — the read side of P1′ (L4); detections carry provenance |
| `registration.py` | Camera↔scene registration (L4): homography accepted only under the reprojection threshold |
| `viewer.py` | Replay the ingestion log into Rerun (L3 + L4) — read-only projection |
| `retention.py` | Per-event-class retention policy + snapshot/replay rehearsal (L5, ROADMAP 2.5) |
| `store.py` | Single write path: canonical `events.jsonl` + SQL projection (`plant.db`) |
| `process.py`, `quality.py`, `scenarios.py`, `motion.py`, `zones.py` | Ported m1/m2 core — 12-step cycle, quality gates, seeded scenarios, derived motion, floor zones (byte-identical) |

### Data, not code

| File | Role |
|---|---|
| `src/milestone_3_app/mapping.json` | Declarative wire→canonical mapping: source kind `instar_cam`, topic root `cameras/{mqtt_id}`, subscribes `status/#` + `mute/state/#`; rules map `alarm/triggered` → `detection_observed` |
| `src/milestone_3_app/cameras.json` | CAM-224 synthetic calibration (ceiling camera, dock..ship line) — the live camera's snapshots are **evidence, not calibrated geometry** |

## Evidence

`run/` artifacts are gitignored — they regenerate from the commands above;
the recorded verification (tool output per gate) lives in [MISSION.md](MISSION.md).

| Artifact | Shape | What it shows |
|---|---|---|
| `run/events.jsonl` | 263 events / 66.5 KB | The canonical shift — same log the ported core produces in every milestone (m5's exit test pins its sha256 across lanes) |
| `run/ingest.jsonl` | 11 records | Live ingestion evidence off the adapter path |
| `run/snapshots/*.jpg` | 5 content-addressed JPEGs | Snapshot evidence retained by the L4/L5 drills |
| `run/plant.db` | derived | The SQL projection — rebuilt by replay, never committed |

## Example session — re-run it yourself

A verified end-to-end run of the camera-ingest leg. The emulator needs no
camera, no broker and no network, so this reproduces anywhere; `--seed 42`
makes it deterministic, so the counts below are exactly what you will see.
Stop any viewer still holding the `:9876` relay first (`Ctrl+C`).

### Nominal — detections flow, the camera panel renders

    uv run m3-adapter --emulate --run-dir test --scenario nominal --seed 42
    uv run m3-viewer --run-dir test

The adapter ingests 10 wire records — 6 `detection_observed`, 3 `heartbeat`,
1 `snapshot_captured` — with `decode_failures: 0`, `registry_violations: []`
and `undeclared_types: []`; the viewer replays them onto the shared `shift`
timeline:

    [viewer] events=11 cameras=1 calibrated=1 floor_hits=4 torn=False health={'online': 1}

![Perception tab: the detection box on the camera panel](./assets/milestone-3-app_01.png)
![Floor tab: the back-projected detection anchored on the floor plan](./assets/milestone-3-app_02.png)

→ **Perception:** the detection box (class + confidence) on the camera
panel. **Floor:** the bbox centre back-projected through the CAM-224
homography anchors on the plan — `animal @canning` here, i.e. the detection
landed in the canning zone (an off-pad hit would draw grey). Scrub to the
episode instant; the Selection panel shows the detection's `Boxes2D` data.

> **Why the camera panel shows a test card, not a photo.** The emulator's
> `snapshot_captured` payload is a 22-byte *decoder-contract* JPEG — SOI +
> APP0 + EOI, magic bytes + length + sha256, no pixels (see `emulator.py`).
> It carries no Start-of-Frame marker, so Rerun cannot extract an image size
> and would render a blank panel plus a decode error. The viewer detects an
> unrenderable snapshot and falls back to `assets/test_pattern.jpg`, a pale
> broadcast test card, so the channel reads as "transmitting, no content
> yet" and the detection box stands out on top. A real INSTAR snapshot is a
> full 1280×720 JPEG and renders directly; the fallback fires only for the
> stub — it never fabricates an image the wire did not deliver.

### Occlusion — the planted failure (the money shot)

    uv run m3-adapter --emulate --run-dir test-occ --scenario occlusion --seed 42
    uv run m3-perception --run-dir test-occ   # names the failure, exits 1
    uv run m3-viewer --run-dir test-occ

The occlusion scenario ingests 6 records — 4 `detection_observed`, 2
`heartbeat`, **0 `snapshot_captured`**: the alarm fires but the camera goes
blind for the episode. `m3-perception` reads the log and names it, then
exits **1**:

    "failures": [{
      "name": "occlusion_gap",
      "source": "CAM-224",
      "detail": "alarm fired but no detection frame carried a detection —
                 the camera was blind for the episode",
      "evidence": { "detection_frames": 0, "frames_received": 0, "snapshots": 0 }
    }]

The viewer replays the same window:

    [viewer] events=7 cameras=0 calibrated=0 floor_hits=0 torn=False health={'online': 1}

![Occlusion run: the blind camera window renders nothing — honestly](./assets/milestone-3-app_03.png)

→ **`cameras=0`:** the camera sent *zero* snapshots this episode, so there
is no image entity to render and the panel reads "No data available." That
is the honest result, not a gap to paper over — the twin never invents an
image the wire never delivered (the test-card fallback only fires when a
snapshot *was* logged but is not decodable). The failure is named by
`m3-perception`, which is the evidence that matters.

`--scenario` also takes `double` and `stale` — same trick, different
failure.

## Screenshots — shot list

Files land in `assets/`, committed as-is; they are never regenerated or
renamed by the agent. Each caption cites the gate/event the shot proves
(m2 precedent).

**Captured** — embedded with captions in the Example session above:

- `assets/milestone-3-app_01.png` — Perception tab: the detection box
  (class + confidence) on the camera panel over the ingest log, with the
  health doc (CAM-224 online).
- `assets/milestone-3-app_02.png` — Floor tab: the back-projected detection
  anchored on the plan (`animal @canning` — in-zone draws coloured, off-pad
  grey) through the CAM-224 homography (L4).
- `assets/milestone-3-app_03.png` — the occlusion run's blind camera window
  renders nothing, honestly (`cameras=0`, no snapshot entity).

**Still to capture:**

- [ ] `m3-03-trichotomy.png` — the trichotomy, three ways: camera offline vs
      broker down vs torn tail — health doc output naming each differently.
- [ ] `m3-04-broker-kill.png` — exit test: broker killed mid-shift → gapped
      sources + duration named, replay clean.
- [ ] `m3-05-registration.png` — registration check: reprojection acceptance/rejection output.
- [ ] `m3-06-retention.png` — retention drill: per-class policy + snapshot/replay rehearsal.
- [ ] `m3-07-camera-pair.png` — paired shot: INSTAR camera web UI (live view /
      alarm state) beside the twin's `detection_observed` event at the same timestamp.

## Conventions

- Canonical log append-only; `store.py` is the single write path.
- No mocks, no network in tests — seeded emulator + real files.
- Mapping and calibration are **data** (`mapping.json`, `cameras.json`), not code.
- Fail closed: gaps are recorded, never silently backfilled.
- Viewer is read-only; the ingestion path never imports rerun (tested).
- The plant is never named: **Food Processing Plant** only.
- Mike's screenshots: `assets/`, as-is.

## Tests

`test_l1` … `test_l5` — one file per gate, asserting against real sqlite
files and real event logs.

    uv run pytest tests/ -q    # 114 passed
