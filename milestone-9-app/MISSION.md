# MISSION — milestone-9-app · "Deployable"

> **Scope (Mike, 2027-01-01):** m8 made the stack production-shaped on a
> laptop. m9 makes it **deployable**: the live store becomes TimescaleDB
> (the canonical log stays sacred — the store is still a regenerable
> projection), the whole stack runs as one `docker compose` command
> including a hardened broker, telemetry rides the TSDB with retention
> that never touches the log and is served through a consumer-agnostic
> API (Grafana attached 2027-01-02 by Mike's ruling — the 2027-01-01 deferral is discharged), and
> **devices join the twin dynamically** — a client that publishes the
> right payload to the right topic becomes placeable in the UI
> automatically, with its readouts rendered from a coded device
> template.
>
> **This MISSION is an unattended run** (see §Unattended protocol).
> Every gate closes on mechanical evidence. Everything that is Mike's —
> sign-offs, walkthroughs, screenshots, the two open scope decisions —
> is deferred to a named section, never blocked on, never guessed.

---

## Mission

1. **The live store becomes TimescaleDB.** `run/twin.db` (SQLite,
   `sqlite/2`) is replaced by a Postgres/Timescale live store holding
   BOTH halves of the twin's data: hypertables for the time series
   (readings, windowed aggregates) and pure SQL tables for the state
   (rooms, placements, users, names, devices, lifecycle, writes, meta).
   The canonical log is untouched — it remains the single source of
   truth and the rebuild source of the store (m8's T1 discipline,
   new substrate).
2. **One command deploys the plant.** A compose stack: TimescaleDB +
   hardened broker (credentials, no anonymous wire) + gateway + web.
   Healthchecks, resource limits, `.env`-separated config —
   m6's R1 compose discipline, lifted to the m8/m9 stack. (Grafana is
   NOT in this stack — it joins at the later attach step; the compose
   file keeps a commented seam so adding it never means rediscovery.)
3. **The interface Grafana will hook into — Grafana itself deferred.**
   Telemetry history is served two ways: the gateway's policy-gated
   time-window lane (the app's own history reads through the edge) and
   a **read-only `twin_ro` DB role** on the store (the datasource a
   Grafana would use). The Grafana container, its provisioning and the
   dashboards are **deferred to a later attach step (DISCHARGED 2027-01-02 — see D6)** (Mike's ruling,
   2027-01-01: no Grafana on this system yet — build the API, attach
   the dashboard later). When it lands: read-only role, dashboards-as-
   code in the repo, loopback bind — the discipline below stands, the
   build waits.
4. **Device templates — coded schemas from industry standards.** A
   template registry (data, not code): each template declares its
   metrics, units, value types, ranges and, where a standard defines
   them, coded zones/classes. Seed set: temperature, vibration (ISO
   20816 zones), humidity, pressure, energy, camera (the existing
   INSTAR vocabulary), generic. Fail-closed: an unknown or invalid
   template is named and quarantined, never guessed.
5. **Dynamic device onboarding.** A device that publishes NBIRTH with
   a known template hint lands in the placement pool automatically —
   no hand-registration. A human places it (P12 discipline stays); the
   readouts then render per the template (units, sparkline vs. gauge vs.
   JPEG frame). The wire opens ONLY behind the hardened broker (gate
   order is a security constraint).
6. **Retention + observability + recovery, folded in.** Hypertable
   compression and per-class retention on the telemetry side (the log
   side stays `forever` — m3's policy, m6's enforcement); m6's OTel
   seams wired into the m9 stack; a recovery drill that proves the
   store rebuilds from the log after a simulated loss.

## At a glance — where each brief item lands

| Brief item (Mike, 2027-01-01) | Gate |
| :-- | :-- |
| Replace SQLite with TSDB (`timescale/timescaledb` image) | **T1** — store swap; log stays sacred |
| Run in docker compose with the app's deployment container | **T2** — the one-command stack |
| Grafana for telemetry + a history dashboard off the TSDB; "an interface to hook into" | **T3** — the interface: gateway time-window lane + read-only `twin_ro` role. **Grafana itself DEFERRED** (Mike, 2027-01-01: not on this system; attach the dashboard later) |
| Dynamic MQTT device onboarding with standard-coded templates | **T4** (registry) + **T5** (onboarding, behind T2's hardened broker) |
| Unattended run; defer anything needing the user | **§Unattended protocol** + §Deferred to Mike |
| Everything else from the 2027-01-01 proposal (broker hardening, recovery drills, observability wiring, gold-set discipline) | folded into T2 / T3 / T6 |

## Relation to prior milestones (inherit, don't rebuild)

- **m8** is the baseline: the broker bridge (`bridge.py`), the live hub
  (`live.py`), the session layer (`session.py`), the sim publisher
  (`sim.py`), the fold-oracle parity discipline, the credential seam
  (scrypt sidecar), the policies-as-data edge, the 14 read / 4 write
  lanes. m9 re-points the store under all of it; the wire contracts the
  surface consumes stay byte-identical.
- **m3** owns the retention policy (log `forever`, telemetry tiered,
  blob expiry recorded never silent) and the lifecycle trichotomy.
- **m6** owns the compose discipline (healthchecks, cap_drop, loopback
  binds, resource limits), the observability seams (OTel API + SDK,
  stdlib JSON logs, health-doc alerting), and the recovery-drill shape
  (snapshot → loss → restore → replay → named failures).
- **m7** owns the surface: P10–P13 device onboarding UI, P12 pool, the
  rail's tiles and device-details modals. T5 lifts the pool lane —
  discovered devices appear without hand-registration; the placement
  gesture and the readout vocabulary are m7's, extended by templates.
- The gateway stays **stdlib-only by discipline** (m6's AST whitelist
  test): the PG driver and the bridge ride in the store/stack modules
  and are INJECTED into `gateway.serve()`. The gateway's source never
  names `psycopg`.

## Grounding already recorded (don't re-litigate)

- The canonical JSONL log is the evidence artifact; every prior gate
  closed on sha256-identical-canonical checks. **m9 mutates nothing
  about that stance** — the store swap is a substrate change under a
  projection, and the rebuild discipline is the proof it stayed a
  projection.
- Ditto was rejected for split-brain and operational weight
  (ROADMAP §3). TimescaleDB is NOT that decision reversed: it replaces
  ONE derived store (the SQLite projection), not the log, and it earns
  its place with what SQLite structurally cannot do — hypertables,
  continuous aggregates, chunk compression, and a datasource Grafana
  speaks natively.
- The broker dev instance is loopback-only anonymous **by decision**
  (m6/m8). m9's T2 changes that decision deliberately: credentials +
  TLS land BEFORE any gate opens dynamic onboarding. The old anonymous
  wire does not survive T2.
- Test counts are never pinned in docs (REPORT 🧼1). Runners are the
  source of truth.

## Non-negotiables (inherited + new for this leg)

1. The canonical log is never mutated, compacted in place, or replaced.
   The store is a projection; `m9-migrate` rebuilds it from seeds +
   sidecars + the log and reconciles row-for-row against the fold
   oracles (m8's T1 pattern, new substrate).
2. **One store implementation.** No SQLite fallback path beside the
   PG store — two implementations drift, and drift here is a second
   source of truth. Tests that cannot reach a PG **skip by name**;
   they never fake a pass and never silently run a second backend.
3. Parameterized queries only, every access path (m8's injection
   probe carries over: the hostile name value is stored inert).
4. Schema versioning carries: the store stamps `meta.schema`
   (`timescale/1`), refuses any store stamped with a version this
   build does not serve — by name, never guessed (m6 R5 discipline).
5. Fail-closed everywhere the wire meets the twin: malformed NBIRTH,
   unknown template, unverified device — each gets a NAMED refusal or
   quarantine record. Nothing is silently accepted, nothing invented.
6. External consumers get a **read-only** DB role (`twin_ro`), created
   in T3 and asserted write-refused; when Grafana attaches later, its
   dashboards live in the repo as code — no click-ops state anywhere
   that can drift from git.
7. Human gates stay human: placement of a discovered device is a human
   act (P12). Dynamic onboarding automates DISCOVERY, never placement,
   never actuation. The read-only stance is untouched.
8. Wire contracts the m7/m8 surface consumes stay byte-identical; the
   m8 suites re-run green against the new store before Exit closes.
9. Motion-honest and evidence-honest: values come only from state;
   every gate cites tool output, never vibes.
10. The plant is never named — only "Food Processing Plant."

## Unattended protocol (new for this leg — binding)

- **No interaction with Mike mid-run.** Steps that would require a
  user decision are DEFERRED to §Deferred to Mike with a precise,
  answerable question — never guessed, never blocked on. Everything
  unblocked finishes first, to a verified state.
- **Gates close on mechanical evidence only**: test output, drill
  output, compose health, sha256 before/after. The verification log
  records each gate as *mechanically closed — sign-off deferred*.
  Nothing in this leg is "signed off (Mike)"; that line belongs to the
  sign-off pass, not the run.
- **Deferred ≠ forgotten.** Every deferral names its gate, its
  question, and what unblocks it. A deferral that silently shrinks
  scope is a failure of this protocol.
- **Scope additions are refused mid-run.** If a build step reveals a
  need that is Mike's call (e.g. the invoice/bill source schema), it
  goes to §Deferred to Mike; the run continues on everything else.
- **Chaos drills are self-contained**: they run against the compose
  stack, record their own evidence, and restore the stack — a drill
  that leaves the stack wedged is a failed drill, named as such.

## Phase gates

### T1 — The store swap: SQLite → TimescaleDB

**Idea:** the same projection, new substrate. Hypertables for the time
series; plain tables for the state; the log still rebuilds it all.

**Build:**

- `store.py` re-pointed at Postgres via `psycopg` (the ONLY new runtime
  dep; the gateway stays stdlib — injection, as m8). Connection
  management per-op (the gateway writes and the twin read from
  different threads — PG's concurrency makes m8's WAL discipline
  unnecessary, not harder).
- Schema `timescale/1`, stamped in `meta` like m8's, refused-by-name
  guard carried over:
  - **Hypertable** `readings` (device_id, metric, ts, value, quality)
    — time-partitioned; m8's latest-wins `readings` becomes a VIEW or
    a `DISTINCT ON` query over the hypertable, so the wire contract
    (latest reading per device+metric) is unchanged.
  - **Continuous aggregates** `readings_1m`, `readings_10m`, `readings_1h`
    — the windowed throughput chart's adaptive buckets fold from these
    instead of re-scanning raw rows (T4's chart work rides here).
  - **Plain tables** ported 1:1 from `sqlite/2`: rooms, placements,
    users, names, devices, lifecycle, writes, meta. Same columns, same
    fold semantics, same `unapplied` reason strings — m8's parity tests
    pin the two against each other on a shared corpus; the parity TEST
    carries over, pinning m9's store against m8's fold oracles.
- `m9-migrate` (the m8 `migrate.py` pattern): seeds + audit sidecar +
  discovery sidecar → the PG store, reconciled row-for-row against the
  fold oracles (rooms · placements · users · names · devices · writes ·
  versions · sidecar_skipped · discovered_malformed); exit 1 on
  mismatch; `--fresh` rebuilds from scratch — the replay-rebuild check,
  on the new substrate.
- **Image pinning:** the compose/test image is pinned to an explicit
  `timescale/timescaledb` version + digest at build time — `latest` is
  refused (the repo pins Babylon 9.40; floating DB images drift).
- **Test strategy:** `tests/conftest.py` probes a PG DSN (env, default
  the compose service). No PG → store tests SKIP BY NAME with the
  reason printed; the skip count is in the run output, never hidden.
  Fold-parity and migrate tests run against the real PG only.

**Criteria (mechanical):**

- [ ] `m9-migrate` rebuilds the store from seeds + sidecars and
      reconciles row-for-row against the oracles; exit 0. A deliberately
      corrupted seed exits 1 with the mismatch named.
- [ ] Fresh-DB rebuild reproduces the store (the `--fresh` drill),
      reconciled against the oracle.
- [ ] The m8 wire-contract suite re-runs green with the gateway reading
      the PG store: same 14 lanes, same documents, byte-identical key
      order included (m8's `_dumps` trap pinned again).
- [ ] The injection probe stores the hostile name value inert and
      serves it back verbatim.
- [ ] A `timescale/0` or unknown-stamped store is refused BY NAME at
      both doors (startup + every read).
- [ ] Store tests skip by name (with reason) when PG is unreachable —
      demonstrated once, in the log.
- [ ] The canonical log's sha256 is unchanged across the whole T1 run.

### T2 — The one-command stack: compose + hardened broker

**Idea:** `docker compose up -d` and the plant is running — broker,
store, gateway, web — with config in `.env`, not in code.

**Build:**

- `deploy/compose.yaml` (m6's discipline lifted): services = `timescale`
  (pinned image), `broker` (mosquitto, **credentials enabled, anonymous
  refused**), `gateway` (the m8/m9 edge + injected store/bridge), `web`
  (the m7 surface build). **No `grafana` service** — it joins at the
  later attach step (Mike, 2027-01-01); the compose file carries a
  commented seam so adding it never means rediscovery. Healthchecks on
  every long-running service; `depends_on` conditions are the real
  ones (gateway needs store healthy; web needs gateway healthy);
  resource limits; bounded logs; cap_drop/no-new-privileges where the
  service allows; loopback binds for every published port (dev stack —
  LAN exposure is the deliberate TLS seam, named not built).
- Broker hardening (the m8 named seam, discharged HERE): per-listener
  credentials; the gateway's bridge authenticates; the sim authenticates;
  an anonymous publish is refused — pinned by a test that tries.
  TLS: self-signed dev certs generated into a gitignored dir; the
  CA/cert trust story for real devices is NAMED, not built (real
  certificates are Mike's infrastructure).
- `.env.example` carries every new knob (PG DSN, broker creds, template
  registry path) — placeholders only, committed; live values gitignored; the existing pin that `.env` never enters git
  carries over.
- `run/dev.sh` grows a `--compose` mode (or a sibling script) so the
  laptop path and the container path are the same command surface.

**Criteria (mechanical):**

- [ ] Clean clone → `.env` → `docker compose up -d` → every service
      healthy (`docker compose ps` output in the log), no manual steps
      between.
- [ ] Anonymous MQTT publish refused; credentialed publish from the sim
      lands end-to-end (broker → bridge → store → SSE → surface).
- [ ] The full chain updates the floor WITHOUT a page reload (m8's Exit
      chain, now on compose): NBIRTH lands in P12; a killed broker names
      FEED DOWN; restart resumes clean, gaps windowed, never backfilled.
      (The broker-kill drill runs HERE and again at Exit — twice is the
      point: once per stack shape.)
- [ ] Canonical log sha256 unchanged across the whole drill.

### T3 — Telemetry into the TSDB + the consumer-agnostic API

**Idea:** the readings land in hypertables with real history behind
them, served through an interface ANY consumer can hook into — the
gateway's time-window lane and a read-only DB role. Grafana is the
future consumer, not this run's dependency (Mike, 2027-01-01: no
Grafana on this system; the dashboard attaches later).

**Build:**

- The bridge's `note_reading` writes to the `readings` hypertable
  (same fail-closed discipline: unparseable stamps named, never land;
  ties don't outrank honest stamps — m8's hardening carries). The
  latest-wins view keeps the existing wire contract; the history is NEW
  surface beside it, never a change to it.
- Gateway telemetry lane gains a **time-window query**: `/v1/telemetry`
  (or a named sibling lane) answers `from`/`to`/`metric`/`device`
  queries from the hypertable + continuous aggregates — the app's own
  history charts (the rail's sparklines extend to a history drawer)
  read through the EDGE, policy-gated like every lane (the new lane
  rides `policies.json` as data; `contractor`/`analytics` grants named
  explicitly, default-deny unchanged).
- **The read-only role — the hook Grafana will use later:**
  - The stack init creates `twin_ro` (SELECT-only on the store) and
    asserts it by test: an INSERT as `twin_ro` is refused, by name.
  - The role's DSN shape goes in `.env.example` (placeholder) so the
    later attach step is config, not rediscovery.
  - **NOT built here:** the Grafana container, its provisioning YAML,
    the seeded dashboards (cold chain / vibration / throughput). They
    join at the attach step; the interface above is what they will
    consume, and it is proven WITHOUT them.
- **Retention (m3's policy, enforced on the new substrate):** chunk
  compression after the named `compress_after` window; retention
  policy per event class on the TELEMETRY side only (the log side stays `forever` —
  enforced by the same "log bytes pinned" test m6 carries); blob expiry
  (camera JPEGs) keeps m3/m6's recorded-never-silent rule. The policy
  file is data; applying it is explicit (dry report by default, as m6).

**Criteria (mechanical):**

- [ ] After a sim run, the hypertable holds the full history (row count
      = readings published — cited, not vibes) and the latest-wins view
      matches the wire contract byte-for-byte against the m8 shape.
- [ ] The windowed chart's buckets fold from continuous aggregates and
      match the raw-fold values on a shared corpus (the oracle carries).
- [ ] The time-window lane answers through the edge; an unauthorized
      subject is refused by policy, by name (default-deny test).
- [ ] The `twin_ro` role exists and is refused on any write (test);
      its DSN shape is in `.env.example` — the attach step is config,
      not rediscovery.
- [ ] Retention: compression + policy application run in DRY mode by
      default; `--apply` is explicit; the log's sha256 is unchanged
      before/after; an expired-blob citation degrades to "blob
      expired", never a broken citation (m3's rule, re-pinned).

### T4 — The device template registry (coded schemas)

**Idea:** what a device IS, as data: metrics, units, ranges, coded
zones — validated at load, fail-closed, versioned. Standards are
borrowed as schemas, not claimed as certification.

**Build:**

- `templates/` — one file per template (JSON), each: `template_id`,
  `schema_version`, `metrics[]` (id, unit, value type, range where a
  standard defines one), `readout` hint (sparkline / gauge / jpeg /
  table), `placement_profile` (the m7 P11 vocabulary).
- Seed templates (the standards cited are schema references, stated
  plainly in each file's `standard_ref` — nobody claims certification):
  - `temperature` — °C; IEC 60751 class naming for probe classes.
  - `vibration` — mm/s RMS; **ISO 20816-1 zone bands (A/B/C/D)** as
    coded thresholds — the first template where the readout paints
    zones, proving the registry drives rendering.
  - `humidity` — %RH. `pressure` — bar. `energy` — kWh; IEC 62053
    meter classes for accuracy naming.
  - `camera` — the EXISTING INSTAR vocabulary (base64/JPEG snapshot,
    alarm state, trigger counter); m8's fixture rides it unchanged.
  - `generic` — a named-unit numeric, the honest fallback for anything
    without a standard yet.
- Registry loader: parses + validates every template at startup; a
  malformed template is NAMED and refused (the stack does not start
  with a broken registry — fail-closed at the door); unknown
  `schema_version` named, never guessed (m6 R5 discipline); the
  registry's own version key lets old devices replay under new
  template schemas.
- The m7 surface learns the vocabulary: device-details modals and rail
  tiles render from the template's metrics/units/readout hints — the
  existing camera/temp/vibration devices map onto their templates with
  BYTE-IDENTICAL readouts (the wire contract doesn't change shape;
  the template is the new description of the same facts).

**Criteria (mechanical):**

- [ ] Registry loads all seed templates; a deliberately corrupted
      template refuses the stack BY NAME (test).
- [ ] The three existing device classes (camera, temp, vibration)
      re-render through the template path with byte-identical readouts
      (parity against the m8 fixtures — the surface never knew).
- [ ] Every template's `standard_ref` names its schema source and the
      README states plainly: borrowed schemas, not certification.
- [ ] Unit tests per template: range validation, zone coding, readout
      hint resolution — each code path fires (the gold-set discipline:
      every declared metric type has a fixture that exercises it).

### T5 — Dynamic device onboarding (behind T2's hardened wire)

**Idea:** a client that speaks the convention joins the twin on its
own. Discovery is automatic; placement stays human; the wire stays
closed to anyone without credentials.

**Build:**

- NBIRTH payload carries a template hint (`template_id` +
  `schema_version`) beside the existing SIM- lifecycle fields. The
  bridge validates the hint against the registry BEFORE the device
  exists anywhere:
  - known template → discovery record → the device lands in the P12
    placement pool automatically, with its template's metrics;
  - unknown/invalid template → a NAMED quarantine record (device id,
    template id, why) — the device is visible as refused, never
    silently dropped, never guessed into a template;
  - missing template hint → the device onboards template-less (generic
    pool, named as such) — an honest "unknown device", not a failure.
- Rebirth discipline carries: NBIRTH closes the blind window, accounted
  at rebirth, never backfilled; NDEATH takes the device offline with
  the reason named; a template change on rebirth is a NAMED event
  (the device's identity is its template — a silent template swap is
  refused, the old binding stays until a human re-places).
- The sim grows a **new device type** that has never been seen before
  (e.g. a `pressure` sensor) and publishes with its template hint —
  the onboarding drill's protagonist.
- Security order is enforced by the build: T5's wire tests run ONLY
  against T2's credentialed broker; an anonymous client attempting the
  same NBIRTH is refused at the broker (pinned test — the two gates'
  order is the security property).

**Criteria (mechanical):**

- [ ] The new sim device (pressure, template-hinted) appears in the P12
      pool WITHOUT hand-registration (headless drill output: the pool
      lane's payload names it, with its template's metrics).
- [ ] A human placement (drill: scripted gesture through the surface's
      own write path) makes it live; its readouts render per template —
      units, range, and (for a zone-coded metric) the band painting.
- [ ] An unknown-template NBIRTH produces a named quarantine record —
      cited, exact.
- [ ] An anonymous (no-credentials) NBIRTH is refused at the broker —
      the refusal is the evidence.
- [ ] The canonical log's sha256 is unchanged across the whole
      onboarding drill (discovery lives in the store + sidecars, as
      m8's discipline dictates — the log is not the ingestion lane).

### T6 — Observability + recovery, folded into the stack

**Idea:** the stack watches itself, and it survives its own disk.

**Build:**

- m6's observability seams (structured JSON logs, OTel metrics/traces
  with the console exporter by default, health-doc alerting as
  findings) wired into the m9 compose services — the gateway, the
  bridge, the store. The OTLP exporter seam stays the named swap.
- Recovery drill (m6's shape, new substrate): snapshot the store +
  sidecars → simulated loss (volume removed) → restore → rebuild from
  the canonical log via `m9-migrate` → the store's state reconciles
  against the oracle → the health doc shows recovery. Every phase
  cites evidence (shas, row counts); a failed phase names itself.
- The drill also re-proves T1's core claim end-to-end: **the log is
  the truth; the store is the projection; the projection can die and
  be born again from the log.**

**Criteria (mechanical):**

- [ ] `docker compose logs` shows structured JSON from all three
      services; the OTel console exporter prints metrics at flush (the
      m6 gate's evidence shape, on the m9 stack).
- [ ] The broker-kill alert fires as a deduped finding on the health
      doc (the drill from T2 produces it; T6 proves it's wired).
- [ ] The recovery drill runs green end-to-end, phases cited; the
      canonical log sha256 is unchanged; a deliberately corrupted
      snapshot names its fallback (full replay from the log) instead
      of guessing (m6's refuse-loudly discipline, re-pinned).

### Exit test (whole app) — mechanical close

- [ ] Clean clone → `.env` → `docker compose up -d` → healthy stack,
      no manual steps (T2's evidence, re-run fresh).
- [ ] Full chain live: sim → broker → gateway → TSDB → SSE → surface,
      no reload; NBIRTH lands in P12; broker-kill drill green on the
      compose stack.
- [ ] A NEW device type (the T5 pressure sensor) onboarded dynamically,
      placed by the scripted human gesture, readouts rendering per
      template — the whole dynamic path, one drill.
- [ ] The interface is proven WITHOUT Grafana: the time-window lane
      answers history queries through the edge; the `twin_ro` role is
      refused on writes (the datasource a later Grafana attach will
      use). No Grafana container exists in this stack.
- [ ] Recovery drill green: store lost → rebuilt from the log →
      reconciled against the oracles.
- [ ] The m8 suites re-run green against the m9 stack (wire contracts
      byte-identical — the surface never knew the store changed).
- [ ] Retention dry-report clean; log bytes pinned throughout.
- [ ] Every gate's criteria above, cited in the verification log with
      tool output. **Sign-off is NOT part of this run** — the Exit row
      closes mechanically and says so.

## Post-Exit — the grounded Ask behind a tool boundary, traced in Langfuse

*Added 2027-01-02 (HANDOVER.md §2/§6) — work beyond the T1–T6 gates. It
closes mechanically like every other row; sign-off is deferred, never
assumed.*

The Twin's grounded **"Ask"** (`POST /v1/ask` — the operator's question
about the Food Processing Plant, answered from the twin's own events,
findings and KPIs, with citations back to real event ids) now runs
**behind a tool boundary** instead of inside the gateway, and every ask
is **mirrored to Langfuse**. Two reasons, both load-bearing:

- **A tool boundary is what makes the model call securable.** A later
  milestone must put policy, budgeting and audit between the twin and
  the model. That seam only exists if the model call sits BEHIND a
  named interface the gateway reaches through — not inline in the
  gateway's own source. So the tool owns the **whole** grounded ask:
  grounding reads → model call → citation validation (Q1, locked).
- **Observability.** An ask is a multi-second, multi-phase,
  non-deterministic call; without a trace, a slow or wrong answer is
  unexplainable. Langfuse gives the shape (phase timings, the prompt,
  the answer, the citation verdict) without the gateway carrying any
  tracing code of its own.

### The tool (`ask_tool.py` — new, UNgated)

A hand-rolled **stdio MCP server** (JSON-RPC 2.0, protocol `2024-11-05`,
stdlib only — the m1 `mcp_server.py` pattern) exposing ONE tool,
`grounded_ask(question)`. It reads the twin's events / findings / kpis,
builds the evidence bundle, calls the model, and validates the citations
— then answers in the **exact payload shape the gateway always
returned** (`answer, citations, unknown_citations, ungrounded, model,
grounded_on{events,findings}`). The client side (`AskToolClient`) spawns
the tool as a subprocess and **never raises**: a transport or protocol
failure maps to the same `(502, bad gateway)` the ask already answered
with, so a dead tool degrades to a named 502, never a crash.

**The contract is preserved, not re-invented.** The 502-never-guess
rule (an events grounding failure is a 502, never a guessed answer),
the citation validation, the `ASK_MAX_QUESTION` bound, and every
`AskError` detail string are test-pinned and unchanged — the tool is
the SAME code path, relocated. The pure functions stay in `gateway.py`
(the tests pin them there); the tool imports them, so the logic has one
home and the boundary has one owner.

**The gateway stays stdlib-only.** The AST gate (`test_r1.py`) scans
`gateway.py` + `consumer.py` and nothing else; `ask_tool.py` is outside
its scope, which is the sanctioned way to carry the subprocess/JSON-RPC
machinery. The gateway's `_answer_ask` now does exactly one thing — hand
the ask to the injected tool — and **no tool injected is a named 503**
("the grounded ask is not wired"), never a silent 404 or a guess. The
tool is injected from `stack.py` (the injection seam), never imported
into `gateway.py`.

### The Langfuse mirror (fail-soft, no image change)

One ask = one trace: a root `grounded_ask` span plus three children —
`grounding`, `model_call` (a generation observation carrying the prompt
and the answer), `citation_validation`. It is **stdlib OTLP-JSON** — no
SDK, no exporter package, no image change (Q2, Option A(b)): the wire
shape Langfuse's ingestion accepts, POSTed with Basic auth from the
`LANGFUSE_*` keys. **Fail-soft by construction:** exports are single
POSTs on daemon threads, the first failure is named to stderr and then
quiet — an ask never waits on, or fails because of, its own mirror.
**Keys ride only in the Authorization header; no credential ever lands
in a trace attribute, span, or metadata field.**

**One gotcha, learned against the Langfuse source and pinned in code:**
under Langfuse v4's `events_only` write mode every span is persisted as
one events row whose `input`/`output` come ONLY from
`langfuse.observation.input/output` — and the UI reads a trace's own
input/output off its ROOT row. The canonical `langfuse.trace.*` pair is
consumed but never populates that record on this path. So the root span
carries **both families** (`trace.*` for name/metadata, `observation.*`
for the I/O) — sending one blanks the UI, sending both keeps the mirror
whole under either write mode. (`events_core` stores a ~200-char preview
of each; `events_full` holds the full text the detail view reads.)

**Proven end-to-end, mechanically:** `POST /v1/ask` → HTTP 200 with
citations; the trace lands in Langfuse (verified in ClickHouse — the
`events_only` deployment disables `GET /api/public/traces`, so the REST
read-back is not the proof; the rows are). The full evidence is the
verification-log row below. The one thing NOT done here is Mike's visual
eyeball of the trace in the Langfuse web UI — deferred as **D10**.

## Named, not built (carried seams — so they don't leak in)

- **Real Sparkplug B** (protobuf payloads + Tahu clients) — JSON for
  the PoC; the template registry's hints are the seam where protobuf
  metric metadata would land. When real devices arrive, the adapter
  already understands the lifecycle.
- **TLS certificates for real devices** — self-signed dev certs in
  T2; real CA trust is Mike's infrastructure. The config surface is
  named; the certificates are not invented.
- **Grafana attach (the whole dashboard step)** — Mike, 2027-01-01:
  no Grafana on this system yet. T3 builds the interface (time-window
  lane + `twin_ro` role + compose seam); the container, provisioning
  and dashboards join at a later attach step. When it lands:
  read-only role, dashboards-as-code, loopback bind, and org/teams/SSO
  is a deployment decision — named, not guessed.
- **OPC UA / WoT federation** — the templates cite standards as
  schemas; an actual OPC UA companion-spec adapter is a different
  wire, named not built.
- **Ack-triggers-mitigation** (m8 open #8) — still open, still Mike's;
  T5's placement automation does NOT imply execution automation.
- **Invoice/bill sources** (m8 open #7) — schema designs when the
  first source is named; not in this run.
- **Password change · login rate-limiting** (m8's credential-seam
  follow-ups) — unchanged seams; T2's broker credentials are the
  broker's story, not the edge's.
- **File-driven floor plans** (m7/m8 carried) — own milestone.
- **Multi-site / Ditto revisit** — unchanged trigger conditions
  (ROADMAP §3).
- **Virtual-to-physical actuation** — always out; the twin stays a
  shadow. Dynamic onboarding automates discovery only.

## Deferred to Mike (the sign-off pass — precise questions, nothing guessed)

| # | Item | Question for Mike | Unblocks |
| :-- | :-- | :-- | :-- |
| D1 | Sign-off | **DISCHARGED 2027-01-02 — Mike signed the whole milestone** (T1–T6 + Exit + the post-Exit rows; "commit everything and sign off the milestone"). The per-gate Closed column now reads "signed off", the verification log carries the Sign-off row, and the root README's m9 row landed at sign-off, per convention. | Milestone close |
| D2 | Walkthrough shots | His own screenshots (`milestone-9-app_*` in `assets/`) — the onboarding drill moment, the history drawer, the compose stack. Never regenerated by the run. **PARTIAL 2027-01-02:** the compose-stack, Grafana and Langfuse shots landed in `assets/` and are embedded in the README ("Shots from the run"). The "history drawer" does not exist as a UI surface — the web UI never consumes the TSDB endpoints (`read_telemetry`/`read_buckets`); the history story is Grafana's (shot delivered). The onboarding drill (T5) has no dedicated UI screen — its visible effect is a newly placed device on the floor; a shot of it is optional. **CLOSED 2027-01-02:** the grounded-ask pair (answered + never-guess refusal) joined the set and is embedded in the README's "Shots from the run" — the shot set is complete. | README gate-shots |
| D3 | Open #7 (invoice/bill source) | Name the first source; its schema designs against the template registry. | Store schema work |
| D4 | Open #8 (ack-triggers-mitigation) | Build the automation (gateway executes the approved action through the write path) or keep consent-only. | Gateway write path |
| D5 | Real broker certificates | Which CA / cert story for real devices on the hardened broker. | T2's TLS seam closing |
| D6 | Grafana attach step | **DISCHARGED 2027-01-02 — Mike's ruling supersedes the 2027-01-01 deferral.** Grafana joins the compose stack: `grafana/grafana:13.0-slim`, loopback 127.0.0.1:8801, datasource + dashboard provisioned AS CODE (`deploy/grafana/` — twin_ro, read-only; admin login via the GRAFANA_* knobs). Still Mike's: the named three dashboards' final form (cold chain / vibration / throughput) and any LAN/SSO/teams shape. **FIXED 2027-01-02 (post-discharge, Mike's screenshot):** every panel showed "No data — no default database configured": Grafana ≥ 12.2 IGNORES a top-level `database:` key when connecting (grafana/grafana#112418), so the provisioned datasource had the db in a slot the runtime never reads. `database` moved into `jsonData` in `provisioning/datasources/twin.yaml.tmpl`; proven via `/api/ds/query` with the panels' exact SQL (readings_latest → 7 rows; readings_1h → frames with `$__timeFilter` expanded), twin_ro SELECT rights checked first. | The dashboard-provisioning proposal + Mike's dashboard review |
| D7 | Retention numbers | The hot-window and retention days in the policy file are named defaults (telemetry hot 30 d, compressed 400 d, blobs 30 d) — his call before `--apply` ever runs against real data. | Retention apply |
| D8 | Timescale image path | T1's image pin: Docker Hub unreachable + the cached `-oss` image lacks TSL (caggs refused) → self-built `m9-timescale:dev` from a digest-pinned `postgres:18` base + pinned `timescaledb-2-postgresql-18` 2.32.3 (anti-drift intent holds, build path deviates; T1 log row). Keep the self-build as the standing path, or re-pin to the official `timescale/timescaledb` image (+ digest) once Docker Hub recovers? T2's compose image reference follows the answer. | T2 compose image pin |
| D9 | `_drop_store` CASCADE race (pre-existing T1) | `migrate --fresh`'s `DROP TABLE readings CASCADE` races TimescaleDB's cagg workers → intermittent `tuple concurrently updated`. Reproduces deterministically under the T1 suite; NOT fixed in T2 (out of gate scope). Recommended fix: drop the caggs and their jobs explicitly before the CASCADE, or retry the drop. **EXECUTED at T6 (2027-01-01), per the recorded recommendation:** `_drop_store` now deletes ONLY the `policy_refresh_continuous_aggregate` jobs first (the racer; `init_schema` re-adds them on every rebuild, `if_not_exists`) and retries the CASCADE on the "concurrently" window (both observed variants — "...deleted" and "...updated"). The probe: 5 jobs → 2 → 5 — the refresh racers die, `policy_telemetry` + `policy_job_stat_history_retention` are NOT the store's to delete and stay untouched; evidence: 249 green × 3 consecutive full runs (pre-fix: 3 of 4 runs errored mid-suite, the error moving between tests — the signature of the catalog race). | The next store-touching gate — DONE at T6 |
| D10 | Langfuse trace — Mike's visual eyeball | The grounded-ask trace is proven to LAND (ClickHouse rows: 4 spans, root I/O, the generation's prompt/answer, metadata — the post-Exit verification row above). What a run cannot do is the HUMAN look: open the trace in the Langfuse web UI and confirm it reads the way Mike wants — and whether the trace name (`grounded_ask`) and the metadata keys are the right vocabulary, or should be renamed. **VISUAL CHECK DONE 2027-01-02 (Mike, screenshot):** the trace renders in the UI — input question, full answer, 4-span tree with timings; no naming objection raised. | Nothing blocks — discharged by the eyeball; naming stays Mike's if he ever wants to reopen it. |

## Conventions (inherited)

- One idea at a time; every gate verified against explicit criteria
  with tool output — **mechanically closed in this run, never
  self-certified as signed-off** (§Unattended protocol).
- The canonical log is never mutated; decisions live only in the audit
  lane; SQL mirrors state.
- Motion-honest: values come only from state; nothing fabricated.
- The plant is never named — only "Food Processing Plant."
- Web tests: zero-dep `node --test` (the m7 tree); backend: pytest;
  python via uv. Runners are the source of truth — exact test counts
  are never pinned in docs.
- Screenshots/media → `assets/`, named `milestone-9-app_*` — **Mike's
  files only** (D2); drill captures may be committed as drill evidence
  with their captions saying what they prove, never as sign-off shots.
- Every new backend capability is a named scope change landing behind
  the gateway, with the mirror discipline (the ROUTES ↔ ACTION_MAP
  parity test carries; the new telemetry-history lane rides it).
- When a gate closes, add the milestone-9 row to the root README
  milestone table — **at sign-off, Mike's keystroke** (D1).

## Verification log

*Filled as gates close — tool output, with dates. In an unattended run
every row says "mechanically closed — sign-off deferred"; the sign-off
pass rewrites the column's meaning, never erases the evidence.*

| Gate | Closed | Evidence |
| :-- | :-- | :-- |
| T1 — Store swap | 2027-01-01 — mechanically closed; **signed off 2027-01-02 (Mike)** | **The store (`store.py`):** schema `"timescale/1"`, stamped in `meta` like m8's; per-op psycopg connections (PG's concurrency makes m8's WAL dance unnecessary, not harder — the gateway writes and the twin read from different threads, check-then-write ops hold the gateway's `_WRITE_LOCK` across decision + mirror, read-committed per-op transactions match m8's safety level). The gateway stays stdlib — psycopg/bridge arrive by INJECTION via the stack (m6's AST whitelist holds; the gateway source never names psycopg). **Hypertable** `readings` (device_id, metric, ts, value, quality) time-partitioned; the three continuous aggregates `readings_1m`/`readings_10m`/`readings_1h` (T4's chart work folds from these); m8's latest-wins `readings` becomes the `readings_latest` DISTINCT ON view — the wire contract (latest reading per device+metric) is unchanged, and the strict-first-writer rule carries (an older instant never rewinds; ties go to the first arrival). **Plain tables ported 1:1** from `sqlite/2`: rooms · placements · users · names · devices · lifecycle · writes · meta — same columns, same fold semantics, same `unapplied` reason strings. **Wire-order fidelity:** m8's names/devices/readings scans rode SQLite's implicit rowid — the store now carries explicit `seq BIGINT GENERATED ALWAYS AS IDENTITY` on names, devices, AND readings; `read_state` orders by seq, and readings join `readings_latest` on `min(seq)` per (device, metric), so the discovered pool and the readings rows keep first-arrival order across the substrate swap. Points ride as JSON scalars (no REAL/NUMERIC affinity trap — the fold serves the record's bytes, so the store carries them exactly). **The `quality` seam, named:** the PoC wire carries no quality field — the hypertable's column is a named NULL seam, recorded in the store's docstring, never fabricated. **Refused by name at both doors:** `require_built` (the entry points' startup check) and every read door — an unreachable database ("build it first with m9-migrate"), an unstamped database ("an empty database is not a store"), and a stamped stranger (both versions in the message, rebuild named) are three distinct named refusals; `to_regclass` guards everywhere (one aborted statement kills a PG transaction — the exception is not enough, the transaction is already dead).<br>**The import step (`migrate.py`):** `m9-migrate` — seeds + audit sidecar + discovery sidecar → the PG store, reconciled row-for-row against the m4 fold oracles; the dev-container run reconciled rooms=9 · placements=3 · users=1 · writes=6, exit 0 (audit: `../milestone-8-app/run/audit.jsonl`). A populated store is refused by name. A deliberately corrupted seed exits 1 WITH THE MISMATCH NAMED (the gate test plants duplicate usernames that straddle another surviving user: fold's dict keeps FIRST position, the store's `ON CONFLICT … DO UPDATE seq = excluded.seq` takes LAST — a REAL divergence the reconciliation must CATCH; m8's SQLite store did exactly the same, so the carry is 1:1; the repo seeds are empty, so it never fires in production — the test proves the oracle is load-bearing). `--fresh` drops the store's own vocabulary (the hypertable cascades its aggregates and the view; nothing outside the vocabulary is touched) and rebuilds — the replay-rebuild drill, on the new substrate, green.<br>**Wire contracts re-run, byte-identical:** ALL ELEVEN of m8's test files ported (identical test names, the corpus carried over record for record) — **174 green** against real PG; the fold==SQL byte-identity gate re-pinned (`json.dumps` equality — dict `==` passes on reordered keys; m8's `_dumps` trap, pinned again); the O7 hard proof re-run against the PG store over real sockets; the injection probe (`'; DROP TABLE placements/users/names; --`) stored inert and served back verbatim. **m8's own suite stays green UNMODIFIED (171) as the drift oracle** — the substrate swap changed nothing the old build could observe.<br>**Skip-by-name, demonstrated once, in the log:** a dead DSN (`127.0.0.1:1`) → "36 skipped in 0.02s", the reason printed per test, the count in the run output, never hidden. The demonstration earned its keep immediately: the skip path had never executed while PG was up, and the demo caught an invalid `pytest.skip(pytrace=…)` kwarg in conftest (that is `pytest.fail`'s) — fixed before the close. A gate that skips silently is a gate that lies; a skip path nobody ran is a skip path nobody tested.<br>**Image deviation (recorded, not guessed — D8):** the mission pins `timescale/timescaledb` + digest and refuses `latest`. Docker Hub is unreachable from this machine; the one cached image (`latest-pg18-oss`) is Apache-license-only — no TSL library, caggs REFUSED, the license GUC stuck at `apache` — and the mission requires caggs. So: a self-built `m9-timescale:dev` from `postgres:18@sha256:64c8b0d31e4ab6ea665e8426ea406a94bf52de3c05b3a4a8bf713704eefa9328` + packagecloud `timescaledb-2-postgresql-18` = `2.32.3~debian13-1807` (`deploy/timescale.Dockerfile` — base digest and package version recorded there); verified: license `timescale`, all three caggs live. The anti-drift intent holds (pinned base digest + pinned package version, no floating tag); the build PATH deviates. Local-build precedent: m6's broker. Whether to re-pin to the official image once Docker Hub recovers is Mike's call (D8) — T2's compose reference follows the answer.<br>**Suites + gates:** m9 pytest **174** green (11 ported files + conftest's probe/create machinery; `twin_test`, C-collation from template0 — the wire's text orders are BYTE orders) · m8 **171** green, unmodified · canonical sha `b828439a…` pinned BEFORE T1 and identical after every run in this gate · the m9-migrate dev-container run reconciled exit 0 before the suites ever touched the store.<br>**Mechanically closed; signed off (Mike, 2027-01-02)** (the unattended protocol's standing line; the evidence above is what the sign-off pass re-reads, never erases). |
| T2 — One-command stack | 2027-01-01 — mechanically closed; **signed off 2027-01-02 (Mike)** | **The stack (`deploy/compose.yaml`):** seven services — timescale (D8's `m9-timescale:dev`), hardened broker, gateway, twin, sim, web (nginx) — plus `migrate` as a one-shot (exits 0 by design; `ps` alone never shows it). Every published port loopback-bound only (5436 / 18884 / 18885 / 8798 / 8800); twin publishes NO host port. Grafana seam commented (D6): only the API seam prepared, no service. **One command:** `run/dev.sh --compose` (preflight port check + healthy-wait) is the same surface as `docker compose --env-file .env -f deploy/compose.yaml up -d` — clean clone → `.env` → up, zero manual steps between; the default `.env` lookup misses the milestone root, so the explicit `--env-file` is the documented invocation. <br>**Drill from a full `down -v` wipe — GREEN:** all six services healthy (broker, gateway, sim, timescale, twin, web each `Up (healthy)` in `compose ps`; images cached from the build path, build itself verified). Two live bugs caught and fixed DURING the drill (below) — that is what drills are for. <br>**Hardened broker:** mosquitto 2.x auth is GLOBAL — one `password_file` + `allow_anonymous false` at global scope, both listeners inherit (TLS cert/key stay per-listener on 18883). Dev cert carries a SAN (OpenSSL 3.x refuses hostname verification on CN-only certs); the real CA trust story is NAMED (D5), not built. **Anonymous refusal pinned by a test that tries:** raw in-container probes — anonymous publish REFUSED (rc=5), wrong-credential REFUSED (rc=5) — and `tests/test_t2_broker_anonymous.py`, **2 passed against the live stack, zero skips**. <br>**End-to-end chain proven with hard numbers:** `/v1/devices` shows three SIM devices online, discovered via NBIRTH at stack start (`emitter: m9-sim`); `lifecycle` holds `transport_up` + three `birth` rows carrying `{"emitter": "m9-sim"}`; the hypertable counts **546 readings** at first capture, growing to 672. SSE through nginx: one `snapshot` frame first (NO `type` key — all three devices with live readings) then **24 reading deltas in 8 s** (deltas carry `type`, snapshots don't — the wire contract rides through untouched). The surface serves the SPA shell through nginx (GET / → 200); `/v1/health` returns 401 through the proxy WITHOUT a token (the request reached the gateway and came back — the proxy path is proven) and 200 WITH one. <br>**No-reload chain — the broker-kill drill (m8's Exit chain, now on compose; drill 1 of 2 — Exit runs the second, once per stack shape):** broker killed at 13:12:35 → the SSE lane names FEED DOWN: a `transport` frame `state: "down"` ("Unspecified error") + three `gap_opened` (each `reason: "broker_disconnect"`, window start stamped) + three `device_death`. The bridge reconnects (`transport: connected` at 13:12:42) but **misses the rebirth burst** — the broker's own log pins the mechanism: at startup (epoch 1798808955) every NBIRTH has a `Sending PUBLISH to gateway-bridge` line; for the post-kill burst (m304–306, epoch 1798809162) there is NONE — sim's paho reconnected before gateway-bridge's re-SUBSCRIBE registered, births landed with zero subscribers, dropped (no retained, by design). The lane then refuses fail-closed BY NAME: every NDATA from an offline device logged as `refused` with the full reason ("data flows only from a born-and-online device; rebirth (NBIRTH) first, the lane is fail-closed…") — ~6 every 2 s, no silent drops, no confident value from a device that left the pool. The documented recovery is the emitter's rebirth: `restart sim` → three `device_birth` + three `gap_closed` with exact windows (from 13:12:35.342 → to 13:14:00.29+) + 36 reading frames resume, pool all online; `lifecycle` keeps the arc durably (seq 248–252, birth+gap rows). **Gaps windowed, never backfilled — hard check:** ZERO readings in the store between the window's from and to; readings resume landing at 13:14:02. <br>**Canonical log:** sha256 pinned BEFORE the drill, re-verified identical AFTER (hash-only compare) — `b828439a…7c1`, untouched across the whole drill. <br>**Suites:** m9 **176** green, ZERO skips (the T2 tests ran against the live stack — the skip path exists and stays exercised by T1's dead-DSN demo) · m8 oracle **171** green, unmodified. <br>**Fixed during the drill (live bugs, not hypotheticals):** (1) the broker cannot run under bare `cap_drop: ALL` — its root entrypoint needs DAC_OVERRIDE/CHOWN/SETUID/SETGID to generate passwd+certs before dropping to the mosquitto user; `cap_drop` removed entirely, NAMED exception alongside timescale; NNP stays (the drop is privilege LOSS). (2) web's nginx master chowns its cache dirs to the worker user — EPERM under bare `cap_drop: ALL`; unlike the broker, the needed set is exactly knowable, so web KEEPS `cap_drop: [ALL]` and re-adds the minimum: `cap_add: [NET_BIND_SERVICE, CHOWN, SETGID, SETUID]`. Five services still carry cap_drop ALL; the header comment names both exceptions and web's cap_add. (3) `postgres:18` moved PGDATA to `/var/lib/postgresql/18/docker` — compose pins `PGDATA: /var/lib/postgresql/data` explicitly, else the volume persists NOTHING (verified: probe row survives a full container recreate). <br>**Two bugs in the pinning test itself, found and fixed:** paho 2.x `MQTTInfo.wait_for_publish(timeout)` returns None even on success — the verdict is `info.is_published()` after the wait, never the return value; and `importorskip` returns the LEAF module, so binding it and then writing `name.mqtt.client.X` fails. The test that pins the gate has to be right first. <br>**Carried, not hidden:** the NBIRTH-lost race is m8's documented coin toss — the compose file names it, the broker log above pins the mechanism, and the named recovery (emitter rebirth) is exactly what the drill exercised. `TEMPLATE_REGISTRY_PATH` is carried in `.env.example` but NOT consumed (T4's data, not code). `.env`'s PG password stays alphanumeric — compose substitutes it unsubstituted into DSN strings (named gotcha in `.env.example`). `_drop_store`'s CASCADE race is pre-existing T1 behavior, reproduced deterministically — recorded for Mike (D9), not fixed here. <br>**Mechanically closed; signed off (Mike, 2027-01-02)** (the standing line; the evidence above is what the sign-off pass re-reads, never erases). |
| T3 — TSDB telemetry + API | 2027-01-01 — mechanically closed; **signed off 2027-01-02 (Mike)** | **The history surface (`store.py`):** the bridge's `note_reading` writes the `readings` hypertable with m8's fail-closed discipline carried whole (unparseable stamps named, never land; ties don't outrank honest stamps); latest-wins stays the `readings_latest` DISTINCT ON view — the wire contract is UNCHANGED, history is NEW surface beside it, never a change to it. Two readers, both store-injected: `read_telemetry` (tail cap `ORDER BY ts DESC, seq DESC LIMIT limit+1` → reversed, `truncated` an honest +1 probe — DEFAULT_LIMIT 200 / MAX_LIMIT 1000) and `read_buckets` (folds from the caggs, `ORDER BY … DESC` + `.reverse()` so the SQL list is LIST-equal to the pure fold oracle `_bucket_floor` + `fold_readings` — epoch `// seconds * seconds` UTC floor; avg/min/max ignore NULL `value_num`; `last_value` is the TEXT blob at max ts; sorted (bucket, device_id, metric); the shared corpus is multiples of 0.25, so SQL avg and Python sum agree bit-for-bit — equality, no tolerance). Dispatch: `zone` present → the log lane ALWAYS (m8's contract rides untouched); zone + window keys → named 400; window keys without a store → named 400; window keys WITH a store → `_read_telemetry_history` stamps `"source"` itself, so `with_evidence` rides only payloads that carry no source of their own. `StoreError` → a named 500 `refused`; `ApiError` → 400. ZERO gateway edits — the lane is m4's, with the store injected.<br>**Equivalence drill — row count = readings published, CITED, not vibes:** sim run to quiescence → C1 = 11292; `compose kill -s INT gateway` (the bridge prints its lane summary ONLY on the KeyboardInterrupt path — no SIGTERM handler; exit 0 + the summary) → `{"births": 6, "deaths": 6, "malformed": 0, "readings": 11292, "refused": 234, "transport_down": 1, "transport_up": 2}`; the bridge increments `readings` ONLY after both store AND hub writes succeed, so readings 11292 == `SELECT count(*) FROM readings` == 11292 is a strict equation. The 234 refusals: ONE burst 13:12–13:13 UTC (the sim-restart gap), every one "reading from … while it is not online" — fail-closed BY NAME, written nowhere, counted nowhere; malformed 0. Latest-wins byte-parity: m8's suite re-runs green UNMODIFIED (171) as the drift oracle; the live counterpart through the edge — `/v1/devices` with the ops token serves `{metric: {value, ts}}` for all three devices (temp_c 2.06, alarm_state 0, snapshot base64, status "running", vibration 0.73), fresh stamps, m8's shape untouched.<br>**The window lane through the edge (criterion 3):** contractor raw window `?from=2027-01-01T13:00:00Z&to=2027-01-01T15:00:00Z&limit=5` → HTTP 200, `"source": "hypertable"`, 5 rows, `truncated: true` (the +1 probe, live), query echoed; bucket window `?bucket=1h&limit=6` → 200, `"source": "readings_1h"`, six buckets folding off the live caggs (the refresh policy folds every minute, end_offset 1 min) — e.g. SIM-COLD-STORE-TEMP temp_c @13:00: n=1479, avg 2.528…, min 0.5, max 4.0, last_value 2.1; the `snapshot` bucket shows the NULL rule live — avg/min/max `null`, `last_value` a ~100KB TEXT blob (the rule that keeps the fold honest; also why the first unfiltered dump flooded the terminal — summarize before you dump, learned the hard way). Policy: `read:telemetry` rides policies.json — contractor EXPLICIT, analytics via `read`, guest default-deny unchanged (pinned by the suite with `guest:tok-guest`, not in policies.json); the live audit trail names the grant verbatim: `allowed: policies.json grants 'read:telemetry' to 'contractor'`. Refusals through the edge, all by name: no token / wrong token → 401 `unauthorized` — client detail "Authorization: Bearer <token> is required — every route, including health", audit `why` "missing or unknown bearer token" (one response, two fields, both cited); contractor `zone` + `from` → 400 "zone and from/to/device/bucket cannot ride together — zone is the canonical log's vocabulary (the store's readings carry no zone column)…"; window keys without a store → 400 "the history lane (from/to/device/bucket) needs a history store".<br>**`twin_ro` (criterion 4):** `ensure_readonly_role` — empty knob = named note; non-alphanumeric password = named StoreError (compose substitutes it UNSUBSTITUTED into DSN strings — the alnum rule, named in `.env.example` beside the knob); an existing role CONVERGES (ALTER … LOGIN PASSWORD), an absent role is CREATE'd with `psycopg.sql.Literal` (Identifier renders as a COLUMN — the psycopg3 trap, paid for and learned); the SELECT grants re-run EVERY time (convergence, not create-once). Hooked in `migrate()`'s rebuild path and bootstrap's already-built path. Live: `m9-bootstrap: twin_ro: created — LOGIN, SELECT-only`, exit 0; the drill on 5436: `SELECT count(*) FROM readings` → 11688, then INSERT / UPDATE / DELETE → `ERROR: permission denied for table readings` — all three writes refused BY NAME, the row count unchanged after (11688). The role is never dropped (the tests drop it themselves to pin creation). DSN shape in `.env.example`: `TWIN_RO_DSN="postgresql://twin_ro:devonlyreadonly1@timescale:5432/twin"` — the attach step is config, not rediscovery.<br>**Retention (criterion 5):** policy is DATA — `policies/retention.json`, schema `milestone-9-retention/1`: telemetry → `readings`, compress_after 30 days, drop_after 90 days; log → `forever`, never touched (m6's log-bytes pin carries the enforcement — the canonical sha `b828439a…` pinned BEFORE and identical AFTER, hash-only). Resolution order `--policy` > `$TWIN_RETENTION_POLICY` > `/opt/policies/retention.json` > the repo file. `m9-retention` is host-side (NO compose retention service — named); dry is the DEFAULT, `--apply` explicit. The live drill: dry → three "would:" lines (enable chunk compression on readings, segmentby device_id, metric / orderby ts DESC; compression policy compress after 30 days; retention policy drop after 90 days) + "dry run — nothing changed; re-run with --apply to enforce"; `--apply` → jobs 1003 (`policy_compression`, compress_after 30 days) + 1004 (`policy_retention`, drop_after 90 days) in `_timescaledb_catalog.bgw_job`; the dry re-run on the applied stack → "nothing to do — policy already in place", same job ids. The expired-blob citation degrades to `{"state": "expired", "citation": "blob expired"}` — m3's rule re-pinned (`test_expired_blob_citation_degrades_to_blob_expired`), never a broken citation.<br>**Suites + gates:** m9 pytest **206** green — `test_t3_telemetry.py` (13, criteria 1–4) + `test_t3_retention.py` (10, criterion 5) join the T1/T2 files; one transient `seeded_store` fixture blip on the first full run (the test passes alone; the re-run is a clean 206) — named, not hidden. m8 oracle **171** green, UNMODIFIED. m4 **181** green via `uv run` (pyproject declares pyyaml; the m9 venv does not — the wrong interpreter's collection error was a tooling mistake, not a repo fact). Canonical sha pinned before AND after the retention drill — identical.<br>**Carried, not hidden:** (1) the stale-image rule, learned LIVE — after ANY code change, `compose build` THEN `up -d`; the 12:58-built image predated every T3 code change (13:42–13:53 — in-image bootstrap had no `ensure_readonly_role`, in-image m4 had no `_WINDOW_KEYS`), so the stack ran pre-T3 code until the 14:15 rebuild; everything cited above is post-rebuild. (2) NBIRTH-lost race = m8's documented coin toss — carried, not fixed. (3) Grafana stays DEFERRED (D6) — the compose seam stays commented, no service; what T3 built is the API seam ANY future consumer (Grafana included) hooks into, without this run depending on it.<br>**Mechanically closed; signed off (Mike, 2027-01-02)** (the standing line; the evidence above is what the sign-off pass re-reads, never erases). |
| T4 — Template registry | 2027-01-01 — mechanically closed; **signed off 2027-01-02 (Mike)** | **The registry (`templates/` + `template_registry.py`):** seven seed templates, one JSON each — temperature (IEC 60751 probe-class naming borrowed; `cold-store-temp`; sparkline), vibration (ISO 20816 zone bands A/B/C/D as coded thresholds — boundaries 1.4 / 2.8 / 4.5 mm/s RMS from ISO 20816-3:2022 Table A.2, Group 2 rigid support, the standard itself disclaims them as acceptance specs; `work-center-vibration`; sparkline), humidity (%RH — gauge; standard_ref names the absence: a unit convention, no standard behind the readout schema), pressure (bar — gauge; same honest absence), energy (kWh; IEC 62053 meter-class naming borrowed; sparkline), camera (the EXISTING INSTAR vocabulary — base64/JPEG snapshot, alarm_state, trigger_count; `vision-cam`; jpeg), generic (declares NO metrics — the honest absence: a generic device's metrics arrive on the wire, named at birth (T5); table). Every template carries `template_id`, `schema_version` (`templates/1`), `standard_ref` (names its source or the absence), `metrics[]` (id, value_type ∈ profiles/1's read primitives, unit OMITTED where the wire carries none, range where a standard defines one, zones — vibration only), `readout` hint, `placement_profile` (m7 P11 vocabulary or null). The version key is a vocabulary: a new template schema JOINS `KNOWN_SCHEMA_VERSIONS`, never replaces it — old devices keep replaying under the schema they were born with.<br>**The loader's refusals — every one NAMES what it refuses:** malformed template named by FILE and FIELD (`broken.json … 'schema_version' must be a string`); broken JSON named; unknown `schema_version` names the CLAIMED tag AND the full known vocabulary — never guessed (m6 R5's discipline at the registry's door); inverted range / non-numeric range bound; unknown value_type (the claimed type + the read-primitive vocabulary in the refusal); duplicate metric id; duplicate template_id (names the claimant file); unknown `placement_profile` (claimed id + the P11 vocabulary); zone gaps and overlaps (bands must be contiguous — a gap codes readings to NOWHERE, an overlap to TWO bands), bounded top band refused (the last band cannot say "beyond" any other way — `to: null`, open-ended), duplicate zone id; empty directory refused ("empty vocabulary" — never an empty vocabulary served); missing registry names EVERY candidate tried (the retention "tried: …" shape).<br>**Doors — fail-closed at BOTH entry points** (T1's two-doors precedent): `stack.py` (gateway) and `twin.py` (twin) both validate the registry at startup; refusal shape `refused to serve: {exc}` + exit 1; the store door precedes the registry door at both (a real-door test must build the store first, or the refusal is the store's). **Path resolution:** explicit argument > `$TEMPLATE_REGISTRY_PATH` > `/opt/templates` (the image's explicit COPY) > the repo's `templates/` — the knob is AUTHORITATIVE when set: a typo'd knob that quietly served the packaged copy is worse than a refusal (pinned by test). Compose hardcodes `TEMPLATE_REGISTRY_PATH=/opt/templates` in the twin and gateway environment blocks (container env is the only knob inside the image — no `.env` inside the image); `deploy/Dockerfile` COPYs `templates/ → /opt/templates`, `web.Dockerfile` COPYs the same seeds and imports them at build time.<br>**The surface's copy:** `web/src/device-templates.ts` imports the SAME seven seed files with `with { type: "json" }` — data, no fetching, no logic (JSON imports verified on host node v26.14.0 AND in-image node 20.19.2 — both probed green BEFORE wiring). `import-graph.test.ts` carries `DATA_IMPORT_EXCEPTIONS`: a per-file, per-specifier EXACT-STRING exception map (device-templates.ts → the seven template specifiers) plus a staleness check (an exception no longer imported by its file = violation) — the friction is preserved by design: adding an eighth template must be a deliberate act, tests 1/3/4 unaffected.<br>**Byte parity — the surface never knew:** P10's kind text and metric name list STAY profile-driven (byte-identical by construction); the template drives the per-metric value_type branch only (`tplMetric?.value_type ?? readout?.primitive` — snapshot → the jpeg path, else `fmtReadingValue`, identical bytes for every seeded device); the vibration tile takes its unit template-FIRST with the profile as fallback and its zones from the template; the cold tile's literal `${latest.toFixed(1)} °C` + COLD_BAND 2.0/6.0 untouched. `drawSparkline`'s zones param is an OPTIONAL fourth argument — the band path is byte-identical when null (the fresh-appearance call is unchanged); with zones: boundaries join the scale, washes at alpha 0.12 keyed by zone id, boundary strokes `#3a4150`, the open zone paints to the canvas top, the last dot takes the ZONE_DOT solid color (renderer-owned: A green `#7fbf7f`, B `#d9c47f`, C `#d99a66`, D `#d97f7f`; unknown id falls back green — a wash is never invented for an unknown band). Zone coding is `[from, to)` — a boundary rides the UPPER band (1.4 codes B, not A).<br>**Two divergences RECORDED, not reconciled (named at close, per the unattended protocol):** the vibration device's `status` rides the wire as a STRING (`"running"`) while profiles/1 says int, and the camera's `alarm_state` rides as an INT (0) while profiles/1 says string. The templates carry the WIRE's truth (camera.json / vibration.json pin it); the profiles keep their own vocabulary; neither metric renders through a DIFFERENT branch on either side (neither is a snapshot — both are text rows), so the surface's bytes never changed. Pinned in `test_t4_templates.py` (`PINNED_DIVERGENCES`) as facts about the wire — not silently repaired, not guessed at.<br>**Tests — each code path fires (the gold-set discipline):** `tests/test_t4_templates.py` — **25 green, zero skips** (the door test ran against live PG): seeds load with expected ids/hints/profiles · all four readout hints carried by the seeds · every declared value_type ∈ READ_PRIMITIVES and the union covers float/int/str/snapshot (bool is loader vocabulary — no seeded device streams one; the honest absence) · every standard_ref names its source or the absence · generic declares no metrics · the PARITY SURFACE against m4's profiles (placed templates COVER every profile metric — the P10 row list is profile-driven, a missed metric would render through the fallback alone; units byte-identical wherever both declare one — template-first rendering with the profile fallback is identical when they agree; value types agree with the profile's primitives EXCEPT the two pinned divergences, which are asserted AS divergences) · every loader refusal by name · path resolution (missing registry names all candidates — `_PACKAGED`/`_REPO` monkeypatched; knob authoritative; explicit wins) · the REAL DOOR end to end: `twin.main()` against a built store (`clean_dsn` + `migrate()`) with a corrupted `TEMPLATE_REGISTRY_PATH` → exit 1 + stderr naming `broken.json` and the field that broke (skip-by-name when PG unreachable — conftest's precedent). Web: `device-templates.test.ts` — **7 green**: all seven seeds present, ids unique · every hint resolves (undefined template → the profile path renders exactly as before) · zone coding at every boundary (0.5→A, 1.39→A, 1.4→B, 2.79→B, 2.8→C, 4.49→C, 4.5→D, 999→D — the open zone says "beyond") · below the first band: undefined, never clamped · unit lookup template-first with the caller's fallback answering (no template → the fallback — byte-identical to the pre-registry path; camera metrics OMIT the unit key, the profile's "" answers) · unknown id/profile → undefined, never a guess · placed templates cover their profiles' metrics. The m8 suite has NO fixtures/ directory — the parity evidence is m8 riding UNMODIFIED as the oracle plus the rendering-parity tests plus the template-vs-profile equality above.<br>**Live drill (compose, from intact cache — apt/npm layers untouched, never invalidated):** `compose build` → all four images green; the IN-IMAGE `npm run build` (npm test && tsc --noEmit && vite build) passed WITH the JSON imports and the new test file — the templates reach the bundle through the build itself, and the in-image build ran the zone tests. `up -d` → all six services healthy; **gateway healthy = both registry doors passed at startup** (a refused registry exits 1 — a healthy gateway is the positive proof). In-image `/opt/templates` holds all seven files. **The door refuses IN-IMAGE, not just on the host:** an exec probe planting a corrupt template → `REFUSED BY NAME: /tmp/broken-t4/broken.json (template 'broken'): 'schema_version' must be a string`. Live readouts through the edge (`/v1/devices`, ops token): all three SIM devices online, m8's exact shape — `SIM-COLD-STORE-TEMP temp_c float 1.83` · `SIM-WORK-CENTER-VIBRATION status str 'running', vibration float 0.1` · `SIM-VISION-CAM alarm_state int 0, snapshot base64 JPEG (161908 chars, /9j/ prefix), trigger_count int 14` — the wire's pinned facts (status str, alarm_state int) visible live; the template describes exactly these. Web serves 200 through nginx; zone painting rides the same bundle (the in-image build ran the tests that pin the coding; the live visual is a D2 walkthrough shot — Mike's).<br>**Suites:** m9 pytest **231** green (206 + 25 new) · m8 oracle **171** green, UNMODIFIED · m4 **181** green via `uv run` · web **309** green on host (302 + 7 new) + `tsc --noEmit` clean.<br>**README filled:** the registry's docs mirror MISSION T4's criteria exactly; "borrowed schemas, not certification" stated plainly in the README, in every `standard_ref`, AND enforced — the loader refuses a template that names no source.<br>**Carried, not hidden:** D8's image deviation stands as recorded at T1 (re-pin is Mike's call); the stale-image rule applied (build THEN up); the NBIRTH-lost race stays m8's documented coin toss (T5's wire tests will exercise the rebirth path against T2's credentialed broker).<br>**Mechanically closed; signed off (Mike, 2027-01-02)** (the standing line; the evidence above is what the sign-off pass re-reads, never erases). |
| T5 — Dynamic onboarding | 2027-01-01 — mechanically closed; **signed off 2027-01-02 (Mike)** | **The binding (`store.py`):** NBIRTH's template hint rides as a column, not a sidecar — `devices.template_id TEXT`, added by `ALTER TABLE … ADD COLUMN IF NOT EXISTS` riding `_SCHEMA_STATEMENTS` (`init_schema` / `m9-migrate` idempotent; `SCHEMA = "timescale/1"` UNCHANGED — the column is additive, the stamp never moves). NULL is the honest fact for pre-T5 devices: a device that never announced a template is never retroactively bound. `note_birth` upserts with `COALESCE(excluded.template_id, devices.template_id)` — **absence never unbinds** (a hintless rebirth keeps the established binding — the store's own door, not only the bridge's seam). The pre-T5 volume (stamp intact, column dropped — the upgraded stack's old volume): `read_state` serves the missing column as the honest null (defensive `SELECT *` + key check — never a KeyError, never a guessed template); the doors that NAME the column (`device_binding`, `note_birth`) map `UndefinedColumn` → StoreError naming `m9-migrate --fresh` — a half-answer is worse than a refusal. The upgrade path is verified in code (stack startup checks only the stamp; migrate refuses populated stores unless `--fresh` — explicit rebuild is the documented path) but NOT drilled: the drill ran a fresh volume.<br>**The hint door (`bridge.py`):** validated against the registry BEFORE the device exists ANYWHERE. Known hint → discovery record → the P12 pool automatically, with the template's metrics. Unknown template / unknown `schema_version` / partial or non-string pair / registry absent → NAMED quarantine: a `quarantined` lifecycle row (device id, claimed template id, claimed schema version, `why`) and the device exists NOWHERE (`_REFUSED` — no devices row, no hub touch, no half-onboarded device). Missing hint → template-less onboarding, NAMED as such (`templateless` record) — an honest "unknown device", not a failure. Rebirth discipline carries: a bad hint on rebirth → the device onboards under its OLD binding (the lane never guesses a re-identity); a VALID hint on a different binding → NAMED `template-change-refused`, old binding stays, device lands online (identity is its template; a silent swap is refused until a human re-places). Registry injected at the stack's door (`MqttBridge(…, registry=None)`) — None quarantines hinted births BY NAME, fail-closed. **The StoreError guard, widened (drill-caught):** paho's `suppress_exceptions = False` re-raises callback errors on the network thread — an unguarded store failure kills the lane SILENTLY while the gateway keeps serving. The guard now wraps hint resolution AND the landing (`close_gap`/`note_gap`/`note_birth`): a hintless birth on a pre-T5 volume hits `note_birth`'s INSERT naming the column — refused per message, BY NAME, lane survives; `hub.note_birth` runs only after the guard, so a refusal never leaves a half-onboarded device.<br>**The surface's ONE rule (`web/src/devices.ts`):** `templateForDevice(doc, deviceId, profileId)` — identity-first: the discovered row's validated `template_id` → registry, the placement's profile as fallback for the devices that never claimed one, an unknown claim → undefined, NEVER a guess. P10 resolves it from the FRESH doc inside every render; the per-metric badge is template-first (unit, declared range — honest absence names itself with a missing key) exactly when no profile readout exists; the floor's vibration tile takes the same helper. **Drill-caught gap, fixed:** `metricNames` was profile-only — a template-bound device with no profile (pressure) named "no metrics", because the placement record's readings are empty for a profile-less device (no profile → no telemetry join). `readoutMetricNames` — the ONE vocabulary rule: the profile's readouts when the placement carries one (the seeded devices render byte-identically — pinned), else the TEMPLATE's metrics (the registry's word on what the device is), else the placement's own readings (honest, never fabricated). Three new pins, including the dual fixture (a pressure-bound device placed under the cold-store-temp profile → the PROFILE answers; a placement's profile is never outvoted by the registry's identity).<br>**Wire tests — T2's credentialed broker ONLY (the two gates' order is the security property):** `tests/test_t5_broker_security.py` — **2 green against the LIVE stack broker, zero skips**: an anonymous client carrying an NBIRTH-shaped message is refused at the CONNECT (the refusal lands before any topic or payload matters) + the credentialed POSITIVE CONTROL (the same broker, the .env credentials, accepts and carries the publish — a broker that refused EVERYONE would pass the anonymous probe alone, and that is not the fact being pinned). The probe rides a benign topic (`m9/t5-nbirth-probe`, outside the lane's `spBv1.0/twin-poc/#`) — it never pollutes the live store. `tests/test_t5_onboarding.py` — **12 green** (pure seam, the wire driven directly; PG up, zero skips, the REAL seed registry): known hint → bound discovery + pool · unknown → named quarantine, device nowhere · missing hint → templateless, named · every invalid-hint shape refused BY NAME · rebirth discipline (bad hint keeps the old binding; a changed valid hint → template-change-refused named, old binding stays, device online) · registry None → fail-closed quarantine · **the pre-T5 volume pin:** column dropped under the lane → hintless birth refused BY NAME per message, lifecycle `["templateless", "refused"]` with "predates T5" named in the record, births 0, hub untouched, the lane lives to refuse the NEXT birth the same honest way, `read_state` still serves. `tests/test_t2_store.py` +4: the template round-trips through `read_state` · the COALESCE (hintless rebirth never unbinds; same-template rebirth reaffirms, never duplicates) · the pre-T5 volume (read_state serves None; both column-naming doors raise StoreError naming the rebuild) · `init_schema()` re-adds the column idempotently with rows intact and the stamp unchanged.<br>**Live drill (fresh volume — `down -v` → build → up; all six services healthy in 10 s):** (A) **the pool lane names the protagonist WITHOUT hand-registration:** `/v1/devices` (ops token) — `SIM-PRESSURE-HEADER | template_id: pressure | profile: null | state: online | metrics: [pressure]`; the seeded three carry honest `null` bindings. (B) **the scripted human gesture through the surface's own write path:** `POST /v1/devices/placements` with the ops token, `{"action":"place","device_id":"SIM-PRESSURE-HEADER","base_version":0,"point":{"x":1.0,"y":0.5}}` → **201**, edge-minted UUID (`c2b359df-ca23-4f47-acc1-5860ce500c0b`), version 1, room `cut` derived by the fold (the point is the fact, the room is derived); the discovered row serves the LIVE reading (`pressure 1.51` bar — the store's `readings_latest`, fresh stamp); the registry declares gauge · bar with NO range and NO zones → **band painting is VACUOUS — the NAMED degradation** (pressure carries no coded bands; the badge renders `gauge · bar`, the value renders, nothing is invented). (C) **the unknown-template NBIRTH, cited exact:** a credentialed NBIRTH (`SIM-GHOST-01`, `template_id: "flux-capacitor"`) → PUBACK true → the `quarantined` lifecycle row: `{"template_id": "flux-capacitor", "schema_version": "templates/1", "why": "unknown template 'flux-capacitor' — the registry does not know this device type"}`; `SELECT count(*) FROM devices WHERE device_id = 'SIM-GHOST-01'` → **0** — the device exists nowhere; it is absent from the doc's discovered pool. (D) **anonymous NBIRTH refused at the broker — the refusal is the evidence:** a raw paho session with NO credentials → CONNACK reason **135** (not authorised); no publish ever lands. (E) **canonical sha `b828439a…7c1` pinned BEFORE the drill, identical AFTER (hash-only)** — discovery lives in the store + sidecars, as m8's discipline dictates; the log is not the ingestion lane.<br>**Drill honesty (named, not hidden):** the first ghost publish deadlocked — published from inside `on_connect`, which blocks the network thread that must deliver its PUBACK (the repo's own precedent files warn about exactly this; repeated once, caught, redone correctly). The leaked message quarantined too — ONE record per birth is the lane's honest accounting, not a duplication bug; the clean resend is the citation above. The web image was rebuilt after the `readoutMetricNames` fix (build THEN up — the stale-image rule, learned at T3, applied again).<br>**Suites:** m9 pytest **249** green, zero skips (231 + 12 onboarding + 2 broker + 4 store — the broker pins ran against the live stack) · m8 oracle **171** green, UNMODIFIED · m4 **181** green · web **316** green on host (313 + 3 new) + `tsc --noEmit` clean + `vite build` clean.<br>**Carried, not hidden:** pressure's `placement_profile` is null BY DESIGN (the registry's truth — a pressure header has no m7 placement vocabulary): no floor tile (tiles are profile-specific), the P10 popup is the render surface; the gauge badge carries no band painting because the template declares no zones (the criterion's "zone-coded metric" clause is vacuous for pressure — named, never faked). The pre-T5 upgrade path is verified in code, not drilled (the drill's fresh volume sidesteps it — the pinned tests carry the behavior). System-python pytest is broken by a user-level platformdirs shadow (4.11.7 over /usr/lib's 4.14.9) — an environment fact, not a repo fact; every gate above ran through the project's `.venv`.<br>**Mechanically closed; signed off (Mike, 2027-01-02)** (the standing line; the evidence above is what the sign-off pass re-reads, never erases). |
| T6 — Observability + recovery | 2027-01-01 — mechanically closed; **signed off 2027-01-02 (Mike)** | **The observability seams (`observability.py` + `findings.py`, m9 package — the gateway's source never names them):** `setup_logging()` configures the logger "m9" with m6's `JsonFormatter` — structured JSON from all three services (gateway, bridge/twin, store) in `docker compose logs`; `start_metric_flush` daemon thread; knob `M9_TELEMETRY_FLUSH_S` (default 60). OTel providers: console exporter by default (the m6 gate's evidence shape, on the m9 stack); the OTLP exporter seam stays the NAMED swap. Placement discipline is load-bearing: the store stays stdlib-only (its LOG is a plain stdlib logger — no m6 import; m6's AST whitelist scans gateway.py by path); the seams are m9 modules INJECTED via `stack.py` — `setup_logging()` ABOVE the store door (only that move), the OTel providers/flush knob after the registry door, refusals via `print()`. **Findings writer:** m4's record contract + optional evidence; dedup via `evidence.dedup_key` re-read from the sidecar; prefix `FND-TL`; status "advisory"; OSError-tolerant. Edge proxies `/v1/findings` from the twin; compose passes `--findings /data/state/findings.jsonl` to BOTH gateway and twin; both mount `twin-state:/data/state`. `.env.example` carries every new knob; live values gitignored. **Three live defects caught and fixed DURING wiring (named, not hypotheticals):** (1) `setup_logging()` sat AFTER the store door — the store's own open log ran unconfigured; moved above (the only move). (2) A DSN password leaked into rendered text — `dsn_handle()` is now PUBLIC in `store.py` and the ONLY way any module renders a DSN into text. (3) A `%s` in the findings dedup log line (the logging trap — the line rendered literally). All three caught live, all fixed before the seal. **Criterion 1 SEALED:** `compose logs` shows structured JSON from all three services (banner + the store-open JSON lines); the OTel console exporter prints metrics at flush — parsed brace-balanced out of `compose logs gateway` (`resource_metrics → scope_metrics → metrics → data_points`). <br>**Criterion 2 SEALED — the alert is a DEDUPED FINDING on the edge's health surface:** three broker kills → exactly ONE finding, `FND-TL-001`, dedup_key `transport:broker_down:bridge`, severity high, status advisory — kills #2/#3 DEDUPED (the findings sidecar holds exactly one row), visible via the edge's `/v1/findings`. The reading is settled and named: `/v1/health` is the canonical-log doc and does NOT track broker state — the criterion's "health surface" is the edge's surface, and the wiring proves it. The NBIRTH-lost seam surfaced during the drill (the sim's rebirth landed before the bridge's async SUBACK; nothing is retained): PRE-EXISTING T2 seam / m8's documented coin toss — CARRIED, not fixed at T6; the documented cure (emitter restart) was verified live. <br>**Criterion 3 — the recovery drill (`recovery.py`; CLI `m9-recover drill [--corrupt]`; exit 0/1):** phases feed → snapshot → disk_loss → restore → rebuild → resume → health_doc; every phase cites its evidence (shas, row counts); a failed phase NAMES ITSELF; disk_loss and restore gated on `snapshot_ok`; injectable runner/compose/poll/sleeper — the fake harness runs the ENTIRE drill (and the corrupt variant) without docker. **Happy path GREEN (drill-live-4, exit 0):** feed 1540→1554 (devices 4, no stall) → snapshot (dump 37,278,604 bytes, sha `1a5ac129…`; the self-check `verify_snapshot` certifies its own bytes BEFORE the drill trusts it; audit sidecar sha `6bc4c6e3…`) → disk_loss (volume `m9-twin_timescale-data` REMOVED, fresh store empty, snapshot survived) → restore (`grants_stripped: 26`, framing recorded, `rows_restored: 1554` == manifest, `counts_match_manifest: True`, TimescaleDB native) → rebuild (scratch `twin_drill_rebuild`, PASS against the fold oracle, dropped after; `rebuilt_from: the record (seeds + audit lane) — NOT the canonical log (named adaptation)`) → resume (1554→1561 refilled, gateway healthy before the sim restart) → health_doc (edge healthy, `canonical_untouched: True`). **Corrupt variant (drill-corrupt-1, exit 1):** `verify_snapshot` refuses BEFORE any framing/cp (a test pins that no framing call ran); the refusal cites BOTH shas + byte counts (same size, one byte flipped); the fallback — **"full replay from the log"** — is named AND actually ran (`fallback_ran: True`); rebuild PASSed from record; resume 0→7; the stack is left healthy. The Exit row restates the fallback string verbatim. <br>**Live-learned hardening, named (each caught by a drill run, each pinned by a test):** (1) **RESTORE FRAMING** — a fresh timescale server has no extension/chunk scaffolding; without framing, chunk COPYs die on their FIRST row ("could not find hypertable with id"). Restore now runs `create extension if not exists timescaledb` → `timescaledb_pre_restore()` → stream (`psql -f`, ON_ERROR_STOP=1) → `timescaledb_post_restore()` in a finally; a failed stream can't be overwritten by a framing error (separate `stream_error`/`framing_error` channels). (2) **ACL STRIP — four shapes, not one** — drill-live-3's restore died at stream line 5796: `role "twin_ro" does not exist` on an `ALTER DEFAULT PRIVILEGES … TO twin_ro;` line the old pattern missed (it matched bare GRANTs only — 25 of the dump's 26 references). The strip now covers `GRANT … TO role;` · `REVOKE … FROM role;` · `ALTER DEFAULT PRIVILEGES … TO role;` · `ALTER DEFAULT PRIVILEGES FOR ROLE role …` — COPY-block aware (in-COPY look-alikes are DATA, pinned in the fake dump); no trailing `$` (the subject shape continues after the role). Live strip: 26 (the 25 GRANTs + the ALTER DEFAULT that killed drill-live-3). An uncovered shape fails the restore LOUDLY and the named fallback runs — the filter is the known-failure set plus its symmetric cases, not a promise about pg_dump's vocabulary. The store re-asserts BOTH object grants AND default privileges when the knob is set, so an unstripped restore would refuse to converge. (3) **THE FREEZE IS CHECKED** — the sim stops before pg_dump and stays down through the whole surgery (the count proof is only TRUE while nothing else writes); the stop's returncode is now checked and pinned (a `sim_stop_fails` fake knob) — an unchecked load-bearing action is a silent hole in a drill that runs on evidence. (4) **Feed-lane cure:** on a stalled feed the drill restarts the sim ITSELF, re-polls, and cites `lane_stalled`/`sim_restarted`/`cure`; it fails only if the lane is still stalled after the cure (drill-live-4 never needed it). <br>**twin_ro honesty (named, not faked):** the drill never fabricates the role the deployment refused. After each drill the live cluster lacks `twin_ro` (volume wiped; the fallback's migrate runs without the knob) — re-converged via `compose run --rm migrate` (idempotent; creates the role + re-asserts grants), done after BOTH drills, and the final state re-proved: `twin_ro` SELECT passes (the lane's live count served), INSERT refused `permission denied for table readings`, rc=1. <br>**Two honest proofs, honestly split (the transcript names the split):** (a) dump path — pg_dump → framed restore → row counts match the manifest; (b) record path — `m9-migrate --fresh` vs the scratch DB → reconcile PASS. The rebuild is the m9-migrate-from-record adaptation (seeds + audit lane), named explicitly — the canonical log is NOT the ingestion lane (m8's discipline). **The drill re-proves T1's core claim end-to-end: the log is the truth; the store is the projection; the projection can die and be born again.** <br>**Canonical log:** sha `b828439a…7c1` pinned BEFORE the drill, re-verified identical AFTER every drill (hash-only) — untouched across the whole gate. <br>**Suites:** m9 pytest **280** green (`test_t6_recovery.py` 20 — the fake harness runs the entire drill + corrupt variant + every live-learned pin: strip unit (4 shapes, in-COPY look-alikes kept), framing order (ext<pre<stream<post), strip-when-absent, feed-cure success, feed-fails-after-cure, the freeze failure names itself, the corrupt variant runs no framing) · m8 oracle **171** green, UNMODIFIED (re-run at close) · m4 **181** green (T5's run; T6 touched no m4 surface). <br>**Carried, not hidden:** Grafana stays DEFERRED (D6) — the API seam is prepared, no compose service; the OTLP exporter seam stays the named swap; the NBIRTH-lost race stays m8's documented coin toss (the drill applies the cure, never rewrites the seam). <br>**Mechanically closed; signed off (Mike, 2027-01-02)** (the standing line; the evidence above is what the sign-off pass re-reads, never erases). |
| Exit — mechanical close | 2027-01-01 — mechanically closed; **signed off 2027-01-02 (Mike)** | **Clean clone → `.env` → up, zero manual steps:** T2 proved it from a full `down -v` wipe; T5's drill re-ran fresh (`down -v` → build → up; all six services healthy in 10 s) — the freshest re-run of T2's evidence; `run/dev.sh --compose` is the documented surface (preflight port check + healthy-wait). <br>**Full chain live, NBIRTH lands in P12, broker-kill green:** T2's SSE evidence (one `snapshot` frame first — no `type` key — then 24 reading deltas in 8 s; the surface serves the SPA shell through nginx; `/v1/health` 401 without a token, 200 with — the proxy path proven) + T5's pressure header onboarded via NBIRTH template hint into the discovered pool automatically (P12) + the broker-kill drill on the compose stack — T6 re-proved it as the DEDUPED finding: three kills → exactly ONE `FND-TL-001` (`transport:broker_down:bridge`), visible via the edge's `/v1/findings` (T2's "drill 1 of 2" note: the second shape is the stack's own drill, and T6's kill drill is it — green). <br>**The NEW device type, whole dynamic path, one drill (T5):** `SIM-PRESSURE-HEADER` — NBIRTH with the `pressure` hint → bound discovery, no hand-registration; the scripted human gesture `POST /v1/devices/placements` → **201**, edge-minted UUID, room `cut` derived by the fold (the point is the fact, the room is derived); the readout renders per template (gauge · bar badge; the declared absence — no range, no zones — degrades NAMED: band painting vacuous, nothing invented); the live reading serves from the store (`pressure 1.51` bar, fresh stamp). <br>**Proven WITHOUT Grafana:** the time-window lane answers history queries through the edge (T3: contractor raw window → 200, `"source": "hypertable"`, `truncated: true` — the +1 probe, live; bucket window → 200, `"source": "readings_1h"`, six buckets folding off the live caggs) + `twin_ro` refused on writes — RE-PROVEN at close: SELECT passes (the lane's live count served), INSERT → `ERROR: permission denied for table readings`, rc=1. **No Grafana container exists in this stack** — `compose ps` shows exactly six services; the datasource seam is ready for a later attach (D6). <br>**Recovery drill green:** store lost (volume removed) → restored → rebuilt from the record → reconciled against the fold oracle — drill-live-4 exit 0, all seven phases cited; the corrupt variant exits 1, refuses loudly, and names its fallback — **"full replay from the log"** (restated verbatim here, per this row's own discipline: the fallback is named, never guessed) — which ACTUALLY RAN. Canonical sha `b828439a…7c1` unchanged across BOTH drills and every gate (hash-only compare). <br>**m8 suites re-run green, UNMODIFIED:** 171 green at close — the wire contracts are byte-identical; the surface never knew the store changed. <br>**Retention dry-report clean; log bytes pinned throughout:** the dry report (run in the gateway container) — masked banner (`dsn_handle()`), three "would:" lines (chunk compression, compress-after-30-days, drop-after-90-days), "dry run — nothing changed"; the log class is forever, and the bytes-pin carried it: sha256 identical before/after EVERY gate close, every drill, and this final check. <br>**Every gate's criteria cited in the verification log with tool output:** the T1–T6 rows above. <br>**Suites at close:** m9 pytest **280** green · m8 oracle **171** green, unmodified · m4 **181** green (T5's run; no m4 surface touched since) · web **316** green on host (T5's run; no web surface touched at T6). <br>**Sign-off is NOT part of this run** — this row closes mechanically and says so; the checkboxes above stay UNCHECKED; the sign-off pass re-reads the evidence, never erases it. <br>**Carried, not hidden:** D1–D9 stay in §Deferred to Mike as questions (D9's recorded fix was EXECUTED at T6 — `_drop_store` deletes the cagg jobs first, retries the DROP 5×, proven green ×3). System-python pytest is broken by a user-level platformdirs shadow (4.11.7 over /usr/lib's 4.14.9) — an environment fact, not a repo fact; every gate ran through the project's `.venv`. Docker Hub + deb.debian.org unreachable — no new images pulled (PyPI reachable); the drill ran host-side code against the cached stack. Grafana deferred (D6) — API seam only.<br>**Mechanically closed; signed off (Mike, 2027-01-02)** (the standing line; the evidence above is what the sign-off pass re-reads, never erases). |
| Ask tool + Langfuse (post-Exit) | 2027-01-02 — mechanically closed; **signed off 2027-01-02 (Mike)** | **The tool (`ask_tool.py` — new, UNgated):** a hand-rolled stdio MCP server (JSON-RPC 2.0, protocol `2024-11-05`, stdlib only — m1's `mcp_server.py` pattern) exposing ONE tool `grounded_ask(question)`. It owns the WHOLE grounded ask (Q1, locked): the twin's events/findings/kpis reads → `build_grounding` → one `llm_answer` → citation validation, answering in the SAME payload shape the gateway always returned (`answer, citations, unknown_citations, ungrounded, model, grounded_on{events,findings}`). The client (`AskToolClient`) spawns it as a subprocess and NEVER raises — a transport/protocol failure maps to the same `(502, bad gateway)` the ask already answered with, so a dead tool degrades to a named 502, never a crash.<br>**The contract is preserved, not re-invented:** 502-never-guess (an events grounding failure is a 502, never a guessed answer), citation validation, `ASK_MAX_QUESTION=2000`, every `AskError` detail string — test-pinned (test_o5) and unchanged; the pure functions STAY in `gateway.py` (the tests pin them there) and the tool imports them, so the logic has one home and the boundary one owner. **The gateway stays stdlib-only:** `_answer_ask` now does one thing — hand the ask to the injected tool; **no tool injected is a named 503** ("the grounded ask is not wired"), never a silent 404. The AST gate (`test_r1.py`, scans gateway.py + consumer.py) stays green — `ask_tool.py` is outside its scope, the sanctioned way to carry the subprocess/JSON-RPC machinery. The tool is injected from `stack.py` (the injection seam), never imported into `gateway.py`; `_twin_json` is deleted from the gateway.<br>**The Langfuse mirror (Q2, Option A(b) — stdlib OTLP-JSON, NO image change, no new dependency):** one ask = one trace — a root `grounded_ask` span + three children (`grounding`, `model_call` a GENERATION carrying the prompt+answer, `citation_validation`); the wire shape Langfuse's ingestion accepts (KeyValue-LIST attributes, hex ids, decimal-string nanos — verified against its server tests), POSTed with Basic auth from the `LANGFUSE_*` keys. **Fail-soft by construction:** single POSTs on daemon threads, the first failure named to stderr then quiet — proven live (tracer OFF and tracer-ON-at-a-dead-port answer three asks identically, exactly ONE named stderr warning, contract wording intact). **Keys ride ONLY in the Authorization header; no credential ever lands in a trace attribute/span/metadata** (the landed metadata names `status, model, citations, ungrounded, unknown_citations, grounded_on.*` and nothing secret).<br>**One gotcha, learned against the Langfuse source and pinned in code:** under v4's `events_only` write mode every span is persisted as one events row whose `input`/`output` come ONLY from `langfuse.observation.input/output`, and the UI reads a trace's I/O off its ROOT row — the canonical `langfuse.trace.*` pair is consumed but never populates that record here. The root span therefore carries BOTH families (trace.* name/metadata + observation.* I/O); sending one blanks the UI. `events_core` keeps a ~200-char preview; `events_full` holds the full text the detail view reads.<br>**Proven end-to-end, mechanically:** `POST /v1/ask` → **HTTP 200** (8.8 s; 10 citations, 0 unknown, `ungrounded=false`, `grounded_on` events=263 · findings=1). The trace lands in Langfuse — verified in ClickHouse `events_core`/`events_full` (the `events_only` deployment DISABLES `GET /api/public/traces`, so the REST read-back is NOT the proof; the rows are): trace `a0b5696f…` with 4 spans — root `grounded_ask` (SPAN, input=question, output=answer), `grounding` (SPAN), `model_call` (GENERATION, `provided_model_name=qwen4-35b-a3b-balanced`, input = the messages array, output = the answer), `citation_validation` (SPAN); metadata `status=200`, model, citations=10. Root I/O 56/202 in `events_core`, 56/2241 in `events_full`; `model_call` input 5805 in `events_full`.<br>**Suites + gates:** m9 pytest **284 green / 0 failed / rc=0** (re-run after every edit — the final run above); the m6 AST gate green (gateway.py + consumer.py stdlib-only); the m8 wire suite untouched. <br>**Carried, not hidden:** the tool ships in the gateway image via the package COPY (no dependency added — the mirror is pure `urllib`); `TWIN_LLM_MODEL` unset in compose → the gateway falls back to `LLM_MODEL_DEFAULT` (intentional); the Langfuse keys live in `.env` (gitignored; inert placeholders in `.env.example`), never echoed. **Deferred to Mike (D10):** the visual eyeball of the trace in the Langfuse web UI.<br>**Mechanically closed; signed off (Mike, 2027-01-02)** (the standing line; the evidence above is what the sign-off pass re-reads, never erases). |
| Stack usability — login path (post-Exit) | 2027-01-02 — **closed — fixed + proven** | Mike hit `no roster user 'dev'` logging into the UI — correctly: the seed roster is empty ON PURPOSE ("names are the operator's, not ours") and the `dev` bootstrap belongs to m8's HOST-shape dev.sh, not this container stack. The first name came through the write:users lane — `POST /v1/users` (add `dev`/engineer/ops, base_version 1) → **201** (version 2; the password landed ONLY in the credentials sidecar as a scrypt hash, never in the audit lane), then `POST /v1/auth/login` → **200** + session token. **Stack-state fact:** the audit lane now carries one user record (`dev`, the loopback placeholder password) — a deliberate, reversible (remove-action) seed so the surface is usable; the UI's users menu (P13) takes over from there. **Wire-shape gotcha, learned the hard way:** the bearer is the TOKEN alone — `subject:token` is the env-list shape, not the wire shape (the healthcheck probe proves it: `Bearer {pair[1]}`). Found-and-fixed alongside: `run/dev.sh` hardcoded the port list — the preflight checked 8800 (Langfuse's port) while the surface lives on 8802 per `.env`, so the next `dev.sh` would have refused the stack over its own neighbour's bind; preflight + up-banner now read the SAME `.env` knobs compose interpolates (`env_port`), and the usage comment's `--fresh` (a flag that never existed) now names `down -v`. The README's "How to run" was rewritten to the container stack's truth (the m8-shaped section it replaced described twin :8799 / Vite :5173 / twin.db / M8_DEV_PASSWORD — none of which m9 runs). <br>**Test substrate, same sweep:** the gate's 109 store tests had silently skipped — `m9-test-pg` (the 5433 test store) had died with a host restart, `restart=no`, hand-rolled and unreproducible. Restored, `--restart unless-stopped` pinned, and the exact `docker run` reconstruction now lives in compose.yaml's timescale ports comment; the skip message itself pointed at the WRONG container (compose's timescale is 5436, the operator handle — not the 5433 test substrate) and now points at that comment. Gate re-run after all of it: **284 passed / 0 skipped / rc=0**. <br>**Ask 502 after the host went down — relay, not code (post-Exit):** Mike's UI ask → HTTP 502, trace `6abdbea7…` shows `grounding` clean and `model_call` (GENERATION) refusing at `host.docker.internal:18600`. Root cause: the host went down ~16:34 (strata processes all start 16:34/16:35; `m9-test-pg` died the same minute — one event, two victims) and the relay's socat — a nohup'd child with NO restart policy — did not come back; strata-bridge itself was healthy (HTTP 200 on loopback). Recovery is the sanctioned idempotent script, `bash deploy/twin-relay.sh` — bridge back up, in-container probe HTTP 200, re-ask **proven end-to-end: HTTP 200 in 11.9 s, 11 citations, grounded_on {events: 263, findings: 1}**, trace `af67900a…` landing the full 4-span tree with zero status messages. Standing recovery path if this recurs: re-run `run/dev.sh` (it re-arms the bridge on every `up`) or the relay script by hand. <br>**Sim lane wired — the UI's Live→Sim toggle was honest, the edge was refusing (post-Exit, same session):** the toggle → "Starting up…" → `Replay stale — log unreadable` because the floor's poll got 503 × 3 from `/v1/events?lane=sim` — compose's NAMED omission of `--sim-root` (m5 artifacts gitignored) meant the O6 lane could never answer on the container stack, while m8's host-shape dev.sh always passed it. Wired without breaking the clean-clone contract: a **read-only mount** of the m5 root (`../../milestone-5-app:/opt/sim-root:ro`) + `--sim-root /opt/sim-root`. `scan_sim_scenarios` degrades on a missing `sim-run/` (empty list, never a crash), so a clean clone still answers the lane's 503 BY NAME — the documented behavior, now via a present-but-empty mount instead of an absent flag. `read:sim` needed no policy change: it rides the existing `read` prefix grant (gateway.py's O6 comment names it; contractor's narrow allow list stays out). Proven: gateway healthy in 3 s, `/v1/sim` → 200 with the scenario index (**three whatif runs** — bottleneck, demand_spike, machine_down — ride the artifacts), `/v1/events?lane=sim` → 200 (200 events, truncated-flag honest), physical lane still 200. |
| Sign-off (Mike) — whole milestone | 2027-01-02 — **signed off** | Mike walked the Exit evidence — the live stack, his own shots, the trace in Langfuse — and signs the milestone: T1–T6, Exit, and the post-Exit rows (Ask tool + Langfuse, stack usability). Every row above was re-read and none erased; the Closed column's "sign-off deferred" became "signed off", and nothing else moved. **Discharged at sign-off:** D1 (this row + the root README's m9 row — his keystroke, given 2027-01-02 by delegation: "commit everything and sign off the milestone"), D2 (the shot set is complete — the grounded-ask pair, answered + never-guess refusal, joined the six in the README's "Shots from the run"), D6 (Grafana attached + the datasource slot fixed), D10 (the trace eyeballed in the UI). **Carried, not answered:** D3 (invoice/bill source), D4 (ack-triggers-mitigation), D5 (broker certificates), D7 (retention numbers before `--apply`), D8 (Timescale image re-pin once Docker Hub recovers — the self-build stands until then). Sign-off closes the milestone; it does not answer the named seams. |
| First-user signup (post-sign-off) | 2027-01-02 — **closed — built + proven** | Mike's four rulings, one feature across m6 + m7 + m9: **(0)** the roster-empty check and the creation are ONE atomic step under `_WRITE_LOCK` (roster-fetch → decide → record landing → store mirror, one hold); **(1)** the first user is the reserved **Full** rung (`full`, mapped in roles.ts's ROLES/ROLE_RUNG), bound to `ops` — the only subject policies.json carries read + all four writes; a binding to a subject the policy file does not carry is a ghost (grants nothing, forever) and is refused 503 BY NAME rather than created; **(2)** signup answers **201 with the landed record and NO token** — the bounce to login is real, the new name proves its own credential there; the record mirrors the user-write `add` shape (actor IS the new name, `origin: "ui"`, honest version arithmetic under the lock — fresh volume → base 1 / version 2); **(3)** the door opens ONCE — a non-empty roster answers **403 naming itself** ("signup is closed…"), permanent and retry-proof (the lockout rule's own 403-vs-409 lesson), BEFORE body validation so a malformed ask can't invite a retry that can never land. **The surfaces:** the sign-in card shows the signup entry to EVERY visitor (no pre-auth roster endpoint was built — a fresh stack is not distinguishable by probing, only by asking); the closed door renders the edge's 403 detail VERBATIM. The lockout guard extends to protect the configure rung or above (`PROTECTED_LEVELS = {engineer, full}` — a Full first user could otherwise delete themselves and strand the UI). The signup log row carries the new username (the accountability the login row gives the caller); the password rides neither payload nor log — it lands ONLY in the credentials sidecar as a scrypt hash. The gateway stays stdlib-only (m6's AST gate green); Langfuse untouched. **Gates:** m9 pytest **298 passed** (284 baseline + 14 new — the sanctioned post-sign-off move: 9 decide()-level + 2 socket tests incl. TWO RACING SIGNUPS → exactly one 201/one 403, plus the family-503 loop and lockout pins) · m6 **175** green · m8 oracle **171** green, unmodified · web **319** green (3 signup transport tests: the 201 path stores NO session, the closed 403 verbatim, malformed 201 named) + tsc clean. **Proven live on a throwaway fresh-volume stack** (`-p m9-signup`, ports remapped, torn down after): signup → 201 (full/ops, no token), login → 200 (level `full`), second signup → 403 verbatim; the sidecar holds the scrypt hash, zero plaintext in lane/store/log; the built web bundle carries all five signup strings + the Full rung label. Docs: the m9 README's first-user section rewritten (signup first, write:users after), the root README's Run-it updated. The sign-off record above is UNTOUCHED — this row rides beneath it. |

## Next

1. **T1 closed (2027-01-01)** — the store swap is the substrate
   everything else rides; `m9-migrate` reconciles clean and the wire
   suite is green on PG (the verification log's T1 row is the evidence).
2. **T2 next** — the hardened wire is a security PREREQUISITE for
   T5; the order is not negotiable mid-run. (The compose image pin
   follows D8's answer — build the seam, name the question.)
3. T3 → T4 → T5 → T6 in order; T4 (registry) may interleave with T3's
   chart work (the vibration zones need the registry), but the Exit
   sequence above is fixed.
4. The run ends at the mechanical Exit close. §Deferred to Mike is
   handed over as a list of questions, not a request for answers
   mid-run.

*Sources: Mike's direction 2027-01-01 (TSDB swap + image, compose,
Grafana-attached-by-ruling, dynamic onboarding, unattended protocol) ·
`milestone-8-app/MISSION.md` (the baseline gates + conventions) ·
`ROADMAP.md` §2–3 (stages 2–5, the Ditto/Sparkplug decision) · m3
`retention.py` (the policy) · m6 `recovery.py`/`observability.py`/
`deploy/` (the drill shape, the seams, the compose discipline).*
