# MISSION — milestone-8-app · "Production Readiness"

> **Source of truth for the build.** Consolidates the **Milestone 8 pickup
> brief** inside `milestone-7-app/MISSION.md` (written 2026-12-30 for the
> next session) plus every Mike ruling recorded there, into phases, gates, and
> exit. This is the leg that takes the stack out of PoC shape: **SQLite +
> MQTT/Sparkplug + login travel together** (Mike's cluster), with the KPI
> fulfillment fold and the bundle split as independent picks.
>
> Every gate is verified against explicit criteria with tool output or
> Mike's sign-off before it closes. **Never self-certify.**
>
> **Status (2026-12-31):** **build started on Mike's word** — he
> overrode the Exit-first recommendation (the Exit evidence rides the
> m7 tree's own artifacts and stays intact; the m8 stack is additive).
> Rulings recorded before the first line of code: **T4 = (a)** — the
> windowed throughput chart rides WITH the fulfillment fold; **T3 scope
> addition (Mike-approved)** — full user management with included
> permissions replaces the viewer/operator/engineer toggle: users added
> through the UI, the Engineer user protected against lockout (beyond
> the brief's session layer; recorded in the verification log). Gates
> close in cluster order T1 → T2 → T3; T4 independent; T5 rides.
> The scaffold: `pyproject.toml` (uv, py ≥ 3.14, `paho-mqtt>=2,<3` for
> the T2 lane; sqlite3 is stdlib) + `.env.example` (placeholders only) +
> `src/milestone_8_app/` + gitignored `run/` artifacts.

---

## Mission

Make the twin **production-shaped** — without breaking a single contract
m7 shipped. Three things change underneath the surface:

1. **The live store becomes SQL.** All data that comes in — sensor
   telemetry, display names, placements, users — is held in SQLite. The
   canonical log stays the immutable record; SQL is the live store and
   write surface, never a replacement (Mike, 2026-12-30: the import step
   toward the production app).
2. **The stack ingests from a real broker.** A Paho MQTT client in the
   gateway connects under the Sparkplug convention; the sim client
   publishes sensor lifecycle (NBIRTH/NDEATH/NDATA); the UI still never
   touches the broker — it keeps consuming `/v1/`, fed by an event stream
   over the SQL-backed state.
3. **Every decision lands against a person.** A real session replaces the
   role switcher; the audit lane's actor becomes the username (bound
   gateway subject behind it). Mike's framing: *leaving the PoC state,
   every decision is logged against a username — accountability at the
   edge.*

**Naming guard (inherited):** the plant is never named — only *"Food
Processing Plant."*

**Stance shift (named, not silent):** m7's rule *"the app adds no backend
capability"* was the rule for the **surface** app. m8 IS the backend leg —
that rule is retired for this milestone. The replacement rule: **every new
capability is a named, Mike-approved scope change**, lands behind the
gateway (the stack's only public surface), and follows the mirror
discipline (m6 mirrors m4; the r1 drift test pins ROUTES ↔ ACTION_MAP
parity). *"Every surface consumes `/v1/`"* holds — unchanged, absolute.

---

## At a glance — where each brief item lands

| Brief item (m7 MISSION) | Disposition here |
| :-- | :-- |
| 1. SQLite single source of truth | **Gate T1** — direction approved |
| 2. MQTT / Sparkplug lane | **Gate T2** — direction approved; rides T1 |
| 3. Login + username accountability | **Gate T3** — rides the cluster |
| 4. KPI: material fulfillment + windowed throughput | **Gate T4** — metric picked by Mike; independent |
| 5. File-driven floor plans | **Named, not built** — own milestone, later |
| 6. Ack-triggers-mitigation | **Open scope decision — Mike's call** (named) |
| 7. Per-placement icons | **Named, not built** — small UI gap, when Mike wants |
| 8. Simulator retest | **Mike's — immediate**, not a build gate |
| 9. Cursor-based history seed | **Conditional** — build when `historyTruncated` first lights |
| 10. Babylon bundle split | **Gate T5** — standing suggestion, rides infrastructure touches |

---

## Where m7 left things (the baseline)

**Landed and verified (all in `milestone-7-app/MISSION.md`'s verification
log):** O1–O7 built — the operator surface (shell, floor, pop-ups P1/P2/
P5/P7/P8/P9, cited insights, named sim lanes, the O7 device surfaces P10–
P13), the decisions write path (audit lane; canonical log sha256-identical
after), datatype inference at discovery, the display-name override lane,
the live feed (`m4-live` emitter + `--live-log`, deterministic
NOMINAL/DRIFT/RECOVERY cycle), the fresh-boot history seed (`af4f0bb`),
the gateway write lock + sidecar stat-cache (Scotty's review, re-verified
with teeth), `max_tokens` 4096, the placeholder logo, `.env.example`.
Suites green at baseline — the runners are the source of truth; exact
counts are never pinned in docs (REPORT 🧼1's lesson).

**Still Mike's from m7 (none discharged by m8 work):**

1. Sign-offs — O1–O7 + live-feed + roll-in rows.
2. The Exit walkthrough (staging picked 2026-12-30: ack a live-feed
   violation — bell → P9 → ack → one audit row) + the root README row.
3. The simulator retest (brief item 8 — he hit issues 2026-12-30).
4. The windowed-throughput ruling — (a) build with the fulfillment fold,
   or (c) defer (T4 carries it; confirm).
5. The 10 untracked O7 PNGs (standing call: updated when the UI is final).
6. The **m8 sequencing nod** — Exit-first recommended.

---

## Relation to prior milestones (inherit, don't rebuild)

| From | What this app inherits |
| :-- | :-- |
| **m1** (M1–M4) | **The SQL projection pattern, already proven**: `store.py`'s `Store` — canonical jsonl + a deterministic, replay-rebuildable SQL projection keyed by `event_id`, torn-tail quarantine, row reconciliation. `schema.sql` already carries 15 tables (orders · invoices · deliveries · entities · telemetry · findings · emergency_stock · payments · meta …). T1 **lifts this pattern into the live store** — it does not invent from zero |
| **m3** (L1–L5) | **The Sparkplug lifecycle discipline, already proven**: `source_online`/`source_offline`/`source_gap` records, fail-closed rebirth, gaps named with their window and **never backfilled**, declarative `mapping.json` routing. T2 lifts this discipline to the gateway — the broker lane is the same ear, one layer up |
| **m4** (C1–C5) | The folds (KPI per-order contract · alarms · devices · energy), the `/v1/` routes, `iter_jsonl` torn-tail discipline, the NBIRTH emitter — whose `emit_birth` docstring **already names** `nbirth/<device>/<metric>` as a placeholder for real `spBv1.0/...` topics, with consumers binding by metric NAME: the convention swap T2 ships touches the fold's input, never its logic |
| **m5** (S1–S4) | The sim lane + `Recommendation` shape — the sim MQTT client is one more emitter on the same lane-honest discipline; if ack-triggers-mitigation is ever approved, the execution seam rides this shape (named, not built) |
| **m6** (R1–R5) | **The gateway — the stack's only public surface**: `WRITE_PATHS`, `DECISION_MATRIX`, `_WRITE_LOCK`, `policies.json`, the audit sidecar, the r1 drift test. Plus two things T2 gets to **lift, not invent**: the **paho shell already shipped** (`adapter.py`'s `MqttSource` — a thin paho-mqtt 2.x client, `paho-mqtt>=2,<3` already an m6 dep) and the **dev broker already in the compose stack** (mosquitto, loopback-only anonymous `127.0.0.1:18883`, `persistence false` — the dev stack forgets by design) — the local test target; production hardening is a named seam, not this milestone |
| **m7** (O1–O7) | The operator surface — the KPI tile swap, SSE consumer, login screen, and Live badge land **in `milestone-7-app/web/`** (the surface is lifted, not rebuilt); `users.json` (username → level → subject) is the login roster; P12's discovered pool is where NBIRTH/NDEATH land; the names override + placement versioning contracts are what T1 must migrate without moving. The stack's data tier — `users.json` / `names.json` / `profiles.json` / `placements.json` — lives in the **m4/m6 trees** (mirror discipline), served via `/v1/` and never read by the browser |

---

## Grounding already recorded (don't re-litigate)

- **The canonical log is sacred.** sha256 `b828439a…` (263 lines) keeps
  passing before/after **every** m8 write path — the same proof discipline
  as O4's ack row. SQL is the live store; the log is the record.
- **RBAC is enforced at the edge.** `policies.json` decides what `/v1/`
  returns; the UI renders only what arrives — absent, not hidden.
- **Motion-honest · ADVISORY-only · read-only to ERP · plant never
  named** — inherited, unchanged.
- **One data path.** UI → gateway → `/v1/`. The browser never touches a
  broker, a database, or a log. The broker connection, the SQL store, and
  the session layer all live **behind the gateway** (Mike's architecture,
  recorded in the brief).
- **React: no — closed question.** Vanilla TS shell + package registry;
  real-time is an SSE (or WebSocket) stream over `/v1/`. A React rewrite
  is cost without functional gain (Mike's ruling — recorded so it doesn't
  resurface). If a framework ever belongs here, it's its own milestone.
- **The timeline stays** (#13(a)) · **names are overrides, never renames**
  (#13(b), `override ?? layout label ?? device id`) · **decisions
  terminate at the audit sidecar** (SQL mirrors state; the lane stays the
  record).
- **`.env` never enters git.** `.env.example` committed with placeholders
  only (`2301c63` shipped the camera + broker template); live logins stay
  in the gitignored `.env`.
- **The dev broker is loopback-only anonymous by decision** — acceptable
  ONLY because nothing off-machine can reach it. Remove the loopback bind
  and the config is wide open; the two decisions stand or fall together
  (m6 `mosquitto.conf`).

### One grounding correction (recorded, because the brief got it slightly wrong)

The brief says *"the repo has no SQL today, so the DB is greenfield."*
Half true — and the half that's false matters. **SQL exists and is
proven**: m1's `Store` projects every event into `plant.db` deterministically
(replay-rebuildable, `event_id`-keyed, torn-tail hardened), and
`schema.sql` already carries tables for invoices, payments, deliveries,
telemetry, findings, and more. m4/m6 mirror `store.py`. **But the shipped
serving path never opens `plant.db`** — the twin folds from jsonl
sidecars, the gateway writes sidecars + JSON files, and the stack's data
tier is JSON (`users.json` / `names.json` / `profiles.json` /
`placements.json` in the m4/m6 trees). So the
brief's UI_REVIEW answer ("there is no query language to inject into")
holds for the serving path — and T1's job is exactly to **wire SQL from
beside-the-log to beneath-the-log**, lifting the proven projection
discipline (parameterized access, row reconciliation, rebuild-from-replay)
rather than starting cold. The DB is greenfield *as a serving store*, not
as a concept.

---

## Non-negotiables (inherited + new for this leg)

Inherited: sacred log · edge-enforced RBAC · motion-honest · ADVISORY-only
· read-only to ERP · plant never named · one data path · lane honesty
(SIM stays SIM) · the only UI writes are human-approved.

New for milestone-8:

1. **SQL never replaces the log.** Every write path that changes state
   still terminates where it terminates today — decisions in the audit
   sidecar, the canonical log untouched. The sha gate passes before/after
   every m8 write path, on every gate.
2. **Parameterized queries, only.** Mike asked for sanitization;
   parameterization is the mechanism that does the job — recorded here so
   his intent is honored and the implementation is right. No
   string-built SQL anywhere, in any layer. An injection probe
   (`'; DROP TABLE names; --` as a name value) is stored as inert data
   and served back verbatim — that's a gate criterion, not a hope.
3. **Wire contracts move to SQL; behavior doesn't.** The O7 wire tests
   re-run green against SQL: names (set 201 · stale 409 naming the
   current version · clear 201 · empty 400), placement `base_version`
   ladder, `users_version`, `inputs_used` provenance. The tests move;
   the behavior doesn't.
4. **Broker data is named, never silently dropped.** m3's discipline
   carries: birth/death → lifecycle records, gaps named with their window
   and never backfilled, broker-down renders a **named error state** —
   never a silent fallback, never a confident zero.
5. **Every decision lands against a person.** Post-login the audit lane's
   actor is the username, with the bound gateway subject behind it — the
   subject never disappears from the record. Accountability at the edge.
6. **`.env` never enters git.** Templates carry placeholders only; a test
   or a gitignore check proves it at every gate that touches config.
7. **The UI still consumes `/v1/` only.** Broker, SQL, and sessions live
   behind the gateway. If a surface needs the broker directly, that's a
   scope change to flag — not a build step.

---

## Entity map (proposed — reconciled at build, m7-style)

The honest open shape: m8's work is gateway/twin-side, so the m8 package
hosts the **new machinery**, the gateway seams land in the m6 tree per the
mirror discipline, and the web changes land in m7's surface. Reconciled in
the verification log's first rows if the build says otherwise — flagged,
never silent.

```
milestone-8-app/
├── MISSION.md                      # this document — build source of truth
├── README.md                       # what this app is + how to run it (empty today)
├── pyproject.toml                  # uv; deps: paho-mqtt — for the sim
│                                   #   publisher only; the gateway's broker
│                                   #   client needs NO new dep (m6 already
│                                   #   carries paho-mqtt>=2,<3); sqlite3
│                                   #   is stdlib
├── .env.example                    # extended: broker login + session placeholders
│                                   #   (committed; live values in gitignored .env)
├── src/milestone_8_app/
│   ├── __init__.py                 # CLI entry (pyproject script)
│   ├── store.py                    # the SQLite live store — schema, migrations,
│   │                               #   parameterized access, row-count reconciliation
│   │                               #   (lifts m1's Store discipline)
│   ├── migrate.py                  # jsonl/JSON → SQL import step: names,
│   │                               #   placements, users, discovery — explicit,
│   │                               #   reconciled, never a side effect
│   ├── sparkplug.py                # gateway-side broker client + NBIRTH/NDEATH/
│   │                               #   NDATA lifecycle fold (m3 discipline, one
│   │                               #   layer up) + the SQL write path
│   ├── session.py                  # login → per-user token; revoke; the
│   │                               #   username→subject binding the audit lane reads
│   └── publisher.py                # the sim MQTT client — publishes sensor topics
│                                   #   under the Sparkplug convention (JSON for the
│                                   #   PoC); m4-live's sibling, lane-honest
├── tests/                          # pytest — store/migration/bridge/session gates
└── run/                            # twin.db + dev artifacts (the run-artifact family)

milestone-6-app/  (gateway seams — mirror discipline, r1 drift test keeps parity)
├── deploy/gateway/gateway.py       # Paho client mount + session endpoint + SSE route
└── api/policies.json               # session actions — own actions, default-deny

milestone-7-app/  (the surface — lifted, not rebuilt)
└── web/src/                        # KPI tile swap + fulfillment chart (T4) ·
                                    #   SSE consumer (T2) · login screen (T3) ·
                                    #   Live badge (T2) · bundle split (T5)
```

**Ports (dev topology, inherited + extended):** twin :8799 · gateway
:8798 · Vite :5173 · dev broker :18883 (loopback-only, m6's). The broker
already rides m6's one-command compose stack (broker + twin + gateway +
consumer); `run/dev.sh` brings up the rest. m8's `run/dev.sh` reuses the
topology — one command family still brings the whole stack up.

---

## Phase gates

One idea at a time. Each gate closes only against explicit criteria —
tool output or Mike's sign-off, never self-certification. **Cluster order:
T1 → T2 → T3** (the DB is where the broker's data lands; login is where
the accountability lands — Mike's cluster shape). **T4 is independent**
(shippable any time after Exit). **T5 rides the infrastructure touches**
(never standalone).

### T1 — SQLite: the live store becomes SQL

**One idea:** state lives in SQL beneath the log — same wire, same
contracts, same sacred sha.

*Lands:* brief item 1, direction approved 2026-12-30. The import step
toward the production app.

- [ ] One SQLite file in the run-artifact family (`run/twin.db`?),
      schema versioned like the JSON docs (`schema: "sqlite/1"`).
- [ ] **Explicit import step** from the jsonl sidecars + JSON files
      (`names.json`, `placements.json`, `users.json`, the discovery
      sidecar) with **row-count reconciliation** — the migration is a
      step that reports, not a magic side effect.
- [ ] **Parameterized queries only** — every access path, every layer.
- [ ] The live surface reads **names / placements / users** from SQL with
      **byte-identical wire behavior**: the O7 wire tests re-run green —
      names (set 201 · stale 409 naming the current version · clear 201 ·
      empty 400), placement `base_version` ladder, `users_version`,
      `inputs_used` provenance.
- [ ] **Names resolution order preserved**: `override ?? layout label ??
      device id` (#13(b)) — the override layer stays above whatever the
      store holds; one fact, one truth.
- [ ] **Decision writes still terminate at the audit sidecar** — SQL
      mirrors state; the lane stays the record of decisions.
- [ ] **Canonical sha unchanged across a full session** — `b828439a…`
      verified before/after every write path, same as O4.

*Evidence:* row-count reconciliation output · O7 wire tests re-run green
against SQL (names + placements + users) · injection probe round-trip
(`'; DROP TABLE names; --` stored inert, served verbatim) · sha256
before/after a full session · replay-rebuild check (fresh DB from the log
reproduces the store — m1's `Store` discipline, pinned).

**Open question (Mike's, recorded so it doesn't leak in):** **invoices /
bills are new data *sources*** — the m1 schema already projects an
`invoices` table from the 12-step cycle's `invoice_issued` event, but an
*external* invoice/bill feed has no named source yet. Their schema is
designed **when the first invoice source is named**; T1 ships the store +
the migrated classes without them.

### T2 — MQTT / Sparkplug lane: the stack ingests from a real broker

**One idea:** sensors arrive over the wire under named lifecycle — and
the floor moves without a page reload. Rides T1: the broker's data needs
a home.

*Lands:* brief item 2, direction approved. The PoC connects to the real
world.

- [ ] **Broker config via `.env.example`** (committed; placeholders only)
      — any broker can be pointed at; the **INSTAR camera broker is the
      test target** (Mike, 2026-12-30). The m6 dev broker (loopback-only
      mosquitto) stays the local default.
- [ ] **Paho MQTT client in the gateway** — the broker connection lives
      at the stack's only public surface, not in the twin. Not greenfield:
      m6's `adapter.py` already ships the thin paho-mqtt 2.x shell
      (`MqttSource` — connect, narrow-subscribe, feed the pipeline, with
      backoff reconnect), and `paho-mqtt` is already an m6 dep. The
      gateway client is the same discipline one layer up, riding the
      existing dep.
- [ ] **The sim client publishes sensor topics under the Sparkplug
      convention** — NBIRTH / NDEATH / NDATA lifecycle; **JSON encoding
      for the PoC**, protobuf (Sparkplug B's native encoding) when real
      devices arrive — named seam, not built. The camera itself won't
      speak Sparkplug — the broker is the test target and the sim client
      supplies the sensors. **Named, not hidden.** The topic convention
      swap is pre-answered by m4's `emit_birth`: consumers bind by metric
      NAME, so real `spBv1.0/...` topics replace the placeholder shape
      without touching the fold.
- [ ] **What arrives lands in SQL** (T1) — gateway-writes-to-SQL is the
      bridge's only write path; the canonical log is untouched.
- [ ] **Lifecycle is m3 discipline**: NBIRTH/NDEATH land in the
      **discovered pool (P12 renders them)**; gaps named with their
      window, never backfilled; broker-down renders a **named error
      state** — never a silent fallback, never a confident 0.
- [ ] **Real-time over SSE on `/v1/`** — the floor updates without a page
      reload; the **UI never touches the broker**. "Every surface
      consumes `/v1/`" holds.
- [ ] **O6's green "Live" badge lands honestly here** — it presumes a
      per-source lifecycle the read-only edge does not model today; with
      the broker's lifecycle folded at the gateway, the badge can say
      "running" (flag #8b discharged).
- [ ] **Lane honesty holds end to end**: broker-fed sim sources keep
      their lane identity; `SIM-` ids and `source:"sim"` stay visible
      where they are today.

*Evidence:* the full chain live — sim client → broker → gateway → SQL →
SSE → floor updates without reload (recording or screenshot sequence) ·
NBIRTH/NDEATH visible in P12 · broker-kill drill: named error state, gap
recorded with its window, clean resume after restart, **no silent
fallback** · Live badge screenshot · canonical sha256 untouched ·
`.env` never in git (gitignore check).

**React: no — closed question** (rationale in "Grounding"; Mike's ruling,
recorded so it doesn't resurface).

### T3 — Login + username accountability: decisions land against a person

**One idea:** the session carries the user; the edge decides per user;
the audit lane names a human.

*Lands:* brief item 3 — the cluster's third piece. Mike's framing: every
decision is logged against a username — accountability at the edge.

- [ ] **Gateway session endpoint**: login → per-user token; logout
      revokes. The roster is already there (`users.json` — every user
      binds to one gateway subject); the session/authn layer is what's
      new. The brief's verdict on rolling it in now: *a half-rolled
      login is worse than a clean deferral* — this gate is the clean
      build.
- [ ] **The surface presents a login screen instead of the role
      switcher**; the role comes from the session, bound through
      `users.json` (username → level → gateway subject).
- [ ] **Per-user subject swap at request time** — O3's flag #3 discharged:
      the edge decides per user, not per UI claim. Roles stop being UI
      scope.
- [ ] **The audit lane's actor becomes the username** (bound subject
      behind it) — m7's "Username on resolved rows" ask, built. The
      subject never disappears from the record.
- [ ] **Revoked token → 401 at the edge, named** — the denial log says
      why, same discipline as m6's existing denials.
- [ ] **Viewer fail-closed default survives** — `registry/roles.ts`
      unchanged in substance; no logged-in state can grant more than the
      session's binding.

*Evidence:* login → decision → audit lane shows the **username** (subject
beside it) · revoked token → named 401 · role-scoped surface per user
(two users, two levels, same clock) · fail-closed test green · canonical
sha untouched.

**The smaller fallback step (recorded, only if Mike wants named users
before Exit):** bind the role switcher to `users.json` — pick a user →
the surface renders their level; the per-user subject swap stays a named
scope change. Default per the brief: the full session rides the cluster.

### T4 — KPI: material fulfillment + the windowed throughput chart

**One idea:** the KPI strip measures something real, computed by the
backend, where the eye lands. Independent of T1–T3 — shippable any time
after Exit.

*Lands:* brief item 4, **metric picked by Mike (2026-12-30)**: material
fulfillment.

- [ ] **The modeled Energy Today tile is replaced** (Mike's word:
      *replace*) — a backend-computed **material fulfillment: boxes
      shipped at the gate ÷ boxes received**. The `box_in`/`box_out`
      counts already flow through the log's vocabulary; the fold is new
      math, so it's **basis-declared per Q2's discipline** — the tile
      says what it measures where the eye lands.
- [ ] **Computed from the fold, never the client** — the web renders what
      arrives; a UI-side count is duplicate math, and two sources of
      truth for one fact is how numbers drift (rejected in m7, stays
      rejected).
- [ ] **The single-order contract is honored** — the m4 KPI fold raises
      loudly on a second order id; material fulfillment works inside the
      declared contract. An incoming/shipped-orders *ratio* needs an
      order stream — a separate emitter scope decision, **named so it
      doesn't leak in**.
- [ ] **The same ruling covers the windowed throughput chart** (roll-in
      Main 4): backend fold + a banded timeseries on §5's grammar with
      the 24 h / 6 h / 1 h / 30 m / 10 m / 1 m selector — **if** Mike's
      (a)/(c) ruling is (a). If it's still open or (c): the chart defers
      and the fulfillment tile stands on its own approval. **Confirm
      which** (Open decisions).

*Evidence:* the fulfillment tile live, computed from the fold (a client-
compute probe fails) · `basis` honest in the payload · web + m4 tests
green (the energy tile's tests move with it, not deleted) · windowed
chart on §5's grammar if (a) · canonical sha untouched.

### T5 — Payload hygiene: the Babylon bundle split

**One idea:** the shell paints before the 3D arrives. Standing suggestion
(REPORT ⚡2 — the main chunk reached 1,319 kB and is still growing);
deferred, not planned — **picked up inside m8's infrastructure touches,
never as its own milestone.**

- [ ] A dynamic `import()` of the floor package (or just `@babylonjs/core`
      behind it) splits the engine out of the main chunk.
- [ ] **The import-graph gate learns the new seam** — a reviewed comment
      in its ALLOWED_EXTERNAL list, same discipline as `Culling/ray.js`.
- [ ] **No behavior change**: the floor renders identically (parity
      oracle green — the position samples stay pinned; live CDP
      click-through still opens P1/P2/P8), the named render-failure
      state (`7c25577`) still names itself. (The chart grammar's
      double-render gate is untouched by a bundle split — it guards
      geometry purity, not payload.)
- [ ] Rejected: hand-rolling chunk maps — vite/rolldown owns that knob;
      revisit only if the dynamic import fights the gate.

*Evidence:* vite build chunk report (main chunk under the advisory; the
standing warning retired or named) · import-graph gate green · floor
parity unchanged · web tests green.

---

## Named, not built (carried seams — so they don't leak in)

- **File-driven floor plans** (brief item 5) — **planned, later; own
  milestone.** Layout read from file at runtime with reload + load-time
  validation naming violations; the parity oracle's foundation moves with
  the source of truth (re-based, not broken); multi-floor rides here. The
  #13(b) override layer stays **above** the file either way — one fact,
  one truth; never a second name source inside the layout file.
- **Ack-triggers-mitigation** (brief item 6) — **open scope decision,
  Mike's call.** Today `approve` records consent in the audit lane — no
  mitigation runs automatically behind it. If "approve starts the
  automatic mitigation" is the intent, the gateway would execute the
  approved action through the lane's write path (m5's `Recommendation`
  shape is the seed; the execution seam is new). Not built, not assumed.
- **Per-placement icon choice** (brief item 7) — small UI gap on P11;
  the icon rides the profile today. Picks up whenever Mike wants it.
- **Cursor-based history seed** (brief item 9) — **conditional: build
  when `historyTruncated` first lights**, not before. The scoped upgrade
  (m4 `max_line` param, page-until-done seed loop, per-type page budget,
  gateway passthrough pinned by one test) lives in brief item 9 — the
  shape is scoped now, the build waits for the gap to light.
- **Simulator retest** (brief item 8) — **Mike's, immediate.** He hit
  issues 2026-12-30; if it still misbehaves, the suspects in order:
  scenario menu, lane mailbox (`lane.ts`), what-if fold, P1's named-gap
  states. Baseline: live stack green.
- **Invoice/bill sources** — schema designed when the first source is
  named (Open decisions; T1's note).
- **Write-primitive actuation** — inherited: the control plane says no by
  construction; the schema accepts it, the write path needs its own
  explicit approval.
- **Notifier engine** — inherited: P11's recipient field records intent;
  delivery is out of scope until named.
- **Real Sparkplug B** (protobuf payloads + Tahu clients) — JSON for the
  PoC; protobuf when real devices arrive. Named seam (T2).
- **Broker production hardening** — the dev broker is loopback-only
  anonymous **by decision**; per-listener credentials + TLS is a
  production seam (m6 named it; m8 does not widen it silently).
- **m7's out-of-scope list stands unchanged**: dashboard builder UI ·
  full AI Assistant page · camera video feed serving · admin sub-menus ·
  threshold/setpoint editing UI · MCP token management · i18n beyond EN ·
  virtual-to-physical / real ERP writes (always read-only) · mute/snooze.

---

## Exit test (whole app) — the production chain

**One idea:** prove the production shape end to end — on real
infrastructure, as a real person, without breaking anything that came
before.

- [ ] **The full chain live**: sim client → broker → gateway → SQL → SSE
      → the floor updates **without a page reload**; NBIRTH lands in P12;
      a gapped source is named with its window, never backfilled.
- [ ] **A logged-in user** (real session, not a switcher) **acks a
      live-feed violation** — the audit lane shows the **username**, the
      canonical sha is unchanged, the bell decrements.
- [ ] **The KPI strip shows material fulfillment** computed from the
      fold; the windowed chart rides if the ruling is (a).
- [ ] **Broker kill mid-shift** → named error state, gaps recorded,
      restart → clean resume, no silent fallback, no invented data —
      m3's exit test, one layer up.
- [ ] **The m7 suite re-runs green against the SQL-backed stack** — the
      wire contracts are byte-identical; the surface never knew the
      store changed. That's the point.
- [ ] Mike's walkthrough screenshots land in `assets/`, named
      `milestone-8-app_*`.

*Evidence:* the chain recording/screenshot sequence · broker-kill drill
output · sha256 before/after · Mike's sign-off line in the verification
log.

---

## Success criteria (whole app)

The twin is **production-shaped**: state lives in SQL with the log still
sacred; sensors arrive over a real broker under Sparkplug discipline with
honest lifecycle; every decision lands against a person; and every
contract m7 shipped still holds — same wire, same edge, same lanes, same
calm surface. The import step toward the production app is done — and
nothing that worked yesterday changed shape on screen.

---

## Open decisions — what's Mike's

### Carried from m7 (none discharged by m8 work)

1. **Sign-offs** — O1–O7 + live-feed + roll-in rows in m7's verification
   log; then the root README's m7 row (his last keystroke, per
   convention).
2. **The m7 Exit walkthrough** — staging picked (ack a live-feed
   violation); screenshots `milestone-7-app_exit_*`.
3. **The simulator retest** — his feedback; suspects ordered if it still
   misbehaves.
4. ~~**Windowed-throughput ruling**~~ — **(a), ruled 2026-12-31**: build
   the windowed chart WITH the fulfillment fold. T4 carries it.
5. The 10 untracked O7 PNGs — standing call: updated when the UI is
   final. (The leaked-PAT scrub that used to sit here was dropped
   2026-12-31 — Mike's ruling: the PAT lives only in the reference
   `DTOps-devops-digital-twin` checkout; nothing from that tree was
   copied into this repo, so there is nothing to scrub.)
6. ~~**The m8 sequencing nod**~~ — **given 2026-12-31**: m8 starts now
   (the Exit evidence rides the m7 tree's artifacts and is untouched).

### New for m8

7. **Invoice/bill source** — the first named source designs the schema
   (T1 ships the store without them until then).
8. **Ack-triggers-mitigation intent** — build the automation (gateway
   executes the approved action through the lane's write path) or keep
   consent-only. Named, not assumed.
9. ~~T3 depth confirm~~ — **Mike's answer (2026-12-31)**: full user
   management with included permissions replaces the general
   viewer/operator/engineer toggle — users added through the UI, the
   Engineer user protected against lockout. A scope addition beyond the
   brief's session layer; recorded in the verification log.
10. ~~**Credential infrastructure**~~ — **Mike's answer (2027-01-01):
    build before Exit.** The backend review's CRITICAL #1 (recorded in
    the verification log's hardening row): login was username-only —
    anyone who knows a roster username got a session. Built behind this
    ruling: passwords hashed with stdlib scrypt (OWASP 2024 floor
    params, fresh salt per password), stored in a `credentials.json`
    sidecar beside the store (derived from `--db`, never split); login
    verifies the username AND the password; the sidecar follows the
    roster's writes under the same lock (add stores, rename moves,
    remove drops); plaintext never rides the audit lane, the SQL
    mirror, a response, or an error message. A scope addition beyond
    the brief's session layer, like #9. Named follow-up seams, flagged
    not built: password change · login rate-limiting · TLS. Recorded
    in the verification log's credential-seam row.

---

## Conventions (inherited)

- One idea at a time; every gate verified against explicit criteria with
  tool output or Mike's sign-off — **never self-certify**.
- The canonical log is never mutated; decisions live only in the audit
  lane; SQL mirrors state.
- Motion-honest: values come only from state; nothing fabricated.
- The plant is never named — only "Food Processing Plant."
- Web tests: zero-dep `node --test` (in `milestone-7-app/web/`);
  backend: pytest; python via uv. **Runners are the source of truth —
  exact test counts are never pinned in docs** (REPORT 🧼1).
- Screenshots/media → `assets/`, named `milestone-8-app_*`.
- **Every new backend capability is a named, Mike-approved scope change**
  landing behind the gateway, with the mirror discipline (m6 mirrors m4;
  the r1 drift test pins ROUTES ↔ ACTION_MAP parity). m7's "no new
  backend capability" rule is retired **for this leg only** — the surface
  app rule still binds m7 and anything that consumes `/v1/`.
- Nexus Edge lineage: patterns borrowed (Apache-2.0), no code copied;
  CoreUI shell lineage is MIT. Attribution in README.
- When a gate closes, add the milestone-8 row to the root README
  milestone table (Mike's last keystroke).

---

## Verification log

*Filled as gates close — tool output or Mike's sign-off, with dates.*

| Gate | Closed | Evidence |
| :-- | :-- | :-- |
| T1 — SQL live store | 2026-12-31 — **signed off (Mike)** | **The store (`store.py`):** one file, schema `"sqlite/1"` — stamped LAST inside the build transaction, and the stamp guard (`_require_stamp`) refuses unstamped stores by name at BOTH doors (the stack's startup `require_built`, and every `read_state` read — the read surface never fabricates a projection from an empty file). WAL, per-op connections (the gateway writes and the twin reads from different threads), `BEGIN IMMEDIATE` covering the state change AND its journal row together — the two can never disagree about a record. **Parameterized queries only**, every access path. Seeds guard at import: extra keys on a seed item → `StoreError` by name; the names import mirrors the fold's non-empty-string label filter. Points ride as JSON blobs, NOT x/y REAL/NUMERIC columns — affinity would serve an int point ({"x": 0}) back as 0.0 (REAL) or flip the other way (NUMERIC); the fold serves the record's values byte-for-byte, so the store must carry them exactly.<br>**The import step (`migrate.py`):** explicit — seeds + audit sidecar + discovery sidecar → `run/twin.db`, reconciled row-for-row against the m4 fold oracles (13 rows: rooms · placements · users · users_unapplied · names · names_unapplied · devices · writes · users_version · names_version · sidecar_skipped · discovered_malformed), exit 1 on mismatch; a populated store is refused by name (counts ALL tables in the DB; `counts()` covers the 6 state tables — the two differ by design). `--fresh` unlinks twin.db/-wal/-shm and rebuilds — the replay-rebuild check (m1's discipline, pinned): fresh DB from the seeds + lanes reproduces the store, reconciled against the oracle.<br>**Wire contracts move; behavior doesn't:** `read_devices(..., store=None)` — shared assembly, fold and SQL modes serve the SAME doc, byte-identical key order included. The parity gate caught a real trap: `_dumps` was sorting blob keys — dict `==` passes on reordered keys while the bytes diverge (an `inputs_used` entry is `{line, action, version}`, the fold's own order; the corpus's alphabetically-ordered configs had masked it). Sorting fixed determinism never needed — fidelity did.<br>**The O7 hard proof, re-run against SQL over real sockets** (`test_o7_sql.py`): place v1 → stale move 409 naming the item's current version → move v2 (chain: lines 1+2, mirror stamps the SAME line numbers) → remove v3 (item AND history masked — empty floor) → re-place (NEW UUID, fresh counter, chain only its own line 4) → user mia v2 on the roster → contractor 403 on both lanes → the lane stops at 5 records → canonical sha256 identical before/after. The fold oracle runs IN-PROCESS (m4's `serve()` binds its handler class — two twins in one process would share one app); the wire serializer is shared (`sort_keys=True` — the contract since m4, forwarded verbatim by the edge), so equal dicts ARE equal bytes on the wire.<br>**Injection probe:** `'; DROP TABLE placements/users/names; --` stored inert as a placement id, a username, and a name value — served back verbatim (the corpus + round-trip asserts).<br>**The mirror seam:** gateway `serve(store=)` — DI by injection; the gateway's source never names m8 (r1's AST gate scans the whole tree, lazy imports included — clean). Classification is `_fold_writes`' shape chain verbatim (a record belongs to a lane by its SHAPE — 'remove' lives in two lanes); a mirror failure never fails the decision (the lane is the truth; the failure is named on stderr; the projection is rebuildable via `m8-migrate`); no store configured → the existing behavior, untouched. m4's `--db` branch lazy-imports the store (named refusal on ImportError — m4's normal operation stays standalone).<br>**Recorded build decisions:** `sidecar_skipped` is a build-time stamp — the fold twin recomputes from the live sidecar each read, so drift requires hand-crafted sidecars (the edge validates shape; production lanes never carry them); recovery is the `m8-migrate` rebuild. Profiles, room extents, snap grid, and the user-menu vocabulary stay JSON config in BOTH modes — the store carries state, never presentation. SQL never replaces the log: every write path still terminates at the audit sidecar.<br>**Suites + gates:** m8 pytest **33** green · m4 **173** · m6 **174** · m7 **13** + web **233** green · canonical sha `b828439a…` (263 lines) verified before/after every write path.<br>**Sign-off (2026-12-31, Mike):** conditional on "everything is now connected to the SQL db" — verified: the state tables (placements · users · names · discovered · writes · versions) serve from SQL in the running stack, every write mirrors through the gateway, the twin's read path rides the store, replay-rebuild reproduces the store from the record, and the canonical sha was untouched before/after every write path. Mike's word: "everything is working after all". |
| T2 — MQTT/Sparkplug lane | 2027-01-01 — **signed off (Mike)** | **Backend (`milestone-8-app`):** `config.py` — `load_mqtt_config()`, the single broker-config authority (env over `.env`; named `ConfigError` refusals: placeholder template, bad port, half credentials; None = honest "not configured", never a silent fallback). `store.py` — schema `"sqlite/2"` (stamped over the T1 build; sqlite/1 refused by name): `readings` latest-wins, `lifecycle` the named lane's accounting, devices carry `state`/`last_seen`; `note_reading` fail-closed on BOTH sides; `note_refused` gets its own event, never rides SSE. `bridge.py` — paho 2.x, narrow subscribe in `on_connect`, backoff reconnect; topics `spBv1.0/twin-poc/<NBIRTH\|NDEATH\|NDATA>/<device_id>`, JSON for the PoC (protobuf = named seam). m3's lifecycle discipline verbatim: NBIRTH closes the blind window (accounted AT rebirth, never backfilled) and lands the device online; NDEATH takes it offline with the reason named (an announcement, not a blind window); transport loss declares online devices unobservable (`broker_disconnect`) and opens the gap; restart rescan declares prior-online devices offline (`restart_unobserved`, deduped); NO retained messages. `live.py` — the hub: snapshot + 7 delta events, keep-alive every 15s. `stack.py` — `gateway.serve(live=)` injection; the gateway's bridge is SQL's ONLY write path — the canonical log is untouched. `sim.py` — SIM- sensors, NBIRTH on every connection (rebirth), birth-before-data gate (the fail-closed lane never receives data from an unborn device), graceful shutdown = NDEATH + DISCONNECT. SSE `/v1/live` rides the `read:devices` grant; 503-by-name when no hub; EventSource token via `?token=` → synthesized Bearer through `decide()`, redacted in the access log.<br>**The two lies the drill caught (fixed, with a regression test):** (1) the metrics dialect seam — m4's `bind_metrics` and the discovery fold speak metric OBJECTS, the bridge/store speak metric NAMES; the first live birth crashed `/v1/devices` (empty reply). Fixed at the seam, not the sources: `_discovered_metric_objects()` normalizes names→objects at the bind site (no-op for fold mode); the store keeps names (pinned), the sim keeps sending names. (2) `notes["discovered"]` claimed "no births have been seen" while 3 live births rode the same doc (store built without the discovery lane) — now honest provenance: "N device(s) in the live store — the bridge's NBIRTH lane (no discovery log folded at build)".<br>**Web (the m7 tree — lifted, not rebuilt):** `src/feed.ts` pure mailbox + `src/api/live.ts` transport (the import-graph gate joins `allowedInfra` via a reviewed comment — the shell stays out of fetching); `main.ts` reaches both (the session.ts/auth.ts precedent). Shell badge `feed-badge` (`role="status"`, before the lane pill): RUNNING only after the first snapshot (flag #8b discharged — the badge says what the hub said, never "running" on faith), DOWN carries the transport's own detail, UNCONFIGURED = the gateway's 503 detail verbatim, UNREACHABLE = the gateway did not answer (never "down"); the transient RECONNECTING arm does not re-assert last-known state; fatal-episode guard (>5 → unreachable, lane stays closed; only an intentional close or a successful snapshot resets). P12: `paint()` reads `getDevices()` FRESH every paint (deltas install while the dialogue is open); closed-vocabulary state chips (`P12_STATE_KEYS` — outside the vocabulary rides raw and dim, never relabeled); `last_seen` via `fmtClockSeconds` (null → "never observed"); readings rows `metric value @ HH:MM:SS`; self-cleaning `onDevicesChange` subscription. `applyLiveDelta`: birth → online · death → offline keeping the last observation · reading → strict latest-wins (ties ignored) · unknown device / null doc → no-op · deltas never touch placements/profiles/users/names/versions or the fold's bound `metrics`.<br>**dev.sh broker lane:** run-scoped mosquitto on loopback `127.0.0.1:18883` (m6's compose discipline — `persistence false`, the dev stack forgets by design); `.env` declaring `MQTT_BROKER` points at the INSTAR test target; the script NEVER sources `.env` — it asks `load_mqtt_config()`, ConfigError → named refusal; a readiness poll waits ≤10s for `"state": "connected"` before the sim starts (the NBIRTH-lost race on first boot). `.env.example` placeholders only; `.env` git-ignored (test pins it).<br>**Live drill (2026-12-31, headless Chromium over CDP, no deps — 4 shots in `assets/`):** the full chain live — sim → broker → gateway → SQL → SSE → floor, no reload anywhere (badge RUNNING + the cold-store temp riding the floor panel). Broker kill: badge reaches the named `FEED DOWN`, all three chips offline, readings frozen at the last observation. Restart: the bridge reconnects (badge RUNNING — honest about transport while devices sit offline); the running sim's own NBIRTH LOST the reconnect coin toss (no retained messages, by design — the documented finding; the production answer is the NCMD rebirth seam, out of scope), so recovery is emitter re-birth: sim restart → NBIRTH ×3 → gaps close at rebirth → chips online → readings advance. API-level proof: the SSE snapshot frame first (no `type` key) + 18 reading deltas; the store's accounting fully named — 6 births (two sim lives ×3), 6 deaths (3 `broker_disconnect` from transport loss + 3 `sim_shutdown` from the graceful NDEATHs), 3 gap windows `broker_disconnect` closed at rebirth, 1 `transport_down`, 2 `transport_up` (boot + reconnect). Canonical sha `b828439a…` (263 lines) verified before/after — the bridge's SQL is the only write path, the canonical log is untouched.<br>**Suites + gates:** m8 pytest **135** green (134 + the name-metrics seam regression) · m4 **173** · m6 **175** · m7 **13** · web **273/0** under `node --test` · `tsc --noEmit` clean · `vite build` clean (the 1.3MB single-chunk warning is T5's standing suggestion).<br>**Named flags for Mike:** the NBIRTH-vs-resubscribe race on broker restart (recovery = emitter re-birth; NCMD rebirth seam = the named production answer, out of scope) · the `transport_down` detail string is paho's own ("Unspecified error" on socket loss) — the badge state and the lifecycle event are the named states · screenshots captured by the headless CDP driver, not the walkthrough — walkthrough shots stay reserved for Exit sign-off · T2 sign-off deferred to Mike's return.<br>**Sign-off (2027-01-01, Mike):** closes with the milestone sign-off — the gate stands as built; the four drill shots ride the README's Gate-shots section, the broker-kill drill among them. |
| T3 — Login + accountability | 2026-12-31 — **signed off (Mike)** | **Backend (commit `7ec568c`):** `session.py` — the SessionRegistry (in-memory `secrets` tokens, prefix `m8s_`, one edge's life) + the lockout guard; session-first authn at the edge ("revoked" = named 401 with `revoked_at`, "active" = the binding, "unknown" = fall through to static `_bearer` — byte-identical to today's edge); login is username-only against the roster (the credential seam is named in `session.py`'s docstring — no password infra yet); `decide()` decides, the handler mints/revokes; every `/v1/users` write under the session shape runs the "keep at least one engineer" rule (named 403 — the edge records no stranded roster); roster unreadable → named 503 on user writes and login (never allow blind). Accountability: session-mode audit records carry `actor: <username>` + `actor_subject` (the actor's OWN binding — the two are distinct keys); access-log rows gain `username` ONLY in session mode — static records keep today's exact bytes.<br>**Web (the m7 tree — the surface is lifted, not rebuilt; MISSION line 116):** login screen in `main.ts` (showError precedent); the identity chip (username · level · logout) replaces the role switcher in the shell header; a PURE session store (`src/session.ts` — no DOM, no fetch, no plant knowledge) lands in the import-graph gate's `allowedInfra` set via a reviewed edit; the auth transport (`src/api/auth.ts`) sits OUTSIDE the shell boundary, reachable only from `main.ts` — no cycles: session.ts imports nothing, client.ts imports session.ts, auth.ts imports client.ts. Bearer attach + a 401 hook in `client.ts` (401 outside the auth family → signOut + notify; auth-family 401s are exempt — the login card renders the edge's `detail` verbatim). Boot gating: no token → login view; persisted token → `me()` verifies → `setRole(level)` + load, or signOut by name. Token in `sessionStorage` (tab-scoped — the token is an accountability handle, not a long-lived credential; localStorage rejected). `roleFromLevel` fails CLOSED to viewer (the roster levels vocabulary IS ROLES; trim mirrors the edge's own strip). The vite proxy's header injection is GONE — the browser carries its own bearer.<br>**Runtime drill (2026-12-31, the m8 stack, real sockets):** empty roster → login refused by name (401) · bootstrap: first user via the static ops bearer's `/v1/users` lane (201, actor `ops`, static bytes intact) · login → `{username, subject, level, token}` · `me` → the binding verbatim · `/v1/health` under the session → bearer swapped to the twin's subject · removing the last engineer → named 403 (add another first, the edge's words) · logout → `{status: "revoked"}` → the dead token answers named 401 on BOTH `me` and `/v1/` · a write under a LIVE session → the audit record lands `actor: "ana"` + `actor_subject: "ops"` and the access-log row carries `username` · roster freshness: the removed user's login is refused by name, the session-added user logs in · `GET /v1/users` → default-deny 403 (no read action in the policy — the edge refuses what it cannot grant) · the vite proxy passes the auth family verbatim (no injected header).<br>**The bug the drill stepped on (fixed, with a regression test):** the gateway's version fold (`_fold_sidecar_file`) dispatched on ACTION vocabulary — but `"remove"` lives in BOTH `DEVICE_WRITE_ACTIONS` and `USER_WRITE_ACTIONS`, so the device branch claimed every user removal first, found no device shape, and counted it nowhere: the users counter lagged the lane by one version and every later user write 409'd as stale against a counter the lane itself disproved. The fix makes SHAPE decide the lane — the twin's discipline, the same shape chain the T1 mirror and the m4 fold already use. The regression test pins: a user removal advances the users counter, a device removal advances its placement, neither lane steals the other's record.<br>**Suites + gates:** all four backend pytest suites green (m4 · m6 — grown by the regression test · m7 · m8); the web suite green under `node --test`; `tsc --noEmit` clean; `vite build` clean. The canonical log untouched — the drill wrote only to the audit lane and its store mirror.<br>**Seams deferred to the walkthrough (named, not hidden):** the credential seam (username-only — the roster IS the gate until password infra exists) · the session-invalidation seam (user remove/rename does NOT kill live sessions — revocation is the logout story for now) · the sessionStorage choice · `getJson` does not extract envelope `detail` (signed m7 write behavior — GET-refusal rendering is out of T3 scope; pinned in `tests/client-auth.test.ts`, do not "fix" casually).<br>**Sign-off (2026-12-31, Mike):** the walkthrough closed the gate — login card · identity chip in place of the switcher · roster add/rename/remove under the users_version guard · the lockout guard's named 403 · the 403 refusal screen + sign-out · the deactivated bell on a refused scan (`1dcd697` — the edge's words ride the tooltip) · the accounts-and-permissions table (`6607ed7`). The named seams above stand as seams; the sign-off covers the gate as built. |
| T4 — Material fulfillment (+ windowed chart) | 2027-01-01 — **signed off (Mike)** | **Backend (m4 `kpi.py`):** the modeled Energy Today tile is gone — the strip's slot now carries a FOLDED number, never a client guess: numerator = distinct `box_out` entities with ≥1 `inspection_recorded` `gate == "pass"` at ≤ t (counted once, at FIRST pass), denominator = distinct `box_in` `entity_created` at ≤ t; `received == 0` answers `{"available": false, reason}` by name — never a fabricated ratio. `FULFILLMENT_BASIS` declares the basis per Q2's discipline: it names the merged stream (the canonical log plus the live lane when the API is wired to one) and the unit honesty (a ratio above 1.0 is possible — finished boxes and raw-material boxes are different units; emergency stock is not counted as received). Energy's fold STAYS in the `/v1/kpis` payload — the tile is what got replaced, not the math. The windowed throughput fold rides the SAME payload per ruling (a): 24h/6h/1h/30m/10m/1m cumulative ramps, adaptive buckets (`_bucket_count` = the largest divisor of the window's minutes ≤ 12 — integer arithmetic, no float dust), each point carries backend-computed window-relative `minutes`, tick labels via `fmtClock(point.at)`. All three folds normalize stamps at entry (`_stamp(_ts(t))`): byte-identical for the canonical's naive stamps (the 2.0× oracle survives), live-lane microsecond resolution kept, `+00:00` never leaks — a regression test pins the mixed-vocabulary live shape (aware stamps in, naive fold out, `end == as_of == last point`).<br>**Web (the m7 tree — lifted, not rebuilt):** `fulfillmentTile` in the strip shows the payload verbatim (value + note == the fold's numbers, to the byte — the contract is tile-equals-payload, not any specific number: the live tile drifts with sim traffic by design). `energyTile`'s tests MOVED with the tile. `throughputChart` (formerly `throughputPanel` — see the relocation note below) rides the SAME single `data.kpis` payload, now handed to the floor through `PanelCtx.kpis` — window cycling draws, it never pulls. `src/charts/throughput.ts` is a pure spec builder (`throughputSpec`/`throughputTicks` — unit-tested with no DOM, the grammar.test.ts precedent) plus a thin DOM body with module-level selector state; two series (received `#8fb0d9` · shipped `#7fc8a9`), now-marker at the ramp's end, NO fabricated limit bands. The import-graph gate's `allowedInfra` entry joined at T4 and left with the relocation (the shell no longer imports the chart) — the reviewed comment now records the move. Every user-facing string rides `t()`; the new keys land in `en.json`.<br>**Client-compute probe (permanent, `tests/client-compute.test.ts`):** a source scan scoped to T4's surfaces (`src/kpi.ts`, `src/charts/throughput.ts`) — zero raw-box vocabulary, zero data-pull surface; fixture positive/negative controls pin the scanner itself so a future regression fails by name. The floor package is explicitly excluded WITH a comment: its `/v1/events` fetch is the signed-off m7 stream by design, not a violation — a page-level ban would false-positive on shipped, approved behavior.<br>**Live drill (2026-12-31, headless Chromium over CDP, no deps — 3 shots in `assets/`):** 55 checks green. A fetch hook (`addScriptToEvaluateOnNewDocument`) captures the shell's own `/v1/kpis` payload BEFORE app scripts run: tile value/note == payload verbatim ("4 shipped / 27 received" at drill time) · every fold stamp naive (no `+00:00` anywhere) · per-window `last point == end == as_of` — the now-marker sits where the fold says, at the ramp's end (x=550) · all six windows draw — two paths each, segment count == payload's points (13/13/13/11/11/2) · no refetch per window · exactly ONE `/v1/kpis` fetch the whole session — strip, tile and chart ride one payload. The probe's construction is the evidence the client cannot compute the metric: the fold's numbers are the only path to the tile.<br>**Suites + gates:** m4 pytest **181** green (180 + the live-shape stamp regression) · web **281** under `node --test` · `tsc --noEmit` clean · `vite build` clean · canonical sha `b828439a…` (263 lines) verified before/after — T4 writes no log at all, and SQL never replaces it.<br>**Relocation (2027-01-01, Mike's review call):** the chart does not belong above the plant diagram — it belongs in the floor's RIGHT RAIL, beside the temperature readout. Moved: the floor package mounts it as a rail section titled "Windowed throughput" (the m2 per-step block above keeps the plain "Throughput" title — two charts, two names); the shell no longer imports the chart module; `PanelCtx` now carries the strip's own `data.kpis` payload, so the chart still rides the SINGLE fetch — tile and chart can never disagree, and the floor never issues a second request. The chart draws for the rail it lives in: viewBox 260×180 in the 17.5rem rail (the old 560-wide frame scaled to half there and the 9px tick labels shrank with it). Proof (headless CDP, 10 checks, 2 shots — `milestone-8-app_t4_throughput_rail.png` and `_chart_in_rail_context.png`): the rail section is titled in the rail's own h3 language · the SVG renders at 253px with legible tick labels and the now-marker at the ramp's end · the selector redraws on change and the choice survives the remount · the cold-store readout is intact beside it · no second mount, no leftover in the main area. Suites re-green after the move (web **282**, `tsc --noEmit`, `vite build`), canonical sha re-verified `b828439a…` (263 lines).<br>**Named flags for Mike:** the sim's PROBE `box_in` emissions ride the live fold — the live tile is a LIVE number, and the canonical 2.0× oracle lives only in pytest · the topbar `as_of` remains a raw aware stamp (pre-existing m4/m8-T2 surface, deliberately left out of T4's scope) · the rail now carries TWO throughput sections — the m2 per-step block and the windowed chart; retiring the older one is Mike's call, out of scope here · T4 sign-off deferred to Mike's return.<br>**Sign-off (2027-01-01, Mike):** closes with the milestone sign-off — the gate stands as built, the rail relocation included; the five drill shots ride the README's Gate-shots section. |
| T5 — Babylon bundle split | 2026-12-31 — **built; sign-off pending** | **The seam (Option B, final): dynamic imports behind `renderer.ts` — Babylon loads lazily, `main.ts` untouched.** `renderer.ts`: the Babylon surface becomes type-only imports; `loadBabylon()` is one awaited `Promise.all` of 11 dynamic `import()`s; `FloorChunkLoadError` names the chunk-load failure as its own class; `darken()` moves inside `mountFloor`; `mountFloor` goes async. `index.ts`: `tryMountFloor` awaits the chunk and picks the failure key by `instanceof FloorChunkLoadError`; both callers (`boot()`, `resumeFromStore()`) await it and guard dispose after the awaited mount. `en.json`: `renderUnavailableChunk` (:142) is the new key — the WebGL string (:141, `7c25577`) stays byte-for-byte; the two named failures never trade places. `import-graph.test.ts`: the specifier scanner learns the dynamic `import("...")` form; the 12 Babylon specifiers stay in `ALLOWED_EXTERNAL` under a reviewed T5 comment (11 fetched at runtime; `Meshes/mesh.js` is type-only — stripped at build, never requested); new test "the Babylon dynamic-import seam lives in exactly ONE file" pins the seam AND asserts it still exists. Rejected as contracted: hand-rolled chunk maps — vite/rolldown owns that knob.<br>**The standing advisory retires here.** Entry chunk was **1,331.72 kB / 331.12 kB gzip, >500 kB warning present** (REPORT ⚡2; the 1,319 kB figure in the T2 line was the same story at an earlier build) → after the split **154.25 kB / 48.85 kB gzip, warning gone, zero `babylonjs` references in the entry, 63 lazy js chunks** (same-session builds, stash dance for the before numbers). The historical T2 evidence line and m7 REPORT.md:173 stay as written — logs, not live claims.<br>**Live drill (2026-12-31, headless Chromium over CDP, no deps — 18 checks, 5 shots in `assets/`):** the seam mounts — canvas 860×478, no failure note; 11 Babylon modules fetched as separate resources (the dynamic import fired); 43 distinct `.js` resources in one page load — the module graph is split, not one blob. P8: the order row opens the traceability pop-up (aria-label "Traceability"; the header titles itself with the clicked order — the opener's contract, the registry title rides the aria-label). P2: the zone grid (28 probes) opens the QUALITY LAB pad. P1: pixel-guided under a frozen clock — the entity token is ~15px and MOVES, and a blind grid steps right over it (proven: 351 probes, zero hits), so the scrub bar freezes `tMs` (positions are a pure function of (events, t)), the frozen frame is screenshotted, decoded (node zlib), and the kindColors palette (`zones.py` KIND_RGB — the same contract `/v1/layout` serves) locates the token exactly: a box_out cluster opens "Unit detail" (plan-vs-actual curve and all). LIVE resumes after the scrub — mode active, canvas up, no note: the seam survives the clock transition. The NEW named failure names itself: intercepting the 11 Babylon URLs and reloading, the stage says `renderUnavailableChunk` byte-for-byte — NOT the WebGL string — while the KPI strip stays alive (the data path never depended on the chunk); un-intercept + reload → the floor renders again. The named state was honest both ways.<br>**Harness notes (drill choices, not app behavior):** chromium 159 headless needs `--enable-unsafe-swiftshader` for software WebGL — without it the WebGL arm correctly fires (the named-failure path working, not a bug); CDP `Input.dispatchMouseEvent` is the real pointer (Babylon reads `scene.pointerX/Y` — synthetic `.click()` picks at stale coords); the floor panel sits below the fold at the 1440×757 headless viewport — scroll into view before pointer work (`elementFromPoint`: null below the fold); screenshot px == CSS px (dpr 1, verified).<br>**Suites + gates:** web **282** under `node --test` (281 + the seam test; the parity oracle rides along — position samples stay pinned) · `tsc --noEmit` clean · `vite build` clean, no chunk-size warning · canonical sha `b828439a…` (263 lines) verified before/after — the split writes no log, and SQL never replaces it.<br>**Named flags for Mike:** T5 sign-off deferred to Mike's return · `renderUnavailableChunk` is a NEW named state — the walkthrough should see it name itself · the swiftshader flag is a headless-drill harness requirement, not app config — carry it into the walkthrough notes.<br>**Sign-off (2027-01-01, Mike):** closes with the milestone sign-off — the gate stands as built; the five drill shots ride the README's Gate-shots section, the named chunk failure among them. |
| Exit — the production chain | 2027-01-01 — **signed off (Mike)** | Exit is a walkthrough, not a build — and it is not self-certified. The production chain is BUILT and evidenced gate-by-gate in this log: T1 (SQLite as the single source of truth, direction approved) · T2 (the MQTT/Sparkplug lane: badge RUNNING/FEED DOWN/UNREACHABLE by transport truth, NBIRTH/NDEATH named, gaps windowed and never backfilled, broker-kill drill green) · T3 (login + username accountability, signed off) · T4 (the fulfillment tile folded from the log, the windowed chart riding the SAME payload, tile-equals-payload to the byte) · T5 (the split, above) · the m7 surface (suites green in this log's runs — web 282, serve 13; the wire contracts are byte-identical, and re-running them against the SQL-backed stack is Exit's OWN item, still open). What remains is Mike's alone: the walkthrough on the staging stack as a real person — the chain live without reload, a logged-in user acking a live-feed violation (username on the audit lane, canonical sha unchanged, bell decrements), the broker-kill drill output, sha256 before/after, the walkthrough screenshots named `milestone-8-app_*` in `assets/`, and the sign-off line. The headless CDP drivers' shots (T2/T4/T5) are drill evidence, NOT walkthrough shots — those stay reserved for the sign-off.<br>**Sign-off (2027-01-01, Mike):** Mike's word: "commit the changes and the milestone is signed off". The walkthrough's evidence rides assets/ — the re-taken T3 trio (login card · signed-in surface · ack/resolve) and the device-details trio, Mike's, 2027-01-01 — wired into the README's Gate-shots section; the T2/T4/T5 drill shots stand as drill evidence, as named. The canonical sha re-verified `b828439a…` (263 lines) at sign-off — this round wrote no log. The named follow-up seams stand as seams: flagged, not built, not closed by this sign-off. |
| Post-review hardening — the code reviews | 2027-01-01 — **signed off (Mike), with the milestone** | Two independent reviews of the m8 code (backend `769200d^..HEAD`; frontend, the m7 tree) triaged; the critical/high findings implemented, each behind a regression test. The lock-race test is mutation-verified: it fails without the lock and passes with it.<br>**Backend:** (1) **the login race closed** — the roster-fetch→mint for AUTH_LOGIN_PATH/AUTH_LOGOUT_PATH now runs under the SAME `_WRITE_LOCK` as user writes: a remove cannot land between a login's fetch and its mint (a blocking-roster-provider test pins it; without the lock the write lands mid-login). (2) **revoke-on-user-write — the T3 session-invalidation seam DISCHARGED** — remove/rename on `/v1/users` kills the departed user's live tokens WITH the write, under the same lock (rename revokes the OLD name; the new name starts from a fresh login — a rename never resurrects a session); `revoke_for_user()` + a username→token index; socket-level e2e tests (remove → named 401 "revoked at"; rename → old name dead, new name logs in). (3) **TTL** — `SESSION_TTL_SECONDS = 12 h` (`ttl_seconds` ctor param); the deadline is stamped MONOTONIC at mint; `resolve()` gains **"expired"**; the edge answers a NAMED 401 (quoting no lifespan number it does not own); tombstones older than a full lifespan sweep at the next mint (a token dead longer than a session could ever live is indistinguishable from one never minted — the set stays bounded, no background thread); an unparseable tombstone stamp is KEPT, never swept. (4) **casefold** in the lockout guard's level check — "Engineer" no longer dodges the last-engineer rule (usernames stay exact-match). (5) **stamps compare as INSTANTS, not strings** — the bridge validates ts at the door (unparseable → malformed BY NAME, nothing lands: "zzz" can no longer pin a metric forever by outranking every honest stamp); store AND hub compare parsed instants (naive → UTC); same-instant ties don't overwrite; an older instant whose string sorts higher is ignored. (6) **the SSE bearer death-check** — the stream re-resolves its bearer on every wake (an event or the 15 s keep-alive) and closes when the bearer answers "revoked" or "expired"; "unknown" (a static token, or a tombstone past the sweep) KEEPS the stream; static lanes run exactly as before. "Closes" means the SOCKET closes (`Connection: close` + the connection flagged) — an EOF EventSource sees and reconnects on; a handler that merely returned would leave the browser in a silent stall, the one failure mode the death-check exists to prevent. (7) the dead `SESSION_SECRET` deleted from `.env.example` + the config test (nothing reads it; tokens are `secrets.token_urlsafe`).<br>**Frontend (the m7 tree):** (1) **the refusal screen's sign-out rides the revocation path** — a 403 is authenticated-but-denied: the token is STILL ALIVE at the edge; a local-only signOut left a live bearer behind. The way out now calls `logout()`; an unconfirmed sign-out is NAMED on screen (the hint carries the edge's own words) — never pretended away. logout()'s three honest arms are pinned (they were not before). (2) **`me()` validates its answer field by field** — the SAME discipline as `login()`; a malformed 200 is a named failure, never a role set from undefined. (3) **`getJson` carries the envelope `detail`** — ONE extraction shared with postJson; this DISCHARGES the T3-line seam ("pinned, do not fix casually" — the pin is updated WITH the fix): the refusal screen renders the edge's own words verbatim on GET refusals too. (4) **`throughputTicks` honest-empty guard** — unreachable in production today (the fold lands buckets+1 points), but the module's contract is honest-empty and the crash on the empty arm was the one lie left in the chart (mutation-verified). (5) the `.bell-error` CSS comment now matches ruling `1dcd697` — the CODE follows the ruling (a refused scan deactivates the bell; the edge's words ride the tooltip); the comment was the pre-ruling design.<br>**Flagged, not built (follow-ups):** the oeeTile zero-substitution nit · the logout double-click guard · the backend triage's SKIPs (#13 fail-closed note_death · #10 paho sync writes · #11 the query-string token · #12 NULL placement_id) — recorded in the review triage, not built without a named scope.<br>**Suites + gates:** every backend suite green under `uv run pytest` · the web suite green under `node --test` · `tsc --noEmit` clean · `vite build` clean · canonical sha `b828439a…` (263 lines) verified — this round wrote no log (tests only).<br>**For Mike:** the credential seam (username-only login) — the backend review's CRITICAL #1; the roster IS the gate until credential infrastructure exists, and building it is a scope addition (Open decisions #10). **(Resolved 2027-01-01 — Mike's answer: build before Exit; built — see the credential-seam row below.)** The two discharged T3 seams above changed signed gate behavior — recorded here, flagged for Mike's awareness.<br>**Sign-off (2027-01-01, Mike):** covered by the milestone sign-off — the findings stand closed as built; the flagged-not-built follow-ups stand as named seams, not open work. |
| Credential seam — Open decision #10 | 2027-01-01 — **signed off (Mike)** | Mike's answer to Open #10: build before Exit (backend review CRITICAL #1 — username-only login). The seam named in `session.py`'s docstring at T3's build is CLOSED; the docstring rewritten to say so.<br>**Storage — the sidecar, never the lane:** `credentials.json` sits BESIDE the store, its path derived from `--db` (never split, no separate flag — one database, one credential file). Schema `"credentials/1"`; a MISSING file is the honest empty state (no error — nothing has been set yet); a corrupt file, unknown schema, or malformed record is an ERROR → login and every user write refuse 503 BY NAME (the edge never authenticates blind against a store it cannot read). NOT the roster (the roster is identity, not secrets), NOT the audit lane (append-only forever — a credential there could never be taken back), NOT the SQL mirror (same discipline).<br>**Hashing — stdlib, no new dependency:** scrypt via `hashlib` at the OWASP 2024 floor (N=16384, r=8, p=1, dklen=32), a fresh 16-byte salt per password (two users sharing a password share nothing); the record is self-describing — `scrypt$N$r$p$salt$dk` — so a future parameter raise never strands an old record; verification is constant-time (`hmac.compare_digest`) and ANY defect in a record (bad base64, absurd memory request, wrong algorithm, non-string) answers False — a corrupt store is a refused login, never a crash and never an allow. Atomic write (temp + replace): a crash mid-write never tears the store.<br>**Login:** the POST carries username AND password; three named 401s — "no roster user" (the roster gate), "no password is set" (the sidecar lagged or was hand-edited), "wrong password" (the credential did not verify) — one family, no username-existence oracle beyond what the roster gate itself already gives. No store configured, or unreadable → named 503. The static edge (no session layer) consults no credential at all — today's bytes, untouched.<br>**User writes under a session layer:** an `add` without a password is 400 by name (the edge creates no user who can never log in); gates run roster-state → credential-store → password-presence → lockout, in that order. The sidecar FOLLOWS the landed record under the SAME `_WRITE_LOCK`: add stores the hash, rename MOVES the record (the person kept the password), remove DROPS it (no orphaned hash outlives the user it named). The plaintext is re-extracted from the request body in the handler — it never rides the record, the lane, the mirror, a response, or an error message (pinned e2e: the lane and the sidecar on disk are scanned for the plaintext after the write). A sidecar write failure AFTER the lane lands is a named 500 — the lane is the truth and cannot un-land; the named failure says the roster moved and the credential did not, and the record can be reconciled by hand or by a re-add.<br>**Web (the m7 tree):** the login card carries a password field (`type="password"`, `autocomplete="current-password"`, one new locale key); `login(username, password)` is the only transport; the edge's refusals render verbatim (the card's standing rule); the password is used once — never stored, logged, or re-sent. Transport tests pin the body shape, the refusal passthrough, and the malformed-answer discipline (the same boundary contract as `me()`).<br>**Dev loop:** `run/dev.sh` was riding the old contract — its first-run bootstrap added `dev` WITHOUT a password, which the edge now refuses by name (the dev loop could not bootstrap at all post-seam). The bootstrap now carries a password (`M8_DEV_PASSWORD`, default a loopback placeholder like the dev tokens — never a secret); the README's How-to-run names the dev credentials and the reset recipe; a roster predating the seam answers the script's named warning (pointing at the reset) instead of a silent broken login.<br>**Suites + gates:** every backend suite green under `uv run pytest` · the web suite green under `node --test` · `tsc --noEmit` clean · `vite build` clean · canonical sha `b828439a…` (263 lines) verified — this round wrote no log (tests only); SQL never replaces it.<br>**Flagged, not built (follow-up seams):** password CHANGE (an add stores the hash; there is no rotate path yet) · login RATE-LIMITING (named 401s are an oracle of a sort at scale — the lockout is the production answer) · TLS (the PoC runs plaintext loopback; production needs a certificate story). None built without a named scope.<br>**For Mike:** the scope addition Open #10 approved, built and tested; the signed T3 gate's behavior changes here are the login contract (username-only → username+password) and the user-write contract (add requires a password) — flagged for his awareness alongside the hardening row's two discharged seams.<br>**Sign-off (2027-01-01, Mike):** the scope addition is approved, built, and signed with the milestone; the flagged follow-up seams (password change · login rate-limiting · TLS) stand as seams. |

---

## Next

1. ~~**Mike's sequencing nod**~~ — **given 2026-12-31**: m8 starts now
   (Exit-first recommendation overridden; the Exit evidence rides the
   m7 tree's artifacts and is untouched).
2. ~~**Then the cluster in order: T1 → T2 → T3.**~~ — **the cluster
   landed 2026-12-31**: T1 · T3 signed off (Mike) · T2 signed off
   2027-01-01.
3. ~~**T4 ships independently** any time after Exit~~ — **shipped,
   relocated into the rail on Mike's review call, signed off
   2027-01-01**.
4. ~~**T5 rides the infrastructure touches**~~ — **shipped and signed
   off 2027-01-01** (entry 1,331.72 kB → 154.25 kB).
5. ~~**Nothing gets coded before the nod**~~ — the nod was given
   2026-12-31; the build landed.
6. **The milestone is signed off (2027-01-01, Mike).** What stands
   after it are named seams, not open work — the verification log's
   flag lines carry them: password change · login rate-limiting · TLS
   (credential seam) · the NCMD rebirth seam (T2) · the rail's second
   throughput section · the backend triage's SKIPs and the two nits
   (hardening). None is built without a named scope.

*Sources: `milestone-7-app/MISSION.md` — the Milestone 8 pickup brief
(2026-12-30) + Mike's recorded rulings · `milestone-7-app/REPORT.md`
(Scotty's re-review, ✅ Ship it) · `ROADMAP.md` §3 (the Sparkplug
decision) · m1 `store.py`/`schema.sql` (the SQL projection pattern) ·
m3 `lifecycle.py` (the Sparkplug discipline) · m6 `deploy/` (the gateway
+ dev broker).*
