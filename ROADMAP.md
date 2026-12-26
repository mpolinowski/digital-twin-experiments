# ROADMAP — From Hello Worlds → PoC → Production Ready

> **Status 2026-12-26:** Stages 0–1 are closed and verified. This document evaluates
> the Review-generated roadmap in `~/Downloads/DigiTwin/ROADMAP.md`, maps it onto
> what this repo contains, names the gaps in both, and records the
> **Ditto / Sparkplug decision** for the MQTT ingestion path (INSTAR cameras).
>
> Every claim below is anchored to a file, a test suite, or a commit. Where the
> Review roadmap and the literature disagree with this repo's reality, the repo
> wins — this roadmap is meant to be built, not admired.

---

## 0. Where we are

| Stage | Artifacts | What's proven | Evidence |
| :-- | :-- | :-- | :-- |
| **0 — Hello worlds** | `rerun-hello-world`, `blender-hello-world`, `erp-hello-world`, `babylonjs-hello-world` | One canonical event log + replay; Blender→Rerun mesh bridge; 12-step order-to-cash cycle as events; Babylon.js port of the same backend | Per-leg `run/events.jsonl`, MISSION.md gate logs, commits `69f167a`→`5473b95`→`ea0d96d`→`8f1e5d5`→`104e659` |
| **1 — PoC** | `milestone-1-app` (M1–M4), `milestone-2-app` (N1–N4) | Event-sourced twin: lineage, count reconciliation, quality gates, read-only watchdog, MCP tool surface, findings sidecar (anomaly/ask/advise), Babylon.js 2D shadow app over the same log | **75/75** pytest (m1), **76/76** pytest + **43/43** node (m2), **18/18** node (b2hw); hardening `a733edb` closed every High/Medium in `milestone-2-app/REVIEW.md`; docs sync `d69eb7b` |

The twin's identity is fixed and source-grounded: a **process twin / digital shadow**
on Kritzinger's ladder — automated physical-to-virtual, **no virtual-to-physical
actuation**. Read-only is a design stance, not a limitation. The canonical JSONL log
is the single source of truth; the SQL projection and every viewer are derived and
rebuildable by replay.

---

## 1. Evaluation of the Review roadmap

Review proposed four milestones: **M1 Reliable digital shadow → M2 Operational
digital twin → M3 Simulation and prediction → M4 Production deployment.**

### What it gets right

- **The sequence is correct.** Reliability before operations, operations before
  prediction, deployment last. That matches the literature (Kritzinger's
  digital-shadow→twin ladder; the CPS-roles review's staging) and matches our own
  hello-world→PoC history.
- **M1-first is the right call.** Our watchdog, torn-tail quarantine, and
  emit/commit reconciliation (hardening `a733edb`) proved that *reliability seams
  are where PoCs die*. Review is pointing at the same wound we already bled on.
- **The deliverables are testable.** "A reliable representation of the factory's
  current and historical state" can be falsified by a chaos test. Good.

### What it misses (gaps in Review's plan)

1. **No ingestion standard is named.** "Standardize incoming messages" with no
   topic schema, no naming convention, no payload contract is a wish, not a step.
   This is what Sparkplug B fills (see §3).
2. **No device-lifecycle story.** Reconnect handling without birth/death semantics
   means the twin can't distinguish "device offline" from "network partition" from
   "message dropped". MQTT Last-Will + Sparkplug NBIRTH/NDEATH solve this for free.
3. **No separation of simulated vs. physical data.** M3 drops a discrete-event
   simulator into a system whose whole value is that the canonical log is
   *evidence*. Simulated events must never enter the physical log untagged, or
   every anomaly detector and every audit trail becomes fiction.
4. **No retention/compaction story.** An append-only event log grows forever.
   Historical measurements (M1) and backup/recovery (M4) are mentioned but
   compaction, snapshotting, and tiering are not.
5. **No schema/model versioning mechanics.** M4 says "versioning for machine models
   and twin schemas" but not how old logs replay under new schemas. Our
   `validateLayout` freeze badge (hardening) is the seed; migrations need a home.
6. **Security is one line.** "Authentication and role-based access" with no policy
   model. Ditto's policy-as-data pattern (§3) is the design reference.
7. **No operator workflow.** Alarms and findings exist, but who sees them, in
   what UI, with what escalation path? The findings sidecar + ADVISORY pattern is
   our seed; production needs an answer.

### What's already done (don't rebuild it)

| Review item | Already in the repo | Where |
| :-- | :-- | :-- |
| Canonical model (partial) | Entity model + parentage + layout-as-data | `milestone-1-app/src`, `milestone-2-app/src/layout*` |
| Timestamps + sequence numbers | `at` (tz-aware) + monotonic `event_id` per log | canonical log schema, `schema.sql` |
| Missing-data handling (detection) | Watchdog: torn tail, desync, collision-free IDs | `watchdog.py`, hardening `a733edb` |
| Historical persistence | Canonical log + SQL projection, replay-rebuildable | both apps |
| Machine-state sync with 3D | Event-derived motion in both viewers | m1 Floor/ERP tabs, m2 Babylon.js |
| Event-driven transitions | 12-step cycle as events, gates, reconciliation | m1 process/events |
| API independent of visualization client | MCP tool surface, client-agnostic | m1 MCP server |
| Alarms (partial) | Findings sidecar: anomaly, grounded ask, ADVISORY | m1/m2 AI layer |

So Review's M1 and M2 are roughly **60% proven**; the remaining 40% is real work
(§2 below). His M3 and M4 are ~0% — genuinely new.

---

## 2. The stage map (what we'll build)

Renumbered: stages 0–1 are history; stages 2–5 are the road.

### Stage 2 — Reliable digital shadow *(Review M1, minus what's done)*

Goal: **the twin never lies about what it doesn't know.**

- **2.1 Formal asset model.** Today: entities + parentage. Need: a declared
  registry — entity types, static attributes vs. dynamic telemetry, hierarchy
  constraints, versioning key. This is the schema everything else keys off.
- **2.2 Ingestion wire schema (Sparkplug-style, §3).** A thin MQTT adapter that
  subscribes to broker topics (INSTAR cameras already publish there), maps them to
  canonical events via a *declarative* mapping table, and assigns per-source
  sequence numbers. Gap events (`source_gap`) recorded explicitly — never silent.
- **2.3 Reconnect with backoff + gap recording.** Adapter-level retry/backoff;
  device lifecycle (birth/death → `source_online`/`source_offline` events) so the
  watchdog can tell "camera offline" from "broker down" from "torn tail".
- **2.4 Communication health in the viewer.** A derived health doc (last-seen,
  birth/death state, gap count per source) rendered as a Babylon.js panel — a
  pure function of (events, t), same discipline as the existing DOM panels.
- **2.5 Retention policy.** Per-event-class retention, log compaction + snapshot
  boundaries, documented recovery drill (replay *is* our recovery mechanism —
  rehearse it on a real snapshot).

**Exit test:** kill the broker mid-shift, restart it, and the twin shows exactly
which sources gapped, for how long, and replays clean afterwards.

### Stage 3 — Operational digital twin *(Review M2)*

Goal: **one twin, many consumers.**

- **3.1 Asset hierarchy.** Formal ISA-95-shaped levels (enterprise → site → area →
  work-center → machine) as data, not code; every event resolves to a hierarchy
  path. (NIST AMS 300-1's functional models are the reference — digest pending.)
- **3.2 Machine state machines.** Transitions as events with guards; no drift
  between "what the machine did" and "what the twin thinks".
- **3.3 Alarms + KPI service.** OEE, cycle time, WIP age, gate pass rates —
  derived, read-only, beside the log like the findings sidecar.
- **3.4 API hardening.** Versioned MCP/HTTP surface; authn (token at the edge)
  and RBAC **as policy-as-data** (Ditto pattern, §3) — not hardcoded in handlers.
- **3.5 Containers.** Backend + viewer + broker containerized; config separated
  from code; one-command dev stack.

**Exit test:** a second consumer (CLI, dashboard, or agent) consumes the same API
without touching app internals, and an unauthorized caller gets denied by policy.

### Stage 4 — Simulation and prediction *(Review M3)*

Goal: **investigate what might happen — without contaminating what did.**

- **4.1 DES engine, separate log.** Simulated events go to `sim/events.jsonl`
  with `source: "sim"` and their own event-id space. The physical log is sacred.
- **4.2 What-if = forward simulation.** Extend the seeded scenario factory
  (`scenarios.py`) from injection-tests into full-run simulation: same backend,
  different source.
- **4.3 Plan-vs-actual deviation.** Compare simulated schedule against actual
  events; the anomaly layer already does dwell/drift — add expected-vs-actual.
- **4.4 Predictive maintenance, rules first.** Dwell anomalies, ts-regression,
  count drift are the seed. ML later — and only after failure history exists,
  which we don't have yet. Pretending otherwise is how PoCs get laughed at.

**Exit test:** a simulated bottleneck scenario reproduces in the viewer, the
detectors flag it in the sim log, and the physical log is byte-identical
afterwards.

### Stage 5 — Production deployment *(Review M4)*

Goal: **boring, observable, recoverable.**

- **5.1** Containers + orchestration (from 3.5, hardened).
- **5.2** Authn/RBAC at the gateway (policy-as-data, from 3.4).
- **5.3** Observability: structured logs, metrics, traces (OpenTelemetry), alerting
  on the health doc from 2.4.
- **5.4** Chaos suite: network partitions, broker restarts, torn tails, clock skew
  — extend the watchdog test corpus (collision-free ID derivation is the seed).
- **5.5** Backup/recovery/retention: snapshot cadence, replay drills, retention
  enforcement (from 2.5).
- **5.6** Schema + model versioning: event-schema version tag, migration tests,
  old logs replay under new schemas (freeze badge generalized).

**Exit test:** restore from snapshot after a simulated disk loss, replay clean,
and the health doc shows the recovery.

---

## 3. Decision: Eclipse Ditto and Sparkplug

Scanned: `ditto-main.zip` (Eclipse Ditto main, 2026-12-22), `ditto-clients-main`,
`ditto-examples-main`, `sparkplug-master` (= Eclipse Tahu: Sparkplug spec + client
libraries + TCK), all in `~/Downloads/DigiTwin/Eclipse/`. Facts below re-verified
against the extracted source trees on 2026-12-26 (compose topology, per-service
database confs, Tahu normative statements).

### What they are (facts, not marketing)

- **Eclipse Ditto** — EPL-2.0 "digital twin platform": a **Pekko cluster of five
  services** (things, policies, gateway, connectivity, thingsearch), each
  persisting to **its own MongoDB database** (one shared server in the shipped
  compose), MQTT/AMQP/Kafka/HTTP connectivity with payload mapping, RQL search,
  policy enforcement, WebSocket/SSE streaming. Shipped docker-compose is 11 KB.
  It is a *platform*: thing registry + access control + protocol bridges +
  search, with twin state living in MongoDB.
- **Sparkplug (Tahu)** — **a specification, not a framework**: a stateful MQTT
  profile. Sparkplug B v3.0.0 defines the topic namespace
  `spBv1.0/{GroupID}/{Verb}/{EdgeNodeID}[/{DeviceID}]` (verb ∈ NBIRTH/DBIRTH/
  NDEATH/DDEATH/NDATA/DDATA/NCMD/DCMD); device **metrics ride in a
  Google-protobuf payload, not in the topic**; required **NBIRTH/NDEATH**
  lifecycle messages registered as the MQTT Last-Will (carrying a `bdSeq`
  sequence number), plus metric metadata and metric aliases for bandwidth. Its
  whole purpose: a receiver always knows whether device data is **current and
  valid**. Eclipse Tahu is the reference implementation (clients in several
  languages; spec + TCK in the same repo). Topic/payload facts verified against
  `docs/normative_statements.md` in the extracted sources.

### Our reality

- The canonical JSONL log **is** our twin-state store, and it's event-sourced,
  tested (151 backend tests green), and replay-recoverable. Ditto's MongoDB thing
  state would be a **second source of truth** beside it — split-brain by design.
- The INSTAR cameras **already speak MQTT** (state, snapshots, health via the
  `instar_camera` MCP server; `OBSERVED`/`KNOWN_BUT_STALE` confidence model).
  Transport is solved; what's missing is *discipline* (naming, lifecycle,
  sequencing) — exactly Sparkplug's job.
- Scale: one site, a handful of sources. A five-service JVM cluster + per-service
  databases is operational weight we'd be carrying for features we don't need yet.
- Cho & Noh 2024 (`Machines 12:759`) measured plain MQTT edge→server at **12.4 ms
  average** (9–33 ms range) carrying a real factory twin. Transport was never the
  bottleneck; state management is.

### The decision

**Sparkplug B: ADOPT — as a guideline, not a runtime.**
The thin MQTT adapter (stage 2.2) implements Sparkplug *discipline*:
Sparkplug-shaped topic namespace for twin-internal sources, birth/death →
`source_online`/`source_offline` events, per-source sequence numbers, gap events
on reconnect. Cameras keep their native INSTAR topics; the adapter maps them
declaratively. If real edge devices (Pi + sensors) join later, they speak actual
Sparkplug B via Tahu clients and the adapter already understands the lifecycle.
Cost: a naming convention + ~100 lines of adapter logic. Benefit: Review-M1's
"standardize messages" *and* "communication health" *and* "reconnect handling"
in one mechanism.

**Eclipse Ditto: DO NOT RUN. Steal the concepts.**
Reasons: (1) split-brain — two sources of truth; (2) operational weight unjustified
at one-site scale; (3) our log + SQL projection + MCP surface already provide
twin state, search, and streaming. What we take from Ditto as *design references*:

| Ditto concept | Where it lands in our roadmap |
| :-- | :-- |
| Policy-as-data RBAC (per-thing, per-subject, allow/deny) | Stage 3.4 / 5.2 — authorization as data, not code |
| Declarative payload mapping (topic → thing) | Stage 2.2 — the adapter's mapping table |
| Gateway auth pattern (JWT/OIDC at the edge, stateless) | Stage 5.2 — auth terminates at the edge, not in handlers |
| Twin state vs. telemetry split (attributes/features) | Stage 2.1 — static attributes vs. dynamic telemetry in the asset model |
| Search as a derived read side (CQRS/thingsearch) | Already done — SQL projection *is* our thingsearch |

**Revisit Ditto when:** ≥2 sites, ≥50 devices, external-partner access, per-device
ACL audit requirements, or OPC UA/WoT federation becomes a hard requirement. Until
then it's a catalog to read, not a cluster to run.

---

## 4. Skill gaps (what `creating-a-digital-twin` must learn)

Checked the skill against stages 2–5. Already covered: twin identity & Kritzinger
ladder, event-sourced store-of-record, read-only projection, viewer patterns
(Rerun + Babylon.js), AI-layer recipes, source library (now growing — 13 new PDFs
added 2026-12-26, digest landing in `references/source-library.md`).

**Gaps this roadmap exposes (to be written into the skill):**

1. **Ingestion standards** — Sparkplug B naming/lifecycle, MQTT adapter patterns,
   gap events, declarative topic→event mapping (new reference).
2. **Asset hierarchy modeling** — ISA-95 levels as data; NIST AMS 300-1 functional
   models; submodel references (new reference).
3. **Simulation separation** — sim vs. physical log discipline; what-if as forward
   simulation (extend existing AI-layer reference).
4. **Retention & versioning** — log compaction, snapshot/replay drills, schema
   version tags, migration tests (new reference).
5. **Observability & chaos** — health docs, OpenTelemetry seams, chaos-test corpus
   patterns from the watchdog hardening (new reference).
6. **Operator workflow** — findings → escalation → human approval path as a product,
   not a sidecar (extend AI-layer reference).

---

## 5. Next actions (ordered, small, testable)

1. **MQTT adapter skeleton** (stage 2.2): subscribe → declarative map → canonical
   events + gap/health events; Sparkplug-shaped topics for twin-internal sources.
   New leg (`milestone-3-app`?) or extend m2 — decide when scaffolding.
2. **Formal asset model** (2.1): registry schema + version key; migrate existing
   entities into it without breaking replay.
3. **Health panel** (2.4): derived health doc → Babylon.js panel.
4. **Chaos test #1** (2 exit test): broker kill/restart mid-shift.
5. Fold the 13 new DigiTwin papers into the skill (source library + the six gap
   references above).

*Written 2026-12-26 against commits `d69eb7b` (HEAD) and the Eclipse scan of
2026-12-26. Supersedes nothing; evaluates `~/Downloads/DigiTwin/ROADMAP.md`.*
