# milestone-6-app · "Boring & Recoverable"

**Status: built and verified.** All five gates (R1–R5) plus the exit test and
the REVIEW verification pass, each with tool-output evidence in
[MISSION.md](MISSION.md). Suite: **84 passed** (`uv run pytest tests/ -q`, no
network, no mocks). Chaos and drill artifacts regenerate under `run/`
(gitignored).

Stage 5 of the digital-twin build: **make it survive production.**
Hardened orchestration, gateway auth, observability, a chaos suite,
backup/recovery/retention drills, and schema versioning — earned, not
promised.

**Goals, gates, evidence, and deviations live in [MISSION.md](MISSION.md)** —
that file is the build spec and the verification log; this README points
at its goals, it does not restate them.

## Roadmap fit

Covers [ROADMAP](../ROADMAP.md) **Stage 5** — exact mapping, no deviations:

| ROADMAP item | Gate | Where |
|---|---|---|
| 5.1 hardened orchestration | R1 | `deploy/` — one-command stack, broker + twin + gateway + consumer |
| 5.2 authn / RBAC at the edge | R1 | `deploy/gateway/gateway.py` — stateless edge, policy-as-data |
| 5.3 observability + alerting | R2 | `observability.py` — OTel metrics/traces, JSON logs, health-doc alerting |
| 5.4 chaos suite | R3 | `chaos/runner.py` + `chaos/scenarios.py` — four named injections, inject → observe → assert |
| 5.5 backup / recovery / retention | R4 | `recovery.py` — snapshot, disk-loss replay, retention enforcement |
| 5.6 schema + model versioning | R5 | `versioning.py` — every event tagged; old logs replay; unknown versions named, never guessed |

The closer checklist (canonical asset model → standardized ingestion →
lifecycle → health panel → retention & versioning → observability & chaos
drills → authn/RBAC → backup/recovery) is satisfied end to end across
m1–m6; this app is where the build stops being a demo and starts being
infrastructure.

## Dependencies

Three (rationale commented in `pyproject.toml`):

- `paho-mqtt>=2,<3` — ported: the adapter's MQTT shell. Everything else in
  the ported core (lifecycle, process, quality, scenarios, store, api,
  gateway) is stdlib-only.
- `opentelemetry-api` + `opentelemetry-sdk` (R2) — the ROADMAP-named
  standard, **console exporters only**. The full OTLP exporter
  (`opentelemetry-exporter-otlp-proto-http`) is the documented seam
  (`observability.setup_telemetry`), deliberately not installed yet.
  Structured logs stay stdlib (decision, MISSION R2).

## The stack (R1)

One-command hardened dev stack — broker + twin + **gateway** + consumer.
Authn/RBAC terminate at the gateway (Ditto pattern: stateless edge,
policy-as-data); the twin behind it is a pure reader and publishes no
port. The canonical log mounts read-only — the stack serves the plant,
never rewrites it.

    cd src/milestone_6_app/deploy
    cp .env.example .env                          # tokens: config, not code
    docker compose up -d --build                  # stack up
    docker compose ps                             # every service healthy
    docker compose logs gateway                   # the edge — denials land here
    docker compose down

## Phase tools

    uv sync --group dev
    uv run pytest tests/            # no network, no mocks — 84 passed
    uv run milestone-6-app          # point at the phase tools
    uv run m6-health --run-dir run  # the health doc (m3 L3 port)
    uv run m6-observability alert --run-dir run
                                    # health doc -> alerts -> findings
                                    # sidecar (ADVISORY); console
                                    # metrics + traces on stdout,
                                    # JSON logs on stderr
    uv run m6-chaos --run-dir run/chaos --seed 7
                                    # chaos suite: partition, broker
                                    # restart, torn tail, clock skew —
                                    # inject -> observe -> assert;
                                    # same seed = byte-identical logs;
                                    # --svg renders the timeline visual
    uv run m6-recovery drill \
        --run-dir run/recovery-drill \
        --backup-dir run/recovery-drill-backup
                                    # the exit test: feed -> snapshot ->
                                    # simulated disk loss -> restore ->
                                    # replay -> health doc shows
                                    # recovery; also: snapshot (cadence,
                                    # new files only) and retention
                                    # (blob expiry recorded, log never
                                    # pruned; dry by default, --apply)
    uv run m6-versioning replay ../milestone-1-app/run/events.jsonl
                                    # schema + model versioning: every
                                    # event carries its schema tag; old
                                    # logs replay under the new schema
                                    # (read-only, never rewritten);
                                    # unknown versions are named, never
                                    # guessed. Also: vocabulary

Plus the operational surface, ported and hardened: `m6-hierarchy`,
`m6-state`, `m6-kpi`, `m6-alarms`, `m6-api`, `m6-consumer`, `m6-registry`,
`m6-adapter`. The gateway is deliberately **not** installed as a console
script — it is a deploy artifact run from `/opt/gateway` in the image,
standalone stdlib by design.

All five phases done — this is the whole app: orchestration + gateway
auth, observability, chaos, recovery drills, schema versioning.

## Architecture

The twin stays a pure reader; the gateway is the only thing that
authenticates; chaos and recovery attack the system on purpose and
assert on what survives.

### Modules (beyond the ported m4 core)

| Module | Role |
|---|---|
| `deploy/gateway/gateway.py` | Auth edge (R1 / ROADMAP 5.2): authn + RBAC terminate HERE, stateless; the twin behind it publishes no port |
| `observability.py` | Observability (R2 / ROADMAP 5.3): structured logs, metrics, traces, health-doc alerting — console exporters, OTLP the documented seam |
| `chaos/runner.py` | Chaos runner (R3 / ROADMAP 5.4): inject → observe → assert; same seed = byte-identical logs |
| `chaos/scenarios.py` | Four named injections: network partition, broker restart, torn tail, clock skew — scenarios are data the runner injects |
| `recovery.py` | Backup / recovery / retention enforcement (R4 / ROADMAP 5.5): snapshot cadence, disk-loss replay drill, blob expiry recorded — the canonical log never shrinks |
| `versioning.py` | Schema + model versioning (R5 / ROADMAP 5.6): every event tagged; old logs replay under the new schema; unknown versions named, never guessed |
| `api/server.py` | HTTP surface (R1, hardened from 3.4): stdlib `http.server`, `/v1/` routes |
| `consumer.py`, `hierarchy.py`, `statemachine.py`, `kpi.py`, `alarms.py`, `adapter.py`, `lifecycle.py`, `health.py`, `process.py`, `quality.py`, `scenarios.py`, `store.py`, `registry.py`, `emulator.py`, `motion.py`, `zones.py` | Ported m4 core — unchanged except package names; the ported suite is the contract against drift |

## Run artifacts

`run/` artifacts are gitignored — they regenerate from the commands above;
the recorded verification lives in [MISSION.md](MISSION.md).

| Artifact | Shape | What it shows |
|---|---|---|
| `run/final-chaos/` | `broker_restart/`, `clock_skew/`, `network_partition/`, `torn_tail/` + `timeline.json` | The four named injections, each inject → observe → assert, with the rendered timeline |
| `run/chaos/` | seeded chaos runs | Determinism proof: same seed = byte-identical logs |
| `run/final-drill*/`, `run/review-drill*/` (+ `-backup*/`) | drill + backup dirs | The R4 exit-test arc: feed → snapshot → simulated disk loss → restore → replay → health doc shows recovery |
| `run/events.jsonl` | the canonical shift | Same log every milestone produces; the drills attack it, the retention rules never prune it |

## Evidence, captured

What the gates look like, run for real. This is infrastructure, so the
evidence is reproducible: the commands and their actual output, not static
images. The one rendered visual — the chaos timeline — lives in
[`assets/`](assets/), embedded under R3.

### R1 — the stack comes up healthy; the edge refuses what it cannot grant

    $ docker compose ps -a
    NAME                 IMAGE           SERVICE    STATUS                        PORTS
    m6-twin-broker-1     m6-broker:dev   broker     Up About a minute (healthy)   127.0.0.1:18883->1883/tcp
    m6-twin-consumer-1   m6-app:dev      consumer   Exited (0)
    m6-twin-gateway-1    m6-app:dev      gateway    Up 54 seconds (healthy)       127.0.0.1:8799->8799/tcp
    m6-twin-twin-1       m6-app:dev      twin       Up About a minute (healthy)   8799/tcp

Broker + twin + gateway: healthy. The consumer is a one-shot reporter, so
`Exited (0)` IS its health — it rendered its shift report through the
gateway and exited clean. The twin publishes no host port; the gateway's
loopback bind is the only surface in the entire stack.

A tokenless caller is turned away at the edge, and the denial lands in the
gateway's log with the reason that caused it. The twin never even sees it:

    $ curl -s -i http://127.0.0.1:8799/v1/health        # no bearer token
    HTTP/1.0 401 Unauthorized
    {
      "detail": "Authorization: Bearer <token> is required — every route, including health",
      "error": "unauthorized"
    }

    # docker compose logs gateway — one JSON line per request:
    {"action": null, "at": "2026-12-27T13:04:44.194397+00:00", "decision": "unauthorized", "method": "GET", "path": "/v1/health", "status": 401, "subject": null, "why": "missing or unknown bearer token"}

### R3 — chaos: inject → observe → assert

![Chaos timeline — four named injections, each inject → observe → assert](assets/m6-03-chaos-timeline.svg)

    $ uv run m6-chaos --run-dir run/chaos --seed 7 --svg run/chaos/timeline.svg
    network_partition  [PASS]  0.0006s
    broker_restart     [PASS]  0.0004s
    torn_tail          [PASS]  0.0005s
    clock_skew         [PASS]  0.0002s
    latency (own measurement, n=10): min 0.012 / median 0.012 / mean 0.016 / max 0.042 ms
    ALL SCENARIOS PASSED

Every assertion is a dot in the timeline above: the blind window names its
real bounds, a restart re-reads the log instead of re-writing history, a
torn tail is truncated as WAL recovery (never fused into the next record),
a backdated clock is named, not absorbed. Same seed = byte-identical logs.

### R4 — the exit test: the log survives a disk that no longer exists

    $ uv run m6-recovery drill --run-dir run/recovery-drill --backup-dir run/recovery-drill-backup
    recovery drill — PASS
    [ok] snapshot    SNAP-ING-000007-e006adab.json
                     sha256 e006adaba673cc5b20b59077638d97fe213233c000f670f8c3afe70d4af4d768
    [ok] disk_loss   ingest.jsonl lost (1566 bytes) — the backup survived
    [ok] restore     sha256 e006adaba673cc5b20b59077638d97fe213233c000f670f8c3afe70d4af4d768
    [ok] replay      resumed_from ING-000007, ids_unique True
    [ok] health_doc  online, open_gaps 0, log_torn False

The two sha256 strings are the same string. The canonical log came back
byte-for-byte from a disk that no longer exists.

### R5 — old logs replay under the new schema, nothing rewritten

    $ uv run m6-versioning replay ../milestone-1-app/run/events.jsonl
    replay: ../milestone-1-app/run/events.jsonl
      registry:      3.1.0
      events:        263
      schema canonical/1: 263
      migrated:      263 (already current: 0)
      verdict:       REPLAYABLE

The m1 log — written before this registry existed — replays clean under
3.1.0. Read-only; the original bytes are never touched.

## Naming guard

The plant is never named — "Food Processing Plant" only.

## Conventions

- The gateway is the only authenticated edge — stateless, policy-as-data;
  the twin behind it publishes no port and never authenticates.
- Chaos is inject → observe → assert; same seed = byte-identical logs, or
  the suite is lying about determinism.
- Recovery drills are dry by default; `--apply` to enforce. Snapshots are
  new files only — the canonical log never shrinks.
- Unknown schema versions are named, never guessed; old logs replay
  read-only under the new schema.
- No mocks, no network in tests.
- Mike's screenshots: `assets/`, as-is.

## Tests

`test_r1` (22) · `test_r2` (14) · `test_r3` (14) · `test_r4` (18) ·
`test_r5` (13) — one file per gate.

    uv run pytest tests/ -q    # 84 passed
