# MISSION — milestone-6-app · "Boring & Recoverable" · Stage 5

> Source of truth for the build. Drafted from `DRAFT.md` (Mike's seed, 2026-12-26)
> + `../ROADMAP.md` stage 5 + the repo foundations (skill `creating-a-digital-twin`
> → `references/ingestion-standards.md` (latency measurement, chaos corpus),
> `asset-hierarchy.md`). Every gate below is verified with tool output before the
> phase closes — never self-certified. Keyword-packed on purpose: these are the
> goals.

## Mission

**Make it survive production.** Orchestration, gateway auth, observability, a
chaos suite, backup/recovery/retention drills, and schema/model versioning. This
is the leg that **earns the closer's checklist** (post 6): canonical asset model →
standardized ingestion → lifecycle → health panel → retention & versioning →
observability & chaos drills → authn/RBAC → backup/recovery. Every item on that
checklist is earned here, not promised.

**Naming guard:** the plant is never named — "Food Processing Plant" only.
**Stance:** read-only digital shadow. Hardening is about reliability, not capability —
the twin still never writes back; this leg makes sure it never *falls over* either.

## Relation to milestone-3/4-app

m6 **hardens, doesn't rebuild**: orchestration hardens m4's 3.5 compose; gateway
authn/RBAC hardens m4's 3.4 policy-as-data; alerting rides m3's health doc (L3);
the chaos suite extends m3's broker-kill exit test (the seed) + the watchdog test
corpus (collision-free ID derivation is the seed); retention enforcement executes
m3's L5 retention design; schema versioning generalizes m1's freeze badge
(`validateLayout`). It ports m3/m4's core scoped, same "port, not redesign"
discipline.

Grounding already recorded (do not re-litigate):
- **Auth terminates at the edge** (Ditto gateway pattern: JWT/OIDC at the edge,
  stateless — `../ROADMAP.md` §3 table). Not in handlers.
- **Measure your own latency** (`ingestion-standards.md`): both case-study papers
  ran their own microbenchmarks (n=10); ours should too — cheap to add when the
  chaos tests run. Don't extrapolate Cho & Noh's 12.4 ms to our network.
- **The watchdog corpus is the seed** for chaos (ROADMAP 5.4): torn-tail
  quarantine, desync, collision-free ID derivation already proved the pattern.

## Non-negotiables (inherited + new for this leg)

Inherited verbatim from milestone-1/3/4-app:
- **Motion honesty, extended to recovery:** every restore, drill and alert cites
  the events/snapshots it derives from. Evidence rows, not verdicts.
- **Read-only shadow:** recovery drills never mutate the physical log; the log is
  append-only; retention compaction writes a **new** snapshot, never rewrites the
  canonical log in place.
- **Human approves:** alerting routes to prepared sentences → findings sidecar →
  ADVISORY; a human decides (m1 `advise.py` stance).
- **Tests via extracted helpers, no mocks.** Real sqlite files, real event logs.
  Chaos scenarios are deterministic (seeded) where they can be.
- **Entity-map discipline:** paths fixed below; never improvise mid-project.
- **Mike's files:** screenshots/recordings land in `assets/`, never regenerated or
  renamed by the agent.
- **Keyword-packed docs:** README + this MISSION point at the goals above.

New for this leg:
- **Hardening, not rebuilding:** every m6 component extends an existing m3/m4
  artifact (compose, policies, health doc, watchdog corpus, retention design,
  freeze badge). If a gate asks you to rebuild something, you've misread the leg.
- **Chaos scenarios name their expected behavior:** each chaos injection has a
  documented expected twin response (named gap, no silent data loss, clean
  recovery) — asserted, not observed-and-hoped.
- **Recovery = replay, rehearsed:** the exit test is a real drill (snapshot →
  simulated disk loss → restore → replay → health doc shows recovery), not a
  paper claim.

## Entity map (fixed)

```
milestone-6-app/
├── MISSION.md                  ← this file; gates + verification log
├── README.md                   ← keyword-packed, points at MISSION goals
├── pyproject.toml              ← uv; console scripts per phase
├── src/milestone_6_app/
│   ├── deploy/
│   │   ├── compose.yaml        ← hardened orchestration: broker + twin + gateway + consumer (5.1)
│   │   └── gateway/            ← authn/RBAC terminates here; policy-as-data (5.2)
│   ├── observability.py        ← structured logs + metrics + traces; health-doc alerting (5.3)
│   ├── chaos/
│   │   ├── scenarios.py        ← partition, broker restart, torn tail, clock skew (5.4)
│   │   └── runner.py           ← inject → observe → assert expected twin behavior (5.4)
│   ├── recovery.py             ← snapshot cadence, replay drills, retention enforcement (5.5)
│   ├── versioning.py           ← event-schema version tag, migrations (5.6)
│   └── (ported core from m3/m4: registry, adapter, lifecycle, health, store, process, api)
├── tests/                      ← pytest, one file per phase; chaos deterministic where seeded
├── run/                        ← events.jsonl, plant.db, snapshots/
└── assets/                     ← Mike's evidence screenshots/recordings
```

## Phase gates

### R1 — Orchestration + gateway (5.1 + 5.2)

- [x] Harden m4's compose (3.5) — **don't rebuild**: service health checks,
      restart policies, resource limits. `docker compose up` → running stack.
- [x] **Gateway:** authn/RBAC terminates at the edge (Ditto gateway pattern:
      JWT/OIDC at the edge, stateless). Policies are data (from m4's
      `policies.json`), enforced at the gateway, not in handlers.
- [x] Gate: compose-up + gateway auth transcript (valid token passes, invalid
      denied **at the edge**)

### R2 — Observability (5.3)

- [x] Structured logs + metrics + traces. **Decision:** OTel API + SDK for
      metrics and traces (the ROADMAP-named standard) with console/stdout
      exporters; stdlib `logging` + JSON formatter for logs — the OTel logs
      API would add machinery without adding signal, and "minimal deps" was
      the recommendation's whole point. Full OTLP exporter
      (`opentelemetry-exporter-otlp-proto-http`) is the documented seam in
      `observability.setup_telemetry` — swap the exporter, signals go to a
      collector untouched.
- [x] **Alerting on m3's health doc** (L3): health doc is the alert source —
      `source_offline` / gap-count-threshold → alert event → findings sidecar.
      Two named kinds (`offline`: any source not `online`, declared OR
      silence-derived; `gaps`: `open_gaps` past `--gap-threshold`, default 0 —
      any open gap fires). Findings are ADVISORY (human approves), deduped on
      `health:<kind>:<source>` so the same outage never pages twice, and every
      sentence ends with its evidence refs. Torn tails / corrupt lines are
      logged as warnings, never invented as findings.
- [x] Gate: test output (health-doc → alert path) + metrics/logs dump
      — `tests/test_r2.py` (14 tests) + `/tmp/opencode/m6-r2/gate-transcript.txt`
      (JSON logs, console spans, console metrics, findings sidecar, dedup proof).

### R3 — Chaos suite (5.4)

- [x] `chaos/scenarios.py`: **network partition, broker restart, torn tail, clock
      skew** — extends the watchdog test corpus (collision-free ID derivation is
      the seed) + m3's broker-kill exit test (the seed).
- [x] Each chaos scenario → **documented expected twin behavior**: named gap, no
      silent data loss, clean recovery. `chaos/runner.py` injects → observes →
      asserts.
- [x] **Latency microbenchmark n=10** (`ingestion-standards.md`: "measure your own
      latency" — both case-study papers did; cheap to add when the chaos tests
      run). Numbers recorded, not extrapolated from Cho & Noh.
- [x] Gate: test output (chaos suite green) + chaos timeline visual (post 5)

### R4 — Backup/recovery/retention drills (5.5)

- [x] `recovery.py`: snapshot cadence; **replay drill** — restore from snapshot
      after **simulated disk loss** → clean replay → health doc shows recovery
      (the exit test).
- [x] **Retention enforcement** (from m3's L5 design): compaction writes a **new**
      snapshot; the canonical log is never rewritten in place.
- [x] Gate: test output (disk-loss drill: snapshot → restore → replay → health
      doc) + recovery transcript

### R5 — Schema + model versioning (5.6)

- [x] `versioning.py`: **event-schema version tag** on every event; migration
      tests; **old logs replay under new schema** (freeze badge generalized — m1's
      `validateLayout` freeze badge is the seed).
- [x] Gate: test output (old committed logs replay under new schema version;
      migration tests green)

## Exit test (whole app)

- [x] Restore from snapshot after a **simulated disk loss**.
- [x] Replay clean.
- [x] The health doc shows the recovery.

## Success criteria (whole app)

- [x] One-command hardened stack; auth terminates at the gateway (R1).
      *(compose up = the one command; authn-before-method proven live,
      access log per request — R1 gate, `7a440c2`)*
- [x] Observability: logs/metrics/traces + health-doc alerting (R2).
- [x] Chaos suite: four scenarios, each with documented expected behavior asserted;
      latency measured (R3).
- [x] Backup/recovery/retention drills rehearsed on a real snapshot (R4).
      *(re-run at the final gate: exit test PASS, all six phases cited)*
- [x] Schema versioning: old logs replay under new schemas (R5).
      *(m1's committed log 263/263 REPLAYABLE, read-only, sha pinned)*
- [x] pytest green at every phase; read-only invariant never broken.
      *(17→31→45→63→76, never red; sacred shas pinned at every gate)*
- [ ] Evidence committed: canonical logs, chaos transcripts, recovery drill
      recording, Mike's recordings → `assets/`. *(canonical log is
      committed upstream and sha-pinned at every gate; drill/chaos logs
      are regenerable by design — `.gitignore` keeps them out and this
      verification log carries their sha256 digests; gate transcripts
      live in `/tmp/opencode/m6-*/` per this repo's sidecar discipline —
      `assets/` is Mike's, recordings are his to cut)*

## Media (for the series)

- Restore-drill recording + chaos timeline visual (post 5 chaos half + post 6
  closer — the production checklist, earned).

## Out of scope (later seams)

- Kubernetes / multi-node orchestration (compose is the dev stack; k8s is a
  production seam beyond this repo's scope).
- Real edge devices (Pi + sensors speaking actual Sparkplug B via Tahu clients —
  the adapter already understands the lifecycle).
- Multi-site federation, OPC UA/WoT (Ditto revisit triggers: ≥2 sites, ≥50
  devices, external-partner access — `../ROADMAP.md` §3).
- Write-back / closed-loop control (Kritzinger 4 — not this milestone, by stance).
- Full OTLP collector stack (the seam is documented; the exporter is the build).

## Open decisions (flagged for Mike — override before building)

1. **Observability = OTel API + stdout exporter** (recommended, named standard,
   minimal deps) vs full OTLP + collector (heavier) vs stdlib logging only.
2. **Chaos injection mechanism:** compose-level for broker/partition (docker
   network partition, broker stop — honest, heavier) + in-process for clock skew /
   torn tail (seeded, deterministic). Mixed approach recommended.
3. **Retention enforcement** lives in `recovery.py` (separate compaction tool that
   reads the log and writes a compacted snapshot); the store stays append-only
   (recommended) vs compaction inside `store.py`.

## Conventions (inherited)

- One discrete commit per milestone; explicit-path `git add`; docs synced
  alongside.
- uv; `run/` gitignored; `assets/` = Mike's screenshots/recordings only.
- Skill `creating-a-digital-twin` governs observability + chaos work
  (`references/ingestion-standards.md`).
- Verification log at the bottom of this file; gate-status line always current.

## Verification log

*(filled per phase: date, commits, gate evidence, deviations — never
self-certified without tool output)*

### R1 — Orchestration + gateway (2026-12-27)

- **Port first:** m3/m4 core copied into `src/milestone_6_app/` — store,
  registry, zones, statemachine, hierarchy, kpi, alarms, health, consumer,
  api/server + policies, **and the adapter closure** (adapter, lifecycle,
  process, quality, scenarios, emulator, mapping.json — the entity map's
  ported core names adapter/lifecycle/process; their transitive deps ride
  along, m5's S1 port precedent). Renames `milestone_4_app`→`milestone_6_app`,
  `m4-*`→`m6-*`, `M4_`→`M6_*`; remaining m3/m4 mentions are provenance docs.
  Sole runtime dep: `paho-mqtt` (adapter's shell); everything else stdlib.
  Smoke: every module imports; gateway loads standalone by path (as the
  image runs it). Suite: **17/17** (`uv run pytest tests/`).
- **server.py surgery (harden, don't rebuild):** the policy engine and
  authn block are REMOVED from the twin — `dispatch()` takes no subject,
  the handler demands no token, `serve()`/`main()` take no tokens/policies.
  The twin is a pure reader: GET-only, 404 off-`/v1/`, result caps intact.
  `X-Subject` rides along from the gateway for traceability; nothing
  downstream re-decides.
- **Gateway (`deploy/gateway/gateway.py`):** standalone stdlib edge —
  authn (bearer `subject:token` from `GATEWAY_TOKENS`), RBAC (the SAME
  `policies.json`, deny wins, default-deny, prefix-segment match), fail-closed
  at every step. Decision order: authn → method (405) → action → policy →
  forward. Unknown path = no action = default-deny (no route-existence
  oracle); upstream death = 502, never a silent 404. One JSON access-log
  line per request — denials land in `docker compose logs gateway` citing
  the policy row that caused them. AST tests prove stdlib-only imports
  (gateway + consumer, m4 C5 pattern) and a drift-guard test pins the
  gateway's ACTION_MAP to the twin's ROUTES.
- **Compose hardening (m4 3.5 deltas, no rebuild):** healthchecks on all
  long-running services; restart policies (consumer stays `restart: "no"` —
  one-shot reporter, its exit code IS its health); mem/cpu limits; bounded
  json-file logs; `cap_drop: ALL` + `no-new-privileges` + read-only rootfs
  (tmpfs /tmp) on twin/gateway/consumer; broker keeps m4's Debian-package
  build (Docker Hub unreachable — C5 deviation carried, logged in
  broker.Dockerfile). The gateway is the ONLY published port (8799,
  loopback-bound 127.0.0.1 — dev stack, no LAN exposure); the
  twin publishes nothing and serves the m1 canonical log mounted read-only.
  Canonical log digest **before == after** the whole run:
  `b828439ab34914bfc5c2c1581ac3bad9baba5533da75f829ea931233f8dfa7c1`
  (note: m5's `2a50445c…` digest is the **m3 oracle** log, not m1's —
  both untouched; git-clean on both).
- **Gate evidence (tool output, transcript `/tmp/opencode/m6-r1/auth-transcript.txt`):**
  - `docker compose up -d --build` → broker/twin/gateway **healthy**;
    consumer **Exited (0)** with the full shift report through the gateway
    (health/oee/gates/cycle/wip/alarms/telemetry/evidence — naming guard
    intact: "Food Processing Plant").
  - Auth transcript at the edge: valid ops token → **200** (twin answered);
    garbage token → **401**; no token → **401**; contractor→`/v1/kpis` →
    **403** citing policies.json ("grants nothing … default deny");
    analytics→`/v1/findings` → **403** ("deny wins"); authenticated POST →
    **405** at the edge; unknown path `/v1/ghost` with valid token → **403**
    ("refuses what it cannot grant" — no oracle).
  - Gateway access log: one JSON line per request, e.g.
    `{"decision": "forbidden", "subject": "contractor", "action":
    "read:kpis", "why": "denied: policies.json grants nothing for
    'read:kpis' on 'contractor' — default deny", ...}`.
  - `docker compose down` clean; m1 log digest unchanged (above).
- **Deviations / decisions (logged, not re-litigated):**
  - Env namespace: `.env` keeps the project's `M6_GATEWAY_TOKENS`; the
    gateway's standalone contract is `GATEWAY_TOKENS`. Compose maps once
    (`environment:`); neither side renames for the other. Gateway drops
    `env_file` — least privilege (consumer token never reaches the edge).
  - Twin healthcheck carries no token: auth terminated at the gateway, so
    the twin probe answers "is the twin alive" — the gateway's OWN
    healthcheck is the authenticated full-path probe (authn → policy →
    forward → twin), so an edge failure can never hide behind a green twin.
  - Adapter/lifecycle/process/emulator ported as the entity map's ported
    core names them; emulator is a lazy import inside adapter's CLI but
    ships anyway — a dangling lazy import is a landmine, not a saving.

### R2 — Observability (2026-12-27)

- **New: `src/milestone_6_app/observability.py`** + `m6-observability`
  script. Three signals, one discipline — evidence, never vibes:
  - **Structured logs:** stdlib `logging` + `JsonFormatter` — one JSON
    line per record (`ts`, `level`, `logger`, `msg`, + fields), on stderr
    (stdout stays the data channel). The OTel logs API was considered and
    rejected: machinery without signal; "minimal deps" was the point.
  - **Metrics + traces:** OTel API + SDK (`opentelemetry-api`/`-sdk`
    ≥1.27,<2 — the only new runtime deps), console/stdout exporters by
    default; `force_flush()` at CLI end prints the dump. Full OTLP
    (`opentelemetry-exporter-otlp-proto-http`) is the documented seam in
    `setup_telemetry` — deliberately not installed yet; swap the exporter
    and the signals go to a collector untouched. Counters:
    `m6.health.evaluations`, `m6.health.source_states` (by state+source),
    `m6.health.alerts_created` (by kind, counted from what was actually
    written — deduped findings never double-count). Spans:
    `health.evaluate` → `health.emit_alerts` (alert count attribute).
  - **Alerting on the health doc:** `evaluate_alerts(doc)` is a pure
    function of the doc (same doc, same alerts — no clock, no I/O). Two
    named kinds: `offline` (any source not `online`: broker_down,
    camera_offline declared OR silence-derived, torn, unknown — severity
    ranked) and `gaps` (`open_gaps` past `--gap-threshold`, default 0:
    any open gap fires; raise it to tolerate noise). Alerts become
    findings in `run/findings.jsonl` — ADVISORY only (human approves,
    inherited non-negotiable), deduped on `health:<kind>:<source>`,
    append-only (never rewrites a record — `alarms.report` discipline,
    m3), every sentence ends with its evidence refs (log path + doc t).
    Torn tails / corrupt lines: warning log lines + doc flags, never
    invented findings (the doc already exits 1 on them).
  - **CLI:** `m6-observability alert --run-dir run [--t now] [--silence]
    [--gap-threshold] [--findings-out]`. Exit discipline (m3 precedent):
    0 = every source online; 1 = the doc says otherwise. Providers shut
    down explicitly after the dump — the SDK's atexit hooks would
    otherwise flush to already-closed streams.
- **Tests (`tests/test_r2.py`, 14 tests):** the alert brain is pure and
  deterministic (boundary: threshold 0 fires on 1 open gap, threshold 1
  does not); findings are real sidecar rows — advisory, id'd, deduped
  across two real evaluations, first row's bytes never rewritten;
  telemetry asserted from the SDK's **own** InMemorySpanExporter /
  InMemoryMetricReader (real SDK, no mocks); torn tail + corrupt line
  warn and surface as data; JSON formatter emits one parseable line;
  CLI exit codes + dump proven end to end. Suite: **31/31**
  (`uv run pytest tests/`, R1's 17 + R2's 14).
- **Gate evidence** (`/tmp/opencode/m6-r2/gate-transcript.txt`):
  - Fixture: 4 sources — online, declared `broker_disconnect`, wire
    source gone blind (open gap), reborn online.
  - `m6-observability alert` → exit 1; stderr = JSON log lines (two
    alert lines + completion summary); stdout = console spans
    (`health.evaluate`, `health.emit_alerts` with `m6.alerts: 2`) +
    console metrics (`evaluations: 1`, `source_states` per state,
    `alerts_created` {offline: 1, gaps: 1}) + summary dump.
  - Findings sidecar: `FND-HL-001` (CAM-002 broker down, high) +
    `FND-HL-002` (CAM-003 open gap, medium), both `advisory`. Second
    evaluation: **0 new findings, sidecar still 2 lines** — dedup
    proven on a real file.
  - m1 canonical log sha256 `b828439a…7c1` unchanged; `git status`
    clean for milestone-1-app (R2 touches no canonical data).
- **Deviations / decisions (logged, not re-litigated):**
  - SDK 1.46 surface drift handled: `ConsoleMetricReader` →
    `ConsoleMetricExporter` + `PeriodicExportingMetricReader`
    (`export_interval_millis`), `InMemorySpanExporter` lives in its own
    module, `get_metrics_data()` returns `MetricsData` (or None), and
    console exporters' default streams bind at import — `out=sys.stdout`
    passed explicitly at call time so redirection works.
  - `--gap-threshold` default 0, not 1: "gap-count-threshold" means any
    open gap fires until a human raises the tolerance; 1 would never
    fire on a single gap (1 > 1 is false) — a silent alarm is worse
    than no alarm.
  - Findings prefix `FND-HL-` (health) alongside m3's `FND-AL-` (alarm
    scan) — `next_sidecar_id` sequences per prefix, both kinds coexist
    in one sidecar.

### R3 — verified 2026-12-27 (`chaos/`, committed with this entry)

- **Built:** `src/milestone_6_app/chaos/` — `scenarios.py` (four named
  injections, each documenting its expected twin behavior), `runner.py`
  (Harness: inject → observe → assert over the REAL pipeline + monitor +
  jsonl log; seeded `random.Random` + `SimClock`; console timeline,
  `timeline.json`, SVG visual), `__init__.py`. Script: `m6-chaos`.
- **Seams, not simulations:** partition/broker-restart ride the exact paho
  callback seam (`transport_lost`/`transport_connected` — the code under
  test is the production code; only the transport fact is injected).
  Torn tail extends m3's torn-fixture reader corpus; clock skew extends
  m3's `ts_desync` (backdated stamps, real seqs, arrival order intact).
  Collision-free IDs come from the pipeline's log-resumed counter (the
  seed the gate named), never the clock.
- **Two hardenings the suite forced (found by probing before writing
  assertions):**
  1. *Writer (WAL recovery):* appending after a torn tail fused the
     fragment and the next record into one corrupt line the reader drops
     — **silent data loss on the recovery path**. `IngestPipeline` now
     truncates the uncommitted tail on resume (a complete record always
     ends with `\n`; the fragment never was one). Readers never
     truncate; quarantine stays as defense in depth.
  2. *Reader (skew named):* the health doc now counts per-source
     `clock_skew_records` (a wire stamp earlier than the record before
     it = a lagging source clock) so `silent_for_s` can be adjudicated
     against a known-bad stamp instead of taken on faith. Last-seen
     never regresses; no false death, no false pagination.
  3. *(lifecycle, same probe pass):* a post-restart rebirth reconstructs
     the blind-window start from the log — the window the log CAN name
     is no longer left null.
- **Tests (`tests/test_r3.py`, 14 tests):** all four scenarios pass with
  full per-scenario check counts; determinism — same seed → **byte-identical
  logs** (sha256 proven in the transcript); different seed still green
  (assertions are about behavior, not one lucky draw); partition/broker/
  skew contracts re-derived from the raw log (not the harness); WAL
  truncation + skew counting proven as units; runner mechanics — failed
  checks are collected (not raised at #1), crashes are wrapped and
  reported; latency measurement shape (raw samples travel with the
  summary); CLI exit codes + timeline.json; SVG renders every check.
  Suite: **45/45** (`uv run pytest tests/`, R1 17 + R2 14 + R3 14).
- **Latency (own measurement, n=10, recorded not extrapolated):**
  `IngestPipeline.ingest` wire→committed line, OS-buffered (no fsync —
  the seam the twin actually runs), real growing file: **min 0.008 /
  median 0.009 / mean 0.010 / max 0.023 ms**, samples
  `[0.023, 0.012, 0.009, 0.009, 0.008, 0.008, 0.008, 0.008, 0.008,
  0.009]`. Cho & Noh's numbers: untouched.
- **Gate evidence** (`/tmp/opencode/m6-r3/gate-transcript.txt`):
  suite transcript (45/45), seed-7 console timeline (4× PASS, every
  check named), determinism sha256 pair per scenario, **mutation probe**
  (sabotaging WAL truncation → torn_tail FAILs 3 checks — the suite has
  teeth; green is earned), artifacts list incl. `chaos-timeline.svg`
  (the post-5 visual).
- **Sacred artifacts:** m1 canonical log sha256 `b828439a…7c1` unchanged;
  m3 oracle log `2a50445c…d6d40` unchanged; neither repo touched by R3.
- **Deviations / decisions (logged):** scenario run dirs are scratch and
  removed per run (a chaos suite reports on THIS run; stale logs lie).
  `measure_latency` states its seam (no fsync) in its own output — a
  number without its measurement definition is a rumor.

### R4 — verified 2026-12-27 (`recovery.py`, committed with this entry)

- **Built:** `src/milestone_6_app/recovery.py` — snapshot cadence, the
  rehearsed replay drill (milestone 6's exit test), blob retention
  enforcement. Script: `m6-recovery drill|snapshot|retention`. m3's L5
  design enforced on the ingest side: snapshots are NEW files citing a
  committed prefix (`SNAP-<boundary>-<sha8>.json`), the canonical log is
  never rewritten by any operation here (a test pins its bytes), and a
  snapshot whose derivation no longer holds is refused loudly, naming
  the fallback — full replay from the log, which always works.
- **The drill, phase by phase, each citing evidence off real files:**
  feed (real pipeline + monitor, seeded SimClock) → snapshot (manifest
  + prefix sha256) → **simulated disk loss** (real unlink; the backup
  survives) → restore (new file, validated against the manifest —
  sha + line count or it is removed and refused) → replay through the
  REAL resume path (seqs continue 1..8, ids unique, no reset, no
  duplicates) → health doc shows recovery (online, 0 open gaps, no torn
  or corrupt lines). The first drill run FAILED its own snapshot phase
  — the drill had no lifecycle monitor, so no birth record existed;
  fixed by wiring the monitor pair exactly as the chaos harness does.
  The drill caught its own author's bug before the gate ever saw it.
- **Retention (m3 L5 policy, enforced):** `log_retention` is `forever`
  — no operation here prunes a log line. What retention may reclaim is
  payload-adjacent blobs only (camera JPEGs, 30 days hot). Expiry is
  recorded in an append-only ledger (`retention.jsonl`), never silent;
  already-recorded expiries are not re-recorded; applying is explicit
  (`--apply`), the default is a dry report. A citation degrades to
  "blob expired" — it never becomes a broken citation.
- **Cadence is line-count driven** (committed lines past the last
  snapshot boundary): deterministic, testable; wall-clock cadence is a
  production seam, deliberately not faked here.
- **Tests (`tests/test_r4.py`, 18 tests):** snapshot = new files only
  (same boundary refused), committed-prefix only (torn tail excluded,
  dirty middle line refused, log bytes pinned), foreign/stale snapshots
  refused; validation detects truncation AND tampering, naming full
  replay; restore refuses to overwrite a live log ("that is not
  recovery") and validates what it wrote; cadence fires on lines not
  clocks; retention dry-vs-apply, ledger append-only, fresh blobs
  untouched, citation degradation; the drill end-to-end (all six phases
  ok, restore sha == snapshot sha, seqs contiguous) and its refusal of
  a dirty run dir; CLI exit codes. Suite: **63/63**
  (`uv run pytest tests/`, R1 17 + R2 14 + R3 14 + R4 18).
- **Mutation probe (`/tmp/opencode/m6-r4/probe.txt`):** sabotaging
  `_scan_committed` to certify torn tails → the committed-prefix test
  FAILS (`assert snap["covered_lines"] == 3`); control passes before
  and after. The assertions bite.
- **Gate evidence** (`/tmp/opencode/m6-r4/gate-transcript.txt`): suite
  transcript (63/63), drill CLI transcript (exit 0, every phase
  evidence-cited), determinism (two drills → byte-identical restored
  logs, sha256 `5d08ff9e…36c91`), probe, sacred-artifact check.
- **Sacred artifacts:** m1 canonical log sha256 `b828439a…7c1`
  unchanged (re-checked after the gate run).
- **Deviations / decisions (logged):** the drill's `created_at` is wall
  clock (manifest metadata — the covered bytes and the drill's own
  evidence are deterministic, proven by the byte-identical logs); a
  corrupt line in the middle of a log blocks snapshotting by design (a
  snapshot certifies committed data; fix the log first, and the R3 WAL
  truncation owns the tail).

### R5 — verified 2026-12-27 (`versioning.py`, committed with this entry)

- **Built:** `src/milestone_6_app/versioning.py` — the generalized freeze
  badge. Every event carries its schema tag: the write seams stamp
  (`ingest/2` on the adapter's wire + lifecycle records, `canonical/2`
  on the store's events — additive metadata, no payload/projector/
  reader changes, suite stayed green through the stamping). Legacy
  records (untagged — m1's committed log, every pre-R5 line) classify
  as `/1` and migrate **in memory** by gaining the tag: provably
  additive (`strip_tag(migrate(r)) == r`, input never mutated,
  idempotent). The source log is never rewritten — replay reads, it
  does not write.
- **Unknown versions are named, never guessed:** a record tagged
  `canonical/99` (or a canonical tag on an `ING-` id — the id counter
  owns the dialect) makes the replay STALE-SCHEMA and names the line.
  Registry violations make it INVALID; only clean replays say
  REPLAYABLE, and the report cites BOTH version keys — the schema tag
  (the record's) and `REGISTRY_VERSION` (the model's).
- **The gate demo:** m1's committed canonical log replays under the
  current schema — **263/263 events, all `canonical/1` → migrated,
  zero registry violations, REPLAYABLE** — with the log's sha256
  pinned identical before and after (`b828439a…7c1`). All 17 m1 event
  types are already declared in registry 3.1.0, so migration is
  tag-only; no payload moved. Torn-tail discipline: replay excludes
  crash debris exactly as every other reader does.
- **Tests (`tests/test_r5.py`, 13 tests):** write seams stamp every
  new record (real files, real sqlite); classify/migrate semantics
  (additive, content-preserving, idempotent, wrong-dialect refused);
  replay verdicts (REPLAYABLE / STALE-SCHEMA / INVALID), unplaced
  records needing an explicit dialect, tagged logs replay as
  already-current, torn tail excluded; **the sacred m1 log replays
  read-only with sha pinned**; CLI exit codes (0 green, 1 stale/refused)
  + vocabulary dump. Suite: **76/76** (`uv run pytest tests/`,
  R1 17 + R2 14 + R3 14 + R4 18 + R5 13).
- **Mutation probe** (`/tmp/opencode/m6-r5/probe.txt`): sabotaging the
  vocabulary check ALONE crashes loudly (migrate refuses the unknown
  tag on its own — defense in depth); sabotaging both layers = a
  replay that guesses → the stale-detection test CAUGHT
  (`assert report["verdict"] == "STALE-SCHEMA"`). Control passes
  before and after. The badge bites.
- **Gate evidence** (`/tmp/opencode/m6-r5/gate-transcript.txt`): suite
  transcript, m1 replay with sha before/after, write-seam stamping +
  self-replay, stale fixture (exit 1), probe, vocabulary.
- **Sacred artifacts:** m1 canonical log sha256 `b828439a…7c1` pinned
  identical in the test AND the transcript — replay never writes.
- **Deviations / decisions (logged):** dialect auto-detection keys off
  the event-id counter (EV-/ING-) — a structural fact of this codebase,
  not a heuristic; a record it cannot place is refused unless a dialect
  is passed explicitly. The R4 snapshot's registry-version gate stays
  as-is: versioning is now the seam that could relax it (migrate
  snapshot derivations across majors), deliberately left un-relaxed —
  no consumer needs it yet, and relaxing a gate without a use case is
  how gates die.

### Whole-app exit test — re-run and PASSED 2026-12-27 (final wrap)

- **The exit test (ROADMAP 5.x / milestone definition): restore from
  snapshot after simulated disk loss → replay clean → health doc shows
  recovery.** Re-run fresh at `e5cb21c` (R5 stamping in effect), all
  six phases ok, exit 0: feed (6 records) → snapshot (`SNAP-ING-
  000007-e006adab.json`, 7 committed lines) → disk loss (real unlink,
  backup survives) → restore (manifest sha + line count validated) →
  replay through the real resume path (seqs 1..8, unique ids, no reset)
  → health doc: online, 0 open gaps, no torn/corrupt lines.
- **Determinism re-checked post-R5:** two drills → byte-identical
  restored logs, sha256 `df23b375…f3e3b2`. This sha DIFFERS from the
  R4-era `5d08ff9e…36c91` — expected and honest: records now carry the
  `schema` tag, so the bytes legitimately changed once; within a run
  the drill is still deterministic (proven again here).
- **Chaos suite re-run post-R5** (seed 7, fresh dir): ALL SCENARIOS
  PASSED, exit 0; own latency n=10 again measured (median 0.009 ms —
  consistent with R3's 0.009, no extrapolation anywhere).
- **R5 gate re-confirmed in the same transcript:** m1's committed log
  replays 263/263 REPLAYABLE, read-only, sha pinned identical before/
  after.
- **Suite: 76/76** (`uv run pytest tests/`).
- **Sacred artifacts re-checked at the final gate:** m1 canonical log
  `b828439a…7c1` unchanged; m3 oracle log `2a50445c…d6d40` unchanged.
  Neither was touched by any milestone-6 operation, at any phase.
- **Evidence:** `/tmp/opencode/m6-final/gate-transcript.txt` (suite,
  full drill transcript with every phase's citations, determinism diff,
  chaos re-run, m1 replay with shas, sacred artifacts).

Gate status: **MILESTONE 6 COMPLETE** — R1–R5 all verified, exit test
re-run and passed at the final gate. The app is boring and
recoverable, on evidence.

---

## Review verification + fixes — `REVIEW.md` (unattended hardening pass)

Every claim re-checked with tool output before any code moved; every
confirmed defect fixed with a regression test. Transcripts in
`/tmp/opencode/m6-review/`.

### Claims verified (evidence, not vibes)

| Claim | Verdict | How verified |
| --- | --- | --- |
| Suite 76 passed, real files, no mocks | ✅ | `uv run pytest tests/` at review time: 76 passed |
| Chaos suite green (seed 7) | ✅ re-run | `m6-chaos --seed 7`: all four scenarios PASS, 27 `[ok]` checks, exit 0 (post-fix re-run, transcript saved) |
| Recovery drill PASS | ✅ re-run | `m6-recovery drill` on fresh dirs: all phases ok, exit 0; reuse of a drilled dir is REFUSED (fail-closed, as designed) |
| 404 trap on m6's own reader | ✅ reproduced pre-fix (review's probe), fixed + re-probed | post-fix: load refused, `events.jsonl:2: … 'at' must be a non-empty string` (transcript saved) |
| Load-once staleness | ✅ | `__init__` read `iter_jsonl` once; docstring admitted it; append invisible without restart |
| `"18883:1883"` binds all interfaces + anonymous broker | ✅ | compose text confirmed; mosquitto.conf `allow_anonymous true` |
| `tokens.get(parts[1])` in gateway | ✅ | gateway.py:241 confirmed |
| Adapter truncate helper "6 sites" | ⚠️ **discrepancy** | actual count is **2** (def at adapter.py:344 + 1 call at :326). The fix EXISTS and chaos-proves it — only the review's site count was off |
| M3 log replays REPLAYABLE, 263 migrated | ✅ | verified during this pass's verification phase (oracle log untouched: sha re-checked) |

### Fixes shipped (one regression test each; suite 76 → 84)

- **record contract at load** (`_read_log`): non-empty-string
  `event_id`/`type`/`at`, `at` parses ISO-8601, refusal names the
  offending **line and field**; missing `payload` tolerated (handlers
  default it); empty-log refusal preserved byte-for-byte. The review's
  "better" option (quarantine in `iter_jsonl`) was NOT taken: that's
  sacred m1 lineage, shared by every lane — the edge refuses loudly at
  its own seam instead. — `test_r1.py` (2 tests).
- **KeyError → 500 second lock** (`dispatch`): clause placed BEFORE
  `except LookupError` (KeyError subclasses it — order load-bearing):
  rot that slips past load answers 500 "record broke the contract",
  never a 404 blaming the caller's path. — covered by the contract tests.
- **time params are instants**: `_parse_time_arg` refuses garbage with
  a 400 naming the offender; `_prefix`/`read_events`/`read_telemetry`
  compare parsed instants (naive→UTC normalized); unparseable telemetry
  `ts` quarantined under a `since` filter, never guessed at. Same
  design deviation as m4: internal parse, no dispatch-edge `*_ts` keys.
  — `test_r1.py` (3 tests).
- **the log is alive** (`_stat_log`/`_refresh_if_log_changed`): re-read
  on mtime/size change, first line of `dispatch()`; a rotten append
  keeps the **last good snapshot** on duty with the refusal on stderr
  (once per change). The chaos suite's blind spot the review named —
  the twin that never restarts — now rebuilds its own window. —
  `test_r1.py` (2 tests).
- **constant-time gateway token resolve** (`_bearer`):
  `hmac.compare_digest` walk; `parse_tokens` refuses duplicates, so at
  most one token can ever match — same answers, no prefix oracle. —
  `test_r1.py` (1 test: valid, near-miss, wrong scheme, no scheme, None).
- **kpi/alarms stamped with the same discipline** (m4 mirror): `_ts`
  normalizes naive→UTC, `wip_at` compares instants, both CLIs refuse
  unparseable log stamps loudly instead of tracebacking.
- **compose: the hardened stack stops having a hole**: broker + gateway
  binds `127.0.0.1:`; mosquitto.conf documents that the anonymous
  listener stands or falls with the loopback bind; mount coupling
  documented at `volumes:`; MISSION's port wording synced.

### Gates re-run post-fix (transcripts in `/tmp/opencode/m6-review/`)

- `uv run pytest tests/` — **84 passed**.
- `m6-chaos --seed 7` — **ALL SCENARIOS PASSED**, exit 0.
- `m6-recovery drill` (fresh dirs) — all phases ok, exit 0.
- Review's own probe re-run post-fix — load refusal names line+field;
  garbage params 400; append visible without restart.
- Sacred artifacts: m1 log untouched by every fix (read-only serving);
  shas re-checked at the final gate below.

Gate status: **REVIEW FIXES VERIFIED — suite 84/84, chaos + drill green
post-fix.**
