# MISSION — milestone-7-app · "The Operator Surface"

> **Source of truth for the build.** Consolidates `DRAFT.md` (the roll-up of
> all six prior milestones) and `DESIGN.md` (the UI concept catalog from the
> Nexus Edge survey) into phases, gates, and exit. Closes ROADMAP gap #7 —
> *"No operator workflow. Alarms and findings exist, but who sees them, in
> what UI, with what escalation path?"*
>
> Every gate is verified against explicit criteria with tool output or Mike's
> sign-off before it closes. **Never self-certify.**
>
> **Status (2027-01-01):** O1–O7 + the Exit are **signed off** (Mike) —
> evidence per gate in the verification log. Q1–Q8 were decided during
> the build (shipped outcomes below). The post-gate rulings are built too:
> #12 datatype inference (`74edefb`), the live feed (`2b30c40` + `924698e`
> + `4c9413f`), and the `_cap` tail-keeping fix — evidence in the
> verification log's last row, live-stack smoke green. The UI_REVIEW
> roll-in (2026-12-30) is mapped in its own section below; Mike's
> same-evening response is recorded there, the dead top-level side-nav
> entries are removed (`8969b4a`), and the logo placeholder shipped
> (`6fcd4e4`). The roll-in and every flagged decision are closed out
> (P2 pills `8b154f2` · `SIM-` chip `e961d54` · recipient dropdown
> `69e7ee9` · flags #2/#8a closed, #3/#8b → m8, #6 parked, #7 accepted),
> and the fresh-boot WIP/TP/gate gap is fixed (`af4f0bb` — boot-time
> history seed + append-only merge, verified live). Everything deferred
> to milestone 8 — SQLite, MQTT/Sparkplug, login, the KPI fulfillment
> fold, file-driven floor plans — is described in the **Milestone 8
> pickup brief** below — milestone-8-app (T1–T5) picked it up. Nothing
> is left for m7: the sign-offs, the Exit walkthrough (staging picked —
> the live-feed ack path), the README row, the sim retest, the O7 PNGs,
> and the windowed-throughput ruling are all closed (Mike, 2027-01-01) —
> this leg is superseded by milestone-8.

---

## Mission

Make the twin **the thing operators actually watch.** Six milestones built
the backend, the log, the API, the sim lane, and the hardening. This one
builds the *surface*: an operator-facing web app over the existing read-only
`/v1/` stack, using the plant-dashboard UI paradigm — not an engineering
tool. A non-technical employee, scoped to their role, reads plant state,
sees alarms, and resolves a finding **without an engineer in the room.**

**Naming guard:** the plant is never named — only *"Food Processing Plant."*

**Stance:** the UI is just another consumer of `/v1/`. If a surface needs a
new backend capability, that's a scope change to flag — not a build step.
DESIGN §12 already passed this test: every cataloged UI concept maps to an
artifact the backend computes today.

---

## Relation to prior milestones (inherit, don't rebuild)

| From | What this app inherits |
| :-- | :-- |
| **m1** (M1–M4) | The 12-step order-to-cash core, lineage, quality gates, watchdog findings — the data behind orders/traceability/findings surfaces |
| **m2** (N1–N4) | The Babylon.js 2D floor, layout-as-data, motion contracts, jitter SHA parity, panels-as-pure-functions-of-(events,t), scrub/LIVE — the floor package is a *lift*, not a rewrite |
| **m3** (L1–L5) | Health doc (gap trichotomy), perception provenance, camera-as-sensor — the health/observability surface |
| **m4** (C1–C5) | `/v1/` API (RBAC at edge), `policies.json`, machine states, KPI folds, alarms, `hierarchy.json` — the entire data path |
| **m5** (S1–S4) | Sim lane (`source:"sim"`, `SIM-` ids), plan-vs-actual deviation, ADVISORY recs, sacred-log sha gate — the lanes surface + the O4 write gate |
| **m6** (R1–R5) | Gateway authn/authz, observability, snapshot/retention, schema versioning — where the web build is served and where denial logs land |
| **hello-worlds** | `babylonjs-hello-world` web shape (Vite+TS, zero-dep `node --test`); `erp-hello-world` grounded-ask citation rule |

---

## Grounding already recorded (don't re-litigate)

- **The canonical log is sacred.** sha256-gated. The UI's *only* writes
  (ack/resolve) are recorded in the audit lane; the log is byte-identical
  after (O4 gate, m5 precedent).
- **RBAC is enforced at the edge.** `policies.json` decides what `/v1/`
  returns. The UI renders *only* what arrives — absent, not hidden (O3).
- **Motion-honest.** Values come only from state; nothing is fabricated,
  nothing is decorative that isn't derived (inherited from m2/README).
- **ADVISORY only.** Recommendations, findings, and AI answers suggest; a
  human approves; nothing executes against the plant (m5 + erp P4).
- **Read-only projection.** The twin never writes back to the ERP. Always.

---

## Non-negotiables (inherited + new for this leg)

Inherited: sacred log · edge-enforced RBAC · motion-honest · ADVISORY-only ·
read-only to ERP · plant never named.

New for milestone-7 (from DRAFT §3–4 + DESIGN §1):

1. **One data path.** UI → gateway → `/v1/`. The web app imports no backend
   module, holds no data of its own, and never bypasses the edge.
2. **The shell knows no domains.** Nav, cards, panels, and popups are
   *registered* by packages; the shell renders the registry and nothing else
   (O1 import-graph test enforces this).
3. **Progressive disclosure is the anti-clutter rule.** The dashboard stays
   calm (KPI strip · floor · status cards · one table). Every deep dive —
   lists, timeseries, config, sims — lives in a **pop-up** or a **side-nav
   sub-menu**. One list + one timeseries + KPI readouts per pop-up, never
   more (DESIGN §4).
4. **One clock.** Scene, panels, and charts share one timeline; scrub bar +
   LIVE toggle; every chart carries a now-marker (DESIGN §5).
5. **Lane honesty.** The physical/sim lane is *named* at all times — SIM
   badge on the switcher and the simulator page. A sim view that looks
   physical is a lie (O6).
6. **i18n from day one.** Per-package `locales/`, shell strings externalized,
   missing-key test fails the build (O1). Cheap now, painful later.
7. **The only UI writes are human-approved.** Alarm/finding ack + resolve,
   recorded in the audit lane. Everything else is read or advisory (§8).

---

## Entity map (fixed — never improvise mid-project)

```
milestone-7-app/
├── MISSION.md                      # this document — build source of truth
├── DRAFT.md                        # roll-up of prior apps (input, kept)
├── DESIGN.md                       # UI concept catalog (input, kept)
├── README.md                       # what this app is + how to run it
├── pyproject.toml                  # uv; backend glue only (pytest dev dep)
├── src/milestone_7_app/
│   ├── __init__.py
│   └── serve.py                    # static server for web/dist — proxies NOTHING
├── web/                            # Vite + TypeScript (babylonjs-hello-world shape)
│   ├── package.json                # test = zero-dep `node --test tests/`
│   ├── vite.config.ts              # dev proxy: /v1/ → m6 gateway; bearer injected here
│   ├── index.html
│   └── src/
│       ├── main.ts                 # bootstrap: 3 GETs, a render, an error state
│       ├── api/
│       │   ├── client.ts           # the ONLY data path — every byte shown comes through here
│       │   └── sim.ts              # /v1/sim adapter — scenario menu + deviation folds
│       ├── shell/
│       │   ├── shell.ts            # header, sidebar nav, KPI strip, doorway tab row (DESIGN §2)
│       │   ├── bell.ts             # alert badge — package counts, fails closed on any error
│       │   └── popup.ts            # pop-up primitive — the standard anatomy (DESIGN §4)
│       ├── kpi.ts                  # KPI strip tiles — read straight off /v1/kpis
│       ├── doorways.ts             # the tab-row doorway set (DESIGN §3.2 + §7)
│       ├── perception.ts           # perception-health panel readers (the m3 trichotomy)
│       ├── lane.ts                 # lane mailbox (O6) — setLane/selectScenario/onLaneChange
│       ├── scope.ts                # scope mailbox (O5) — which object the AI panel is bound to
│       ├── format.ts               # display formatting only — chrome, not domain
│       ├── styles.css              # shell chrome only — calm, dense, no decoration
│       ├── registry/
│       │   ├── registry.ts         # the shell's ONLY knowledge of packages
│       │   └── roles.ts            # rights ladder + can(role, cap) — Viewer/Operator/Engineer
│       ├── charts/
│       │   └── grammar.ts          # DESIGN §5 — one grammar, every chart in the app
│       ├── i18n/
│       │   └── index.ts            # t() + missing-key guard (build-time, O1/O4 lesson)
│       ├── locales/
│       │   └── en.json             # shell strings; per-package strings land with packages
│       └── packages/
│           ├── floor/              # O2 — the m2 lift: floorplan, motion, position/jitter, panels
│           ├── orders/             # O2 — Orders doorway + P8 traceability
│           ├── alarms/             # O4 — bell counts, P9, P5, P7, Logs surface, decision POSTs
│           ├── quality/            # O5 — the fold's surface: banded charts, verdict counts
│           ├── insights/           # O5 — ask pop-up, per-object AI panel, ADVISORY recs
│           └── simulator/          # O6 — sim menu + what-if report
├── tests/                          # pytest — backend glue only
│   └── test_serve.py
├── web/tests/                      # zero-dep node --test — 20 test files + 2 oracle JSONs + fixtures
├── assets/                         # gate screenshots (milestone-7-app_o*.png); Exit series lands here
└── run/                            # dev.sh (twin :8799 + gateway :8798 + Vite :5173) + audit.jsonl
```

**As-built (reconciled 2026-12-29).** Differences from the original plan:
the lane/perception/scope/doorways chrome lives at the `src/` root as shared
mailboxes rather than inside packages; `packages/simulator/` replaces the
planned `packages/lanes/`; locales live at `src/locales/`, not `i18n/locales/`;
`types.ts`/`breadcrumb.ts`/`header.ts`/`theme.css` were absorbed into
`client.ts`/`nav.ts`/`shell.ts`/`styles.css`. The discipline is unchanged:
one data path (`api/`), a registry the shell knows nothing else about, and
one pop-up primitive every pop-up uses.

**Re-reconciled 2026-12-30 (UI_REVIEW roll-in).** `nav.ts` followed the
absorbed files out of the tree (`8969b4a`): the sidebar hierarchy fold
went with the inert `/v1/hierarchy` node list it fed — the O7 devices
tree (layout + placements + telemetry) is the sidebar now; the hierarchy
doc still rides the footer version badge. Web tests: **20** files.

**Backend glue is deliberately tiny.** `serve.py` serves the built bundle
statically and proxies nothing; the dev loop (`run/dev.sh`) runs the real
topology — twin + gateway + Vite. The app adds no backend capability — it
consumes `/v1/`.

---

## Phase gates

One idea at a time. Each gate closes only against explicit criteria — tool
output or Mike's sign-off, never self-certification. The `Lands` line ties
each phase to the DESIGN.md catalog so nothing gets built twice or lost.

### O1 — The shell knows no domains

**One idea:** chrome + data path, zero domain logic.

*Lands:* DESIGN §2 (shell), §6.1 health panel (perception), dashboard
skeleton with tab-row doorways (registered empty), i18n.

- [ ] Shell renders sidebar nav, KPI strip, and hierarchy navigation from
      `/v1/` + `hierarchy.json` — **no hardcoded plant data** anywhere.
- [ ] **Shell imports zero domain packages** — an import-graph test asserts
      it; a violation fails the build.
- [ ] i18n scaffold live; a missing-key test fails the build.
- [ ] Health trichotomy panel renders the m3/m6 health doc: gaps named with
      duration, stale schema visible (version badge), never guessed.
- [ ] Alert bell, lane badge, and role switcher render as **placeholders**
      (wired in O3/O4/O6) — present but inert, so the shell is complete.
- [ ] Pop-up primitive (`shell/popup.ts`) exists with the standard anatomy
      (header icon + title + close · optional tab row · body), unpopulated.

*Evidence:* import-graph test green · `curl` of the `/v1/` shapes the shell
consumes · missing-key test fails on purpose, passes with the key · screenshot.

### O2 — The floor and its detail (the factory-shadow surface)

**One idea:** the calm dashboard — floor, cards, table — and the pop-ups its
clicks open. This is the screen Mike likes in the webm, rebuilt on our data.

*Lands:* DESIGN §3 (KPI strip already O1; floor, status cards, batches
table), §4 P1/P2 (+ P3/P4 as registry instances of the same pattern), §5
chart grammar, orders package, tab-row doorways Orders + Traceability.

- [ ] Floor renders from layout-as-data; units move from events; **jitter
      contract byte-identical to m2** (parity oracle green against m2 output).
- [ ] Panels are pure functions of (events, t): **same t → same frame
      twice** (scrub-safe, diff of two renders at one t is empty).
- [ ] Charts use the §5 grammar: solid actual · dashed plan · horizontal
      dashed limit lines (alarm thresholds) · zero line · vertical now-marker
      · always-visible legend · 00–24 h shift axis.
- [ ] Status cards + batches-in-work table render from `/v1/` — plain-language
      rows, entity ids on hover/click, never on labels.
- [ ] **P1** unit pop-up (Status/Model/Map tabs; KPI readouts + timeseries
      with limit lines) and **P2** line pop-up (floor + callout pills with
      ▲ alarm triangles + station legend + KPI grid + bath table) open from
      floor/card clicks. P3/P4 are registry instances of P2's pattern.
- [ ] **P8** traceability pop-up (lot cards + Step/In/Out/Details trace)
      opens from an order click; Orders + Traceability tab doorways live.
- [ ] Remaining tab doorways (Efficiency, Utilisation, Maintenance,
      Consumption, Event log) registered but empty until O4/O5/O6.

*Evidence:* parity-oracle output vs m2 · double-render diff at one t empty ·
screenshots of P1, P2, P8 · a click-through recording of floor → pop-up.

### O3 — Roles are enforced at the edge, absent not hidden

**One idea:** the same shell, different truths per role.

*Lands:* DESIGN §2 (role switcher), §6.9 (rights-ladder vocabulary),
`registry/roles.ts`.

- [ ] Role switcher (header) changes visible cards/panels per
      `policies.json` — without a page reload lying about it.
- [ ] Unauthorized surfaces are **absent from the API response**: a test
      asserts the Viewer-role response lacks Engineer-only fields, and the
      UI renders only what arrived.
- [ ] Denied calls are logged at the gateway (m6 authn path) — not silently
      dropped.
- [ ] Rights ladder Full > Configure > Control > View > Service maps to our
      shipped roles (Q1 PROPOSED: Viewer / Operator / Engineer).

*Evidence:* role-switch demo (screenshots or short recording: Viewer vs
Operator vs Engineer, same clock) · gateway denial-log entry · edge-
enforcement test green.

### O4 — Alarms are the only writes, and the log stays sacred

**One idea:** the bell, the list, the ack — and the sha256 proof nothing
else happened.

*Lands:* DESIGN §4 P9 (notifications modal), P5 (maintenance doorway), P7
(event-log doorway), §11 (alert language), §8 (write surface).

- [ ] `alert.raised` → bell badge counts (green/amber/red) + alarm list with
      severity tabs (Active / New / All), source filter, search.
- [ ] **Ack/resolve is human-approved**, recorded in the audit lane (Logs
      surface: actor avatar, "As" column, auto-vs-human).
- [ ] **Canonical log sha256-identical after ack** — the m5 sacred-log gate
      holds through the UI's only write. This is the phase's hard proof.
- [ ] P5 maintenance doorway (Now red / Soon amber / Planned grey task
      groups) and P7 event-log doorway (canonical projection, plain-language
      rows) live from the same alarm/state data.
- [ ] Mute/snooze deferred (Q7 PROPOSED: ack + resolve only for m7).

*Evidence:* sha256 of canonical log before/after an ack — **identical**,
pasted in the verification log · audit-lane row visible in the Logs surface ·
ack-flow screenshot (bell → modal → ack → badge decrements).

### O5 — Insights cite, or they don't render

**One idea:** the "why" layer — findings, gates, and ask-the-factory, every
claim traceable.

*Lands:* DESIGN §10 (per-object AI panel), §12 (erp P4 grounded ask),
quality package, findings panel.

- [ ] Ask-the-factory answers **cite events that resolve** — clicking a
      citation lands on the log line (erp P4 rule, enforced).
- [ ] Findings panel cites evidence lines; **an uncited claim is blocked**
      (test: a claim without a citation fails to render).
- [ ] Per-object AI panel opens scoped to the clicked object with a
      pre-seeded prompt ("Analyse the state of X now: what works, what is
      off and why") + "Open in AI Assistant" seam (the full page is later).
- [ ] Recommendations stay **ADVISORY**; approval lands in the audit lane;
      nothing executes.
- [ ] Quality package: gates + pass rates fold from m1 M2 results
      (spec bands as chart limit lines).

*Evidence:* citation-resolves test · blocked-uncited-claim test · AI-panel
screenshot · an advisory approval visible in the audit lane.

### O6 — The lane is named, always

**One idea:** physical and simulated side by side, and the UI never lies
about which is which.

*Lands:* DESIGN §2 (lane badge), §6.4 (simulator page), §5 (plan curve from
m5 deviation).

- [ ] Lane switcher toggles physical/sim on the **same `/v1/` endpoints**
      (query param) — one clock, one surface, two lanes.
- [ ] Sim view **names itself**: SIM badge on the switcher and on the
      simulator page; sim events carry `source:"sim"` / `SIM-` ids end to
      end (m5 discipline, visible in the UI).
- [ ] Simulator page: per-source ON toggles, group/status filters, Live
      badge — the m5 data-factory scenarios' control surface.
- [ ] What-if report (bottleneck · machine-down · demand spike ·
      plan-vs-actual deviation · named faults) opens in the UI as a pop-up.
- [ ] P1's dashed plan curve gets **real** plan-vs-actual data from m5
      deviation folds (not a placeholder).

*Evidence:* physical-vs-sim screenshots (badge visible in both) · sim event
tagging spot-check · what-if report open in UI · deviation curve screenshot.

---

### O7 — Devices are onboarded by a human, not by a config file

**One idea:** Sparkplug NBIRTH makes a device *known*; the Engineer makes it
*placed and configured*. Discovery proposes, the human disposes, and the log
records both halves.

*Lands:* the production-readiness bundle Mike approved 2026-12-29 after the
DigiTwin-platforms survey (NBIRTH registration, edit-mode placement, sensor
profiles, alarms-as-data, users menu). The backend half is Mike-approved
scope changes, flagged here per the perception-health precedent — the twin
stays read-only; every write terminates at the gateway's audit sidecar.

- [ ] **Discovery without typing topics.** NBIRTH/DBIRTH-derived devices
      appear in an *Add device* dialogue (edit mode): newest-discovered on
      top, assigned devices pinned at the bottom. Sparkplug carries metric
      names + datatypes, so read primitives (float/int/str/bool, snapshot)
      are auto-detected at discovery — the user binds metric → primitive,
      never types a topic.
- [ ] **Placement on the floor.** Click a discovered device → click a spot
      → snap to the raster grid. The placement record stores the *point*;
      the room is **derived** by containment in the zone extents (one
      source of truth — position and room can never disagree). Zone extents
      live in the placements doc, **not** `zones.py`: the layout contract
      is byte-pinned to m2 by the parity oracle and must not move here.
- [ ] **Config pop-up on the icon.** Click the placed device's floor icon →
      pop-up: allowed ranges, alert schedule, severity tiers, duration
      debounce — flat JSON in the TB alarm-condition shape, no rule engine.
- [ ] **Side-nav rebuild (Mike-approved 2026-12-29).** The freeze is
      lifted: Mike's review "might only add on top" of the general idea,
      which is the approved foundation — rooms fold closed → click a room
      → its sensors with live readouts → click a sensor → read-out
      visualization. The nav stays data-driven (hierarchy + placements +
      telemetry); the review may still add on top.
- [ ] **Profiles as user-authored data.** `profiles.json` in the repo:
      users create their own profiles from the primitive set. Write
      primitives (button/switch/slider) are accepted by the schema but the
      actuation path is **gated and not built** — see scope notes.
- [ ] **Alarms as data.** `alarms.py` consumes the rule doc with the same
      pure-fold discipline it uses today; `WIP_AGE_LIMIT_MIN` and friends
      become declared rules (severity tier + duration + schedule window),
      not Python constants.
- [ ] **Derived readouts carry `inputs_used`.** Every derived event states
      the inputs it was folded from, beside its outputs — provenance for
      the reasoning agent (opentwins worker pattern).
- [ ] **Users menu.** Username per auth level (Viewer/Operator/Engineer,
      bound to the gateway subject), add/delete/rename, notification option
      **deactivated** (no notifier yet). Alert rules pick a user or group
      from a dropdown. This also **settles O3's open subject-mapping
      question**: users.json is the binding between UI roles and
      policies.json subjects. Read path: users ride the `/v1/devices` doc
      — no separate `/v1/users` route was added (flagged; the split is
      trivial if Mike prefers it).
- [ ] **Room co-membership as a fold.** The "temp sensor reads odd → check
      its siblings in the same room" correlation is a pure fold over
      placements + telemetry, never a second store.
- [ ] **Config writes are optimistic.** Placement/config events carry
      `base_version`; a stale base is rejected naming the current version.
      No lock, no queue — both writes stay in the log, the second is told
      it was stale.

*Evidence:* placement round-trip (point → derived room → snap grid) ·
NBIRTH → dialogue → place → configure chain live via CDP · sha256 of the
canonical log identical after a config write (writes land only in the audit
sidecar) · stale `base_version` rejected live · profile-validation +
rule-doc tests · screenshots `milestone-7-app_o7_*`.

**Scope changes (Mike-approved, 2026-12-29):** (1) m4 `read:devices` read
route (discovered + placed + profiles) — own action, default-deny,
contractor's narrow grant NOT widened; (2) gateway `write:devices`
(placement + config), held by the ops subject, appended to the audit
sidecar like alarm decisions; (3) m4 `alarms.py` rule-doc consumption;
(4) `users.json` at the repo data tier; (5) gateway `write:users`
(user add/delete/rename — the users menu's write path, same
audit-sidecar pattern, held by ops); (6) the NBIRTH discovery emitter —
a plant-side CLI appending `device_discovered` records to a discovery
sidecar the twin reads via `--discovery-log` (same optional-stream
discipline as `--energy-log`; committed logs are never rewritten).
Users ride the `/v1/devices` doc — no separate `/v1/users` route.

**Deferred / flagged (named so they don't leak in):** TB-style node-script
readout engine (unit conversion + cross-station sums ride the pure folds
as profile-level derived fields; a Grafana/Zabbix datasource is a later
seam) · notifications (notifier deactivated) · **write-primitive
actuation** — a switch that writes a setpoint to a real sensor is the
control plane, the one place this stack says no by construction; the
schema accepts it, the write path needs its own explicit approval ·
ack-lifecycle re-review (Mike hasn't reviewed it yet) · `base_version`
kept as a one-field ceremony, droppable on Mike's word · the discovery
emitter ships synthetic births for the live chain; a real Sparkplug
bridge (or a sim scenario) is the production source, named here so it
does not leak in.

---

## Exit test (whole app) — the non-technical walkthrough

**One idea:** prove it works for the person it's built for.

- [ ] A **shop-floor supervisor persona** (Q8) runs one full shift: reads
      plant state, sees the alarms, resolves **one finding** — *without an
      engineer helping.* If they need one, the gate fails and we fix the UI.
- [ ] Orders · quality · perception · alarms · insights · lanes all wired
      and visible per role (the Exit is where every package proves it
      landed).
- [ ] The walkthrough is **motion-honest**: every value on screen comes from
      state; nothing fabricated, nothing decorative-but-fake.
- [ ] Mike's walkthrough screenshots land in `assets/` (series media), named
      `milestone-7-app_*`.

*Evidence:* walkthrough recording or screenshot sequence in `assets/` ·
Mike's sign-off line in the verification log.

---

## Success criteria (whole app)

The twin is **the thing operators actually watch**: a non-technical employee
completes a shift review unaided; the sacred log survives the UI's only
write byte-identical; every surface is role-scoped at the edge and lane-honest
in its naming; and the app stands on all six prior milestones — lifted, not
rebuilt — adding no backend capability it didn't already have.

---

## Out of scope (later seams — named so they don't leak in)

From DRAFT §7 + DESIGN §13. These are *seams*, not oversights:

- **Dashboard builder UI** — registry-driven dashboard only (Q3); the visual
  folder/card editor (DESIGN §6.7) is later.
- **Full AI Assistant page** — conversation history, quick-start grid,
  scheduled runs. The per-object AI panel (O5) is in; the page is later.
- **Camera video feed serving** — perception's health trichotomy panel (O1)
  is in; a video/snapshot pipeline through the gateway is a seam.
- **Admin sub-menus** — Nodes, Devices, Communication (Buses/Frames/
  Interfaces), Processes, Library, Service settings, Users/Roles CRUD
  (DESIGN §6). Engineer surfaces; the Exceptions that ship early: the
  simulator page (O6) and the Logs/audit surface (O4).
- **Threshold/setpoint editing UI** — DESIGN §9 patterns inform how limits
  are *displayed* (limit lines, severity colors); editing is twin-self
  governance, later.
- **MCP token management** + external agent access (DESIGN §6.7).
- **Guest conversation-retention settings**; **weather integration**.
- **i18n beyond EN** (Q5) — the scaffold ships in O1, the translations later.
- **Virtual-to-physical, real ERP writes** — read-only projection, always.
- **Mute/snooze on alarms** (Q7) — ack + resolve only for m7.

---

## Open decisions — shipped outcomes + what's still Mike's

Q1–Q8 were carried as PROPOSED defaults into the build. These are the
outcomes that actually shipped (per the verification log); what's still
Mike's is at the bottom.

### Shipped during the build

| Q | Outcome |
| :-- | :-- |
| Q1 Roles | **Shipped:** Viewer=View · Operator=Control · Engineer=Configure on the DESIGN §6.9 ladder (`registry/roles.ts`). Inclusion reading (Engineer ⊇ Operator ⊇ Viewer) — confirm or flip is Mike's (O3 note). |
| Q2 KPI strip | **Shipped, corrected:** m4 folds **four** (OEE · cycle · WIP age · gate pass); energy is the **fifth**, added by Mike-approved scope change (virtual meter, `basis`="modeled") — "no new math" held for four, not five. |
| Q3 Dashboard builder | **Shipped as proposed:** registry-driven dashboard, no visual builder. |
| Q4 Sim-lane visibility | **Shipped as proposed:** lane pill for all roles; simulator nav gated `can(role,"sim:run")` → Engineer-only, absent-not-greyed. |
| Q5 Languages | **Shipped as proposed:** i18n scaffold live, EN only; the missing-key guard fails the build. (Code comment in `i18n/index.ts` cites "Q7" — should be Q5; cosmetic.) |
| Q6 Default mode | **Shipped as proposed:** LIVE on load, physical lane default; scrub + what-if available. |
| Q7 Alarm ack semantics | **Shipped as proposed:** ack + resolve only, recorded in the audit lane. Mute/snooze, deep links, bulk deferred; the "As" column is omitted (the log carries no actor field). |
| Q8 Exit persona | **Open — Mike's.** Shop-floor supervisor, one full shift, unaided (proposed default). |

### Flag ledger (from the verification log + the O7 evidence run + the 2026-12-30 session — every flag dispositioned; the gate rows below keep their as-of-the-time flags)

1. **O2 — P2 per-station temperature pills. RESOLVED (Mike's
   2026-12-30 ruling: option (a), built `8b154f2`):** P2 folds the
   layout's own rooms through the SAME telemetry fold (`stationTemps`):
   rooms with no series render a dimmed dash — never an invented number —
   and the note names the gap. No new data, no virtual stream; when
   station telemetry streams in, the pills light up from the same fold.
   Two regression tests pin the honest-empty state.
2. **O2 — Babylon `Culling/ray.js`. CLOSED (reviewed 2026-12-30):** the
   side-effect import is the documented Babylon idiom — the pure Scene
   ships a dummy `scene.pick` and `Culling/ray.js` registers the real Ray
   onto `Scene.prototype`; there is no value-import alternative that does
   the same job. Empirically proven at O2 (63 pickable meshes, correct
   pointer tracking, every pick missed until the import landed) and
   pinned three ways: the why-comment at the import site (`renderer.ts`),
   the reviewed comment in the import-graph gate's ALLOWED_EXTERNAL list,
   and the gate itself (any future unlisted external import fails the
   suite by name).
3. **O3 — subject mapping. DEFERRED to m8 (Mike's 2026-12-30 cluster
   ruling — rides the login push).** Roles are UI scope today; the edge
   decides via subjects (ops/analytics/contractor/auditor). The mechanism
   settled by O7's users.json (each user binds to one gateway subject);
   the real per-user subject swap at request time is the login cluster's
   session work (m8 brief item 3) — not built before it, honestly named
   until then.
4. **O4 — UI-path sha re-run. DISCHARGED (2026-12-29, live stack):** the
   smoke run acked `gate_failed:PROBE-0002#1` through a **real UI click**
   (bell → P9 → ack) with the canonical sha `b828439a…` verified unchanged
   throughout; audit lane grew by exactly one `ack` row. Evidence in the
   verification log's live-feed row. O4's gate sign-off stays Mike's; this
   pending item is done.
5. **O4 — m4 `_cap` HEAD quirk. FIXED (`2b30c40`):** `_cap` now keeps the
   **TAIL** (`rows[-limit:]`) — a growing append-only audit lane must not
   starve the LIVE tail of the newest rows (every capped surface is a
   replay view of recent activity). The truncated warning + the floor
   comment in en.json were rewritten to match; the old "serves oldest,
   truncates newest" truth it stated is gone with the quirk.
6. **O5 — `max_tokens` 1024. DISPOSITIONED (Mike's 2026-12-30 ruling):**
   stays 1024 for the milestone — the truncation is named, not hidden.
   The raise experiment (one-line change + second live call to re-prove)
   is parked in `milestone-7-app/TODO.md`, gitignored (verified via
   `git check-ignore`, `.gitignore:6`), to run after the coding session.
   **ADDENDUM (2026-12-31): the experiment RAN on Mike's go-ahead and
   the cap is now 4096** — 1024 (and, twice live, 2048) truncated the
   ask; 4096 completes it. VRAM measured flat across every cap; the
   change lives in the gateway constant, NOT the Strata backend (the
   bridge passes `max_tokens` through; the engine's own 1024 flag is
   vision-only). Full evidence + the O5 end-to-end re-proof: ledger
   entry 15. TODO.md deleted per its own end rule.
7. **O5 — AI panel docking. RESOLVED (Mike's 2026-12-30 ruling):** the
   17.5rem column is accepted — no restyle, no layout surgery. The
   deviation from DESIGN §10's literal right-dock stands, named here.
8. **O6 — simulator deviations. DISPOSITIONED in three parts:**
   (a) **`/v1/sim` route reading — CLOSED as by-design (2026-12-30):**
   the route is edge-owned and deliberately outside `ACTION_MAP` — the
   r1 drift test pins strict set equality with the twin's ROUTES, so it
   can never be mistaken for a twin route; `read:sim` rides the existing
   `"read"` prefix grants, policies.json untouched, contractor
   default-denied proven live. (b) **group/status filters + Live badge —
   deferred to m8:** the badge presumes a per-source lifecycle the
   read-only edge does not model; it lands with the MQTT/Sparkplug lane
   (m8 brief item 2) where sources have real state. The filters stay
   deferred (three groups over four rows — O6 note 2's reading stands).
   (c) **`SIM-` chip priority — BUILT (Mike's ruling, `e961d54`):** the
   `SIM-` id now leads the citation chip's face (the prefix names the
   lane at a glance); `shows · type` rides the tooltip; the id stays the
   drill-in reference.
9. **O7 — re-placement after `remove` was a dead end. RESOLVED (Mike's
   2026-12-29 ruling, built `a9fe277` + `be2d6da`):** `placement_id` =
   UUID is the floor item's identity — the gateway MINTS it on `place`
   (client-sent ignored), `move`/`config`/`remove` require a UUID-shaped
   one (400 otherwise). The version counter is per placement record:
   remove masks item AND history at fold time (the journal stays
   append-only), re-place is a NEW item with a fresh 0→1 counter — the
   409 dead end is gone by construction (the ruling's option (a)).
   **Consequence, named:** legacy writes without `placement_id` (the
   five O7 evidence records, written pre-enforcement) mask/skip and
   count in the doc notes — the demo floor re-places fresh rather than
   resurrecting them.
10. **O7 — `inputs_used` implemented nowhere. RESOLVED (Mike's ruling,
    built `e9dec55` + `9097fb6`):** placed records carry
    `inputs_used: [{line, action, version}]` — one entry per folded
    write, chain order; readings carry `inputs_used: [{line}]` naming
    the canonical line each reading folded from. Option (a): pure-fold
    addition in `fold_placements`/`read_devices`, gateway untouched;
    web types mirror byte-for-byte, P10's provenance reads
    `inputs_used[0].line`.
11. **O7 — `remove` edge-supported but not exposed. RESOLVED with #9:**
    P10 exposes Remove (engineer rung via `device:write`) with an
    always-visible warning naming both consequences — the item leaves
    the floor AND its history leaves the surface (the journal keeps it,
    append-only). The UUID contract above is what makes re-place safe.
12. **O7 — profile authoring is bind-only; datatype inference absent.
    RESOLVED (Mike's 2026-12-29 ruling: *"infer the type and don't have the
    user assign it manually. That is OK for the PoC — get this to work
    first"* = option (b), built `74edefb`):** the emitter accepts
    `name:datatype` specs validated against the primitive vocabulary; the
    fold INFERS the primitive at discovery — every metric carries
    `inferred` (null for legacy/unknown records), inference never creates a
    binding, legacy births fold exactly as before. P12 shows an
    "inferred {type}" chip on every row that carries one. What stays open:
    the `write:profiles` lane + profile editor pop-up (option (a)) — a named
    seam, not built; actuation stays gated either way. **The recipient
    tail — BUILT (Mike's 2026-12-30 ruling, `69e7ee9`):** P11's alert
    rules now pick recipients from a dropdown sourcing `doc.users` (the
    same mailbox P13 owns), with an `addRecipient` fold that dedupes,
    creates the key, and refuses malformed/missing-conditions in words;
    an honest-empty note when no users exist; and an inert note naming
    what the picker does NOT do — the notifier engine that would deliver
    is out of scope, the field records the intent and nothing more.
13. **UI_REVIEW conflicts — RESOLVED (Mike's 2026-12-29 rulings):**
    (a) **Timeline stays** — the LIVE toggle runs live on a looped input
    with observable failure modes; **BUILT** (`2b30c40` + `924698e` +
    `4c9413f`): the `m4-live` emitter (deterministic 5-step
    NOMINAL/DRIFT/RECOVERY cycle; drift fires a full probe verdict arc),
    the twin's `--live-log` (canonical + live folded under one contract,
    continuing line numbers, fingerprint over BOTH files, corrupt lane →
    last-good snapshot), and the UI's one clock (timeline + scrub + LIVE
    toggle). Evidence in the verification log's live-feed row. (b)
    **Display Name override in
    UI** — shipped: `names.json` seed + gateway `write:names` lane
    (`/v1/names`, set/clear, ops-only) + fold + pencil/inline override
    form on rooms and floor items (backend `0a436a4`, web `cdd0d4b`).
    A name is an OVERRIDE, never a rename: surfaces resolve
    `override ?? layout label ?? device id`; device names key by
    placement UUID, so a name dies with its item. Wire-smoked after
    the restart: set 201 · stale 409 naming the current version ·
    clear 201 · empty name 400 · canonical log untouched (263 lines) ·
    audit sidecar append-only.
14. **Scotty's post-milestone review — DISPOSITIONED (2026-12-31
    session; the race was the sole merge blocker — "fix these and I'll
    sign off"):** (a) **gateway write race — BUILT:** module-level
    `_WRITE_LOCK` spans fold → decide → `_record_decision`, released
    before `send_response` (no network I/O under the lock); `_handle`
    split into a thin router + `_decide_and_land`. Pinned by
    `test_concurrent_moves_on_one_item_land_one_and_409_the_other`:
    6 barrier-aligned rounds of two same-`base_version` moves → each
    round exactly one 201 (v2) + one 409 naming the winner's version.
    Verified with teeth: 3/3 failures with the lock removed, 5/5 passes
    with it. (b) **audit sidecar re-parse — BUILT:** stat-cache
    `(mtime_ns, size)` → fold result; safe because every fold runs under
    the lock and every append changes size. (c) **web sweep-up — BUILT:**
    `discovered_skipped` typed `number` (fold emits a count — devices.py:672);
    `inputs_used[0]` guarded (empty provenance renders the clock alone,
    never an invented citation); P11 notify picker's `status` declared
    before the closures that write it (TDZ fix; DOM position unchanged);
    floor placement 409 auto-refetches the doc through a new
    mailbox-only seam (`reloadDevicesMailbox` — no re-render, so the
    banner reporting the refusal survives and the next arm reads the
    CURRENT version), with an honest note when the recovery itself
    fails. (d) **stale test counts — FIXED by deletion:** exact figures
    dropped from both READMEs ("runners are the source of truth";
    pinning needs CI this repo lacks). (e) **O7 PNGs — DON'T TOUCH:**
    uncommitted by Mike's standing decision; Scotty's "git add them"
    overridden. (f) m4/m6 app READMEs still pin old counts (90/84) —
    noted, outside this review's scope, same treatment next time
    someone touches them.
15. **O5 `max_tokens` raise — RUN AND SHIPPED (Mike's 2026-12-31
    go-ahead; TODO.md retired per its own end rule):** the parked
    experiment ran against the post-update Strata engine. Verified
    BEFORE changing anything: (a) *still necessary, and it lives HERE* —
    the bridge (`strata-bridge/proxy.mjs`) is a pure passthrough (no
    max_tokens handling at all; it injects the API key, pipes the
    response), and the engine honors the per-request value: the
    instance's `--max-tokens 1024` belongs to the VISION component
    only; the text server carries no cap flag (`--max-context 131072`,
    `--kv int8`, `--kv-grow`). The engine update neither caused nor
    fixed the truncation — 1024 reproduced it verbatim (`finish_reason`
    "length", mid-sentence). No env/CLI override exists for the
    constant; the web never sees it. (b) *VRAM/latency* — VRAM measured
    FLAT at 23457 MiB (peak = floor) across four generations at
    1024/2048/4096 on the RTX 5090 Laptop: the int8 KV pool is pre-sized
    at load (`--kv-grow` already spent), so the cap bounds the stop
    condition, never the memory. Completed answers run ~13–19 s at
    ~114–136 tok/s against the 90 s timeout. **Why 4096, not the TODO's
    2048:** 2048 completed one probe (1701 tokens, 13.3 s) but
    truncated the LIVE ask twice — once at a pathological 83 s
    (~25 tok/s, near the timeout; the conversation-cache eviction era,
    engine logged evictions=10) — while 4096 completed the same ask at
    2514 tokens in 18.5 s, `finish_reason` "stop". The experiment's own
    step-5 rule applied: a cap that still truncates the ask it exists
    to fix is not good. **O5 re-proved end-to-end (live gateway,
    restarted on the new constant):** `POST /v1/ask` → 200 in 17.0 s ·
    3210-char answer ending on a full sentence · 25 citations ALL
    resolving against the real log · `ungrounded: false` · findings lane
    honestly 0 · canonical log untouched. m6 suite 174 green after the
    change. The 83 s outlier is noted, not chased: a generation-speed
    pathology any cap can hit, not a cap effect — if it recurs, the
    honest levers are the conversation cache or the timeout, not this
    knob.

---

## UI_REVIEW roll-in (Mike's 2026-12-30 pass)

`UI_REVIEW.md` — Mike's bug/improvement list across the top nav, side
nav, and main window — rolled in here: every item mapped to what
**shipped**, what's **planned**, or what's **flagged**, with the critique
and the alternative wherever the review meets a shipped ruling or the
repo's reality. Mike's #13 rulings are the baseline and are not
re-litigated: the timeline **stays** (#13(a)); display names are
**overrides** (#13(b)). Nothing in this section is built without Mike's
word — the no-new-backend-capability rule holds; every OPEN row is a
scope change wearing a UI costume. **Mike responded the same evening —
his rulings are recorded in "Mike's response" at the end of this
section.**

**Landed with this roll-in (`8969b4a`, 2026-12-30):** the side nav's dead
top-level chrome is gone — the "Navigation" heading, the "Overview" item
with no click path, and the raw `/v1/hierarchy` node list (ENT-1 "Food
Processing Enterprise" → SITE-1 "Food Processing Plant" → zones, every
one a display-only `<li>` with a tooltip and nothing else), plus `nav.ts`
and its six tests, the two dead CSS blocks (`.nav-heading`,
`.nav-overview`), and the unused `shell.nav` locale key. The sidebar now
opens on the O7 devices tree — rooms folded closed by default, sensors
with live readouts — then Logs/Ask. `/v1/hierarchy` is still fetched and
still earns its keep in the footer version badge. Live proof (CDP against
:5173): zero nav headings, no Overview row, no Enterprise row. Web
**216** green (222 − the 6 deleted nav tests), `tsc --noEmit` clean.

### At a glance

| Review item | Status |
| :-- | :-- |
| Top 1 · configurable company info | OPEN — logo asset committed but unused; configurability = scope decision; naming-guard tension |
| Top 2 · login / session | OPEN — scope change; a smaller binding step exists |
| Top 3 · live view, MQTT push | PARTLY RETIRED — timeline stays (#13(a)); transport + injection OPEN |
| Side 1 · foldable menu, default folded | SHIPPED (O7) |
| Side 2 · remove dead top entries · Floor 1 · SQL renames | REMOVAL SHIPPED (`8969b4a`) · renames SHIPPED as overrides (#13(b)) · Floor 1 / multi-floor deferred · SQL: critique below |
| Side 3 · room rename via pencil / popup | SHIPPED as override; popup-vs-inline = UI preference |
| Side 4 · sensor pencil → config pop-up | SHIPPED (O7 + #13(b)) |
| Side 5 · "how do I ack / approve?" | ANSWERED — shipped (O4/O5), live-proven |
| Side 6 · merge Logs + Ask · "Active" · usernames | PARTLY SHIPPED; merge = proposal (critique below); pending chips = small fold; usernames need login |
| Side 7 · adjustable simulator | SHIPPED in m5 shape (O6); free-form injection OPEN — two routes |
| Main 1 · KPI streaming · energy → real metrics | PARTLY SHIPPED; swap = new math — one ruling, shared with Main 4 |
| Main 2 · codify floor plan · reload · validation | HALF SHIPPED; the reload button is the flagged scope change |
| Main 3 · drop sensor → config → side nav | SHIPPED (O7); per-placement icon = small gap |
| Main 4 · windowed throughput graph | NOT BUILT; shares the math ruling with Main 1; related open finding named below |

### Top navigation

**1. Configurable company info (name · subtitle · logo).** OPEN — scope
decision. Today the title and subtitle are locale strings (`en.json`),
fixed at build. The logo asset **is committed** (`assets/company_logo.jpg`,
850×268, `1743f6c` — Mike's Top-Nav 1 default) but **nothing consumes
it**: no logo display path in the header, and no write path for any of
the three. *Tension
first:* the naming guard says the plant is **never named** — only "Food
Processing Plant" — so a runtime-configurable company name either
reinterprets that guard ("no *real* company name") or collides with it;
the guard was Mike's, so the reinterpretation is his too. Alternatives:
(a) **locale-key only** — static per deploy, zero backend, honest for the
PoC; (b) a `names.json`-style override lane (`write:branding` at the
gateway, same audit-sidecar pattern as `write:names`) — a scope change
that drags the guard question with it. (a) keeps today's behavior with a
config knob; (b) buys real configurability at real cost. Mike's call.

**2. Login / session — logged-in user replaces the role switcher; nobody
logged in → read-only Viewer fallback.** OPEN — scope change; the review
is right that this is TODO, and it is the biggest item on the list.
Today: gateway authn is a bearer token (one dev token); roles are **UI
scope** (O3's flag #3 — the subject swap stays named); O7's `users.json`
binds username → level → gateway subject, but no session carries a
*user* identity at request time. The fallback half already exists in
substance: `registry/roles.ts` fails closed, and the edge decides via
`policies.json` regardless of what the UI claims. Alternatives:
(a) **real login** — a gateway session endpoint, per-user tokens,
logout; the honest build, a real authn design decision, past Exit;
(b) **bind the switcher to `users.json`** — pick a user, the surface
renders that user's level; the per-user subject swap stays flag #3's
named scope change; smaller, shippable, and it would finally give the
audit lane a *person* where it carries a subject today (`actor: ops`);
(c) **defer past Exit** — the walkthrough persona doesn't need it.
Recommendation: (b) if "logged-in user" must exist before Exit, (c)
otherwise; (a) is post-Exit.

**3. Live view — auto-updating center, MQTT-over-WebSocket push, random
data injection, "timeline below will be gone", timestamp provenance.**
PARTLY RETIRED, REST OPEN. The "timeline will be gone" half is
**retired**: #13(a) (Mike, 2026-12-29) keeps it — the LIVE toggle runs
live on the looped `m4-live` lane with observable failure modes, built
(`2b30c40` + `924698e` + `4c9413f`). What remains:

- **What auto-updates today:** the floor polls `/v1/events` every 2 s and
  the alarms package polls every 2 s (in-flight guard, 3 failures →
  error state); the clock parks at the log tail in LIVE. What does
  **not**: the KPI strip and the panels column — they refresh on ↻ or
  after a write; there is no interval in `main.ts`/`shell.ts` (verified).
  "Manually refreshing" is half-true: the map moves, the numbers wait.
- **Transport:** there is **no MQTT broker anywhere** in this repo, and
  adding one + a WebSocket bridge is a transport scope change with real
  ops surface (broker process, topic namespace, QoS) for a PoC with one
  plant. The review's own constraint — "simple to reproduce over in Go
  or Rust later" — argues *against* a broker, not for it. Alternative
  that meets the same goal: **SSE** (one HTTP connection,
  `text/event-stream`, no new middleware, trivially portable — the
  gateway is already a single-process edge), or a plain poll cadence on
  the existing `/v1/` routes (already proven in production by the two
  2 s pollers). Recommendation: pick a cadence, poll; add SSE only if
  polling visibly lags.
- **Random data injection:** the `m4-live` emitter is deliberately
  deterministic — a 5-step NOMINAL/DRIFT/RECOVERY cycle with an
  import-time `_check_cycle()` that refuses a dishonest cycle — because
  motion-honesty and reproducible evidence are the point; a random
  injector breaks both. Alternative if variation is wanted: vary the
  **scenario seed per run**, not the events within a run.
- **Timestamps:** keep the log's clock — one-clock discipline; browser
  time is decorative drift. If a wall-clock readout appears (the review's
  "live date & time"), label it **wall clock**, never plant time.

### Side navigation

**1. Foldable menu, default folded.** SHIPPED (O7). Rooms fold closed by
default (`expandedRooms` starts empty) → click a room → its sensors with
live readouts → click a sensor → read-out visualization. Data-driven
throughout; the review's "most changes will already be implemented"
checks out.

**2. Remove "Navigation" / "Overview" / "Food Processing Enterprise";
"Floor 1" configured with the floor plan; pencil rename; SQL storage.**
REMOVAL **SHIPPED** (`8969b4a`) — see "Landed with this roll-in" above.
Rename **SHIPPED** as override (#13(b), `0a436a4` + `cdd0d4b`):
`names.json` seed + gateway `write:names` + pencil/inline override on
rooms and floor items; a name is an override, never a rename
(`override ?? layout label ?? device id`). "Floor 1" as the floor-plan
name + multi-floor toggle: **deferred** per the review's own "defer for
now" — and note the layout contract is byte-pinned to m2 by the parity
oracle (O2), so multi-floor is a flagged scope change, not a step. The
SQL half gets its critique under Main 2 (one DB discussion covers both):
short version — **there is no SQL anywhere in this repo**; the data tier
is jsonl sidecars + JSON files (`users.json`, `names.json`,
`profiles.json`, placements), and the rename path already works without
a DB (set 201 · stale 409 naming the current version · clear 201 · empty
400 · canonical sha unchanged). SQL injection is a non-question for the
shipped path — there is no query language to inject into.

**3. Room names in editing mode — pencil opens the pop-up, rename there,
store in DB.** SHIPPED as override (#13(b)); storage is `names.json`,
not a DB (critique under Main 2). The review's "pencil opens the pop-up"
variant is a **UI preference**: today the pencil opens an inline rename
form (`nav-rename-form`); moving the rename into the P2 zone pop-up is a
small UI change if Mike prefers the pop-up anatomy. Flagged as an option,
not built.

**4. Sensor pencil → sensor config pop-up with rename + additional
configs.** SHIPPED (O7 + #13(b)). P11 config pop-up on the placed icon
(allowed ranges, alert schedule, severity tiers, duration debounce —
flat TB-shape JSON); side-nav sensor rows carry live readouts; device
names key by placement UUID, so a name dies with its item (the #13(b)
consequence, named there). "Rename the sensor" = the names override
resolving `override ?? profile name ?? device id`.

**5. "Logs show events needing acknowledgement — how do I approve?"**
ANSWERED — the review predates the built flow. Bell (header, all roles) →
P9 pop-up: Active/New/All tabs, severity chips with counts, process
filter, search, ack/resolve gated by role — POST → refetch → badge
decrements. Proven end-to-end on the live stack with a **real UI click**
(audit lane grew by exactly one `ack` row, bell 2→1, canonical sha
unchanged — verification log, live-feed row). The Ask pop-up carries the
second write path: Recommendations tab, approve gated
`can(role, "rec:approve")`, approved state data-driven off the audit
lane, never closure state.

**6. Merge Logs + Ask into one 3-tab pop-up; "Recommendation" →
"Active"; bell on the Logs menu title; pending chips; username on
resolved rows.** PARTLY SHIPPED; the merge is a **proposal** with a
critique. What shipped covers the function: the bell counts pending
decisions (global, header — one bell, one pending truth; the review's
per-title badge would duplicate the count surface); P9 lists
active/new/all with ack/resolve; the Logs surface is the audit lane
(Time · Actor · Target · Action · Origin, avatar chip, action filter +
search); Ask carries Recommendations with approve. What the merge would
**cost**: Logs is a *record* (what happened — append-only, engineer-
facing) and Ask is *advice* (what the model thinks — ADVISORY, scoped);
one pop-up mixing them puts two different kinds of truth under one roof,
and the shipped anatomy keeps them role-scoped and separate. Alternative
if Mike wants a single entry point: keep both pop-ups, let the bell be
the one pending-count surface (already true today). The smaller asks:
**pending chips on Logs rows** — a small fold over the decision index
the bell already reads; in scope on approval. **"Recommendation" →
"Active"** — trivial i18n flip, but it collides with P9's "Active" tab
(alarms); three surfaces named "Active" is how users lose track —
suggest "Advice", or keep "Recommendations". **Username on resolved
rows** — needs login (Top 2): the audit lane carries the gateway subject
(`ops`), not a person; until sessions carry user identity, the honest
row is the subject. Flagged, not built.

**7. Adjustable simulator — pick failure modes (sensor stops transmitting,
out-of-range reading), watch the floor react, verify the recovery catches
it.** SHIPPED IN M5 SHAPE (O6); FREE-FORM INJECTION is the open half.
Shipped: scenario menu (baseline + bottleneck / demand_spike /
machine_down) with per-row ON/OFF, what-if pop-up with injected-fault
rows (station · mode · factor · window) + report, SIM badge end-to-end,
P1 plan-vs-actual from the real m5 folds. The review's goal — *simulate
a problem before you encounter it IRL* — is exactly the digital shadow's
job, and two routes get there: (a) **author new scenarios as data** in
the m5 data factory (`sensor_stuck`, `sensor_out_of_range`, …) —
content, not architecture; cheapest, lane-honest, and the what-if report
already renders their faults; (b) **live fault injection** — a fault
applied to the running `m4-live` lane so the floor reacts in real time —
an emitter scope change (moderate), and "verify the recovery works
*right now*" against a running lane is exactly where lane honesty must
hold: a sim view that looks physical is a lie (non-negotiable #5).
Recommendation: (a) first — scenario authorship inside the existing
factory; (b) only with Mike's explicit approval. The "copy of the floor
plan + sensor list" the review describes is what P1/P2 already render on
the sim lane; a dedicated fault *editor* is dashboard-builder territory
(Q3, out of scope).

### Main window

**1. KPI strip — stream updates; replace Energy Today with real metrics
(avg time to shipping, throughput/hour).** PARTLY SHIPPED; the swap is
**new math**, Mike's call. Shipped: five tiles (four m4 folds + modeled
energy — Q2's correction, `basis: "modeled"` always). The strip refreshes
on ↻ or after a write; no auto-interval (verified). Streaming it = the
same transport decision as Top 3 (pick a cadence; the two 2 s pollers
are the precedent). Replacing energy: Q2's lesson stands — "no new
math" held for the four shipped folds; energy was the approved *fifth*
by explicit scope change. Arrival-to-ship average or throughput/hour is
a **sixth** fold: modeled, basis-declared, Mike-approved (the inputs
exist — `box_out` at the gate carries shipment). Options: (a) keep the
five, add a refresh cadence; (b) approve the sixth KPI; (c) defer past
Exit. **One ruling covers this and Main 4** — same math.

**2. Codify the floor plan — layout read from file, human-added floors,
reload button, pydantic-style validation with named violations; rename
vs source file.** HALF SHIPPED; the **reload button is the scope
change**. The layout *is* layout-as-data already: `zones.py` is the
source, `/v1/layout` serves it, and the parity oracle pins it
**byte-identical to m2** (O2's gate discipline). What's not built:
human-edited floors at runtime. The honest critique: the byte-pin **is**
the validation the review asks for — tests + oracle reject contract
violations at build time, with the violation named; a runtime "reload
from file" button moves the layout's source of truth from tested-code
to runtime-data, and the parity oracle's foundation moves with it. The
rename-vs-file half already has its answer (#13(b)): names are overrides
in `names.json`, resolved **over** the layout label — the file is never
"used again" because the override layer sits above it; one fact, one
truth. Do **not** add a second name source inside the layout file —
that is two sources of truth for one fact, and that is how names drift.
If Mike wants file-driven floors with reload + load-time validation:
its own milestone, oracle re-based, contract enforced at load. Named
here so it does not leak in as a step.

**3. Edit mode — drop sensor on the raster grid → config pop-up (device
dropdown, name, icon, allowed range, alarm schedule) → icon on floor →
listed in side nav → re-enter via pencil or icon.** SHIPPED (O7).
Placement on the 0.25 m raster; P11 config pop-up (ranges, alert
schedule, severity tiers, duration debounce); the icon renders where
dropped; the side nav lists the sensor under the **derived** room
(containment in zone extents — position and room can never disagree);
re-entry by clicking the icon (P10/P11) or the nav pencil (rename). The
"dropdown of detected MQTT devices" maps to P12's discovered pool —
NBIRTH discovery with metric names + datatypes auto-inferred (#12);
today the emitter ships synthetic births for the demo, and a real
Sparkplug bridge is the named production source (O7's deferred list —
does not leak in). **Gap, small:** per-placement **icon choice** is not
built — the icon rides the profile. If Mike wants icon-picking in P11,
that's a UI addition; flagged.

**4. Right menu — keep WIP; throughput as a windowed graph (24 h / 6 h /
1 h / 30 m / 10 m / 1 m selector) instead of a rising counter.** NOT
BUILT; the windowed chart awaits Mike's ruling. The panels column ships
WIP/TP/gate rows today (the review's "keep work in progress" is the
status quo). The review's shape is right — a cumulative counter in a
fixed panel *will* overflow a live view, and a windowed rate with an
interval selector is the correct fix; on the §5 grammar it's a standard
banded timeseries, a small build **if the fold exists**. But the number
behind it is the same new fold math as Main 1 — **one ruling covers
both**. Options: (a) approve the throughput fold + windowed chart
together; (b) UI-side windowed count over the event tail — **rejected**:
it duplicates the fold in the client, two sources of truth for one fact
is how numbers drift; (c) defer past Exit.

**The fresh-boot finding inside this item — RESOLVED (built `af4f0bb`,
2026-12-30):** on a fresh boot the WIP/TP/gate rows never built, because
the live flood pushed `entity_step_passed` out of the event window the
panels fold over (`/v1/events` caps at 200 default / 1000 max,
tail-keeping since `2b30c40`). The fix delivers the SAME log whole
instead of building a second source of truth: at boot (and every lane
switch) the store seeds the full history of every fold-consumed event
type — one typed `?type=X` fetch per type, all under the cap today —
then merges each poll's window on top, union by the evidence `line`
field both lanes stamp (`mergeEventRows`; same-reference-when-unchanged
keeps the poll's change check free of stringifies). A seed fetch that
fails or truncates sets `historyTruncated` and the surface names the gap
(`floor.historyIncomplete`) — never a silent zero. Rejected: `/v1/kpis`
for panels (per-order contract raises on multi-order logs; the KPI strip
owns it), changing m4 `_cap` (tail-keeping is deliberate), option (b)
above (duplicate math — stays rejected). Verified live: served window
lines 3086–4085 with 0 `entity_step_passed` (the headless window,
reproduced) vs seed 1678 rows → merged 2303, TP 80/80 canonical, gates
80 pass / 478 fail. Web **233** green (7 new: merge semantics + folds
over the seeded union). The windowed chart above is a SEPARATE feature
and still awaits (a)/(c).

### Mike's response (2026-12-30, evening) — decisions recorded

Mike answered the roll-in item by item. His rulings, and where a ruling
meets a non-negotiable or shipped reality, the guardrail that keeps both.
The big pivots — SQLite, MQTT/Sparkplug, login — are one cluster: the
production-readiness push. Recorded recommendation: **Exit m7 first,
then milestone 8 = SQLite + MQTT + login together** — the Exit evidence
rides the jsonl log + audit sidecar, and migrating the storage mid-Exit
would shake it. Sequencing is Mike's call.

**Follow-up (later 2026-12-30):** Mike picked the KPI metric —
**material fulfillment** — and asked for everything deferred to m8 to be
described in one place, ready for the next session: see the **Milestone 8
pickup brief** below. The standing list stays open for now (his word).

1. **Timeline** — stays. Already ruled (#13(a)); not re-opened.
2. **SQLite as the single source of truth** — **direction approved**,
   milestone-8 scope: all data that comes in — sensors, invoices, bills,
   names — is held in SQL; the import step toward the production app.
   Guardrails recorded, because the ruling meets the non-negotiables:
   (a) the **canonical log stays the immutable record** — SQLite becomes
   the live store and the write surface, never a replacement for the log
   (non-negotiable #1); (b) injection defense is **parameterized
   queries**, not string sanitization — `sqlite3` supports them
   natively, and the repo has no SQL today, so the DB is greenfield:
   build it right from day one; (c) the `names.json` → SQL migration
   keeps the shipped wire contract (set 201 · stale 409 · clear 201 ·
   empty 400) and the override semantics (#13(b)); (d) decision writes
   still terminate at the audit sidecar.
3. **MQTT — direction approved.** Broker config lands via
   `.env.example` (committed; the live logins stay in the gitignored
   `.env`), so any broker can be pointed at — the INSTAR camera broker
   is the test target. Architecture as Mike drew it: a **Paho MQTT
   client in the gateway** connects to the broker; the **sim client
   publishes sensor topics under the Sparkplug convention** (NBIRTH /
   NDEATH / NDATA lifecycle; JSON encoding for the PoC, protobuf when
   real devices arrive); the gateway writes what arrives to SQL; and
   the **UI never touches the broker** — it keeps consuming `/v1/`, fed
   by the event stream over the SQL-backed state. That keeps "every
   surface consumes /v1/" intact. **React: no.** The shell is vanilla TS
   with a package registry; real-time is an SSE (or WebSocket) stream
   over the existing `/v1/` surface — a React rewrite would be cost
   without functional gain. If a framework ever belongs here, it's an
   m8 decision, not a prerequisite for this one.
4. **+ 13. Replace Energy Today with a real metric** — **direction
   approved**: the modeled tile goes, a backend-computed efficiency
   metric comes. One grounding constraint recorded: the m4 KPI fold is
   **single-order** (declared; it raises loudly on a second order id),
   so an incoming-orders/shipped-orders *ratio* needs an order stream —
   that's an emitter scope decision, named here so it doesn't leak in.
   The honest near-term metric from the existing vocabulary: **material
   fulfillment — boxes shipped at the gate ÷ boxes received**
   (`box_in` / `box_out` counts already flow through the log). Final
   metric choice: **Mike picked it — material fulfillment** (2026-12-30
   follow-up); the fold is backend-computed,
   basis-declared, per Q2's discipline. One ruling covers Main 4's
   windowed throughput too (same math).
5. **One clock** — confirmed. Nothing changes.
6. **Ack vs Approve — how they differ today:** by **target kind**,
   enforced by the gateway's `DECISION_MATRIX`: `ack`/`resolve` apply to
   **violations and findings** (system-recorded issues — Mike's
   "temperature too high in cold storage" is exactly that: Ack it and it
   goes silent), `approve` applies to **recommendations** (AI advice).
   Mike's mental model maps. The honest gap recorded: **approve today
   records consent in the audit lane — no mitigation runs automatically
   behind it.** If "approve starts the automatic mitigation" (e.g. swap
   an item from emergency storage) is the intent, that automation is a
   named scope decision for m8: the gateway would execute the approved
   action through the lane's write path. Not built, not assumed.
7. **Username on logged rows** — deferred with login (#9); recorded as
   part of the coming login feature: leaving the PoC state, every
   decision is logged against a username — accountability at the edge.
   Until then the audit lane carries the gateway subject, honestly.
8. **File-driven floor plans** — recorded as **planned, later**: layout
   read from file at runtime with a reload + load-time validation naming
   violations. Own milestone, parity oracle re-based (the byte-pin to m2
   moves with the source of truth). Not an m7 step; the #13(b) override
   layer stays above the file either way — one fact, one truth.
9. **Login** — **deferred to a later milestone**, recorded as coming
   with #7's accountability. Verdict on "roll it in now since user
   management is already included": the *roster* is included
   (`users.json` — every user binds to one gateway subject); the
   *session/authn layer* is not, and that's the part that matters. A
   half-rolled login is worse than a clean deferral. If Mike wants
   named users on audit rows before Exit, the smaller step is binding
   the role switcher to `users.json` (pick a user → the surface renders
   their level; per-user subject swap stays flag #3's named scope).
   Recommendation: fold login into the m8 cluster; his call.
10. **Logo — shipped (this session).** The committed placeholder
    (`assets/company_logo.jpg`, `1743f6c`) now renders in the header
    beside the locale title/subtitle: copied to `web/public/` (served at
    `/company_logo.jpg`, dev and built), `.brand` restructured (logo +
    text column), `app.logoAlt` locale string, three branding tests
    (`tests/branding.test.ts`), live-verified via CDP (loaded, decoded,
    correct alt). Customizing = replacing the file — no code change.
    It is a placeholder, not the plant's logo: no naming-guard
    collision. Runtime-configurable branding (a write lane) stays open —
    Mike asked for a placeholder users customize, which the file swap
    serves today.
11. **Simulator** — Mike hit issues while testing on 2026-12-30; parked
    for a later talk. He retests after this session's changes and gives
    feedback; if it still misbehaves, the sim lane gets dug into with
    the log. Recorded so the retest has a baseline.
12. **The "old nav still displayed" ghost — diagnosed and fixed.** The
    bundle Mike was viewing predated the nav removal: `web/dist` was
    built 2026-12-29 15:13, *before* `8969b4a` (2026-12-30), so the
    served bundle contained both the O7 devices tree and the old inert
    nav — exactly what he saw (the dev URL `:5173` was already clean,
    CDP-proven; `dist` is gitignored and `serve.py` on :8080 serves it
    from disk). **Rebuilt this session**: new bundle verified (old-nav
    markers: 0; devices tree + logo present). Reload after the rebuild;
    the ghost is gone.

---

## Milestone 8 — production readiness (pickup brief)

> **Written 2026-12-30 for the next session.** Mike's response to the
> UI_REVIEW roll-in (recorded above) approved the production-readiness
> pivots; this brief is everything deferred there, described so a cold
> start can pick it up without re-litigating. **Cluster shape (Mike):
> SQLite + MQTT/Sparkplug + login are one push** — the DB is where the
> broker's data lands, login is where the accountability lands. Items
> 1–3 travel together; 4–8 and 10 are independent picks (10 rides
> alongside the infrastructure work, never standalone); 9 is
> conditional — build it only when the cap gap first lights. **Sequencing:** the
> recorded recommendation is Exit m7 first (the Exit evidence rides the
> jsonl log + audit sidecar; migrating storage mid-Exit would shake it)
> — Mike's nod still pending, the brief is written either way. The
> **standing list stays open for now** (Mike, 2026-12-30); nothing here
> discharges it.

### 1. SQLite as the single source of truth — direction approved

**What:** the live store becomes SQLite. All data that comes in — sensor
telemetry, invoices, bills, display names, placements, users — is held
in SQL (Mike, 2026-12-30: the import step toward the production app).

**Guardrails (the ruling meets the non-negotiables — all four hold):**

- The **canonical log stays the immutable record** (non-negotiable #1).
  SQLite is the live store + write surface, never a replacement for the
  log. The sha gate (`b828439a…`, 263 lines) keeps passing before/after
  every m8 write path — the same proof discipline as O4's ack row.
- **Parameterized queries, not string sanitization.** Mike asked for
  sanitization; parameterization is the mechanism that does the job —
  recorded here so his intent is honored and the implementation is
  right. `sqlite3` supports it natively; the repo has no SQL today, so
  the DB is greenfield: build it right from day one.
- The **`names.json` → SQL migration keeps the shipped wire contract**:
  set 201 · stale 409 (naming the current version) · clear 201 · empty
  400, and the `override ?? layout label ?? device id` resolution order
  (#13(b)). The wire tests move; the behavior doesn't.
- **Decision writes still terminate at the audit sidecar** — ack/
  resolve/approve rows land there first, as today; SQL mirrors state,
  the lane stays the record of decisions.

**Shape (proposal, not locked):** one SQLite file in the run-artifact
family (`run/twin.db`?), schema versioned like the JSON docs
(`schema: "sqlite/1"`), migration from the jsonl sidecars as an explicit
import step with a row-count reconciliation. **Invoices/bills are new
data classes** — no vocabulary exists for them yet; their schema is
designed when the first invoice source is named (open question for
Mike).

**Acceptance:** the live surface reads names/placements/users from SQL
with byte-identical wire behavior (the O7 wire tests re-run green
against SQL); canonical sha unchanged across a full session; an
injection probe (`'; DROP TABLE names; --` as a name value) is stored
as inert data and served back verbatim.

### 2. MQTT / Sparkplug lane — direction approved

**What:** the PoC connects to the real world. Broker config ships via
`.env.example` (committed `2301c63`; the live logins stay in the
gitignored `.env`) — any broker can be pointed at; the INSTAR camera
broker is the test target (Mike, 2026-12-30).

**Architecture (as Mike drew it, recorded):**

- **Paho MQTT client in the gateway** connects to the broker — the
  gateway is the stack's only public surface, so the broker connection
  lives there, not in the twin.
- **The sim client publishes sensor topics under the Sparkplug
  convention** — NBIRTH / NDEATH / NDATA lifecycle. JSON encoding for
  the PoC; protobuf (Sparkplug B's native encoding) when real devices
  arrive. The camera itself won't speak Sparkplug — the broker is the
  test target and the sim client supplies the sensors. Named, not
  hidden.
- The gateway writes what arrives to **SQL** (item 1 — the two travel
  together: the broker's data needs a home).
- The **UI never touches the broker.** It keeps consuming `/v1/`, fed
  by the event stream over the SQL-backed state. "Every surface
  consumes `/v1/`" holds.

**React: no — closed question.** The shell is vanilla TS with a package
registry; real-time is an **SSE** (or WebSocket) stream over the
existing `/v1/` surface. A React rewrite is cost without functional
gain (rationale in the roll-in, Mike's response #3 — recorded so it
doesn't resurface). If a framework ever belongs here, it's its own
milestone decision.

**Acceptance:** sim client → broker → gateway → SQL → event stream →
the floor updates without a page reload; NBIRTH/NDEATH land in the
discovered pool (P12); broker-down renders a named error state, never a
silent fallback; canonical sha untouched; `.env` never enters git (the
template carries placeholders only). **O6's green "Live" badge lands
here** — it presumes a per-source lifecycle (NBIRTH/NDEATH/NDATA) the
read-only edge does not model today; with the broker's lifecycle folded
at the gateway, the badge can honestly say "running" (flag #8b).

### 3. Login + username accountability — deferred, recorded as coming

**What:** real sessions. Today: bearer token (one dev token), roles are
UI scope, and the audit lane carries the gateway subject (`ops`), not a
person. Mike's framing (2026-12-30): **leaving the PoC state, every
decision is logged against a username — accountability at the edge.**

**The verdict on "roll it in now":** the *roster* exists (`users.json` —
every user binds to one gateway subject); the *session/authn layer* does
not, and that's the part that matters. A half-rolled login is worse
than a clean deferral. Recommendation: it rides the m8 cluster.

**Shape (proposal):** a gateway session endpoint (login → per-user
token); the surface presents a login screen instead of the role
switcher; the audit lane's actor becomes the username (bound subject
behind it); logout revokes. The smaller shippable step if Mike ever
wants named users before Exit: bind the role switcher to `users.json`
(pick a user → the surface renders their level); the per-user subject
swap stays flag #3's named scope change.

**Acceptance:** decisions land in the audit lane with a username; a
revoked token → 401 at the edge, named; the Viewer fail-closed default
survives (`registry/roles.ts` unchanged in substance).

### 4. KPI: material fulfillment fold — approved, metric picked

**What:** replace the modeled **Energy Today** tile with a real,
backend-computed efficiency metric. **Mike picked it (2026-12-30
follow-up): material fulfillment — boxes shipped at the gate ÷ boxes
received** (`box_in` / `box_out` counts already flow through the log's
vocabulary). Backend-computed, basis-declared, per Q2's discipline; the
tile says what it measures where the eye lands.

**The constraint, named so it doesn't leak in:** the m4 KPI fold is
**single-order** (declared; raises loudly on a second order id). A true
incoming-orders/shipped-orders *ratio* needs an order stream — an emitter
scope decision, separate from this fold. Material fulfillment works
within the declared single-order contract.

**Same ruling covers Main 4's windowed throughput** (roll-in): the
throughput fold + the windowed chart (24 h / 6 h / 1 h / 30 m / 10 m /
1 m selector) are one build — backend fold, client renders the banded
timeseries per §5's grammar. The UI-side-count variant stays
**rejected**: two sources of truth for one fact is how numbers drift.

**The fresh-boot finding this item carried — RESOLVED (`af4f0bb`,
2026-12-30):** the WIP/TP/gate rows never built on a fresh boot because
the live flood pushed `entity_step_passed` out of the `/v1/events`
window (200 default / 1000 max, tail-keeping since `2b30c40`). Fixed by
delivering the same log whole — boot-time per-type history seed +
append-only merge, `historyTruncated` naming any seed gap — not by a
second source of truth. The windowed-rate chart itself stays this item's
build, pending Mike's (a)/(c) ruling above.

**Acceptance:** the energy tile is replaced (Mike's word: replace); the
new tile computes from the fold, never the client; web + m4 tests
green; `basis` honest. Independent of items 1–3 — shippable any time
after Exit.

### 5. File-driven floor plans — planned, later

**What:** layout read from file at runtime — human-added floors, a
reload button, load-time validation naming violations (pydantic-style,
per the review).

**The cost, recorded:** the parity oracle pins `/v1/layout`
byte-identical to m2 (O2's gate discipline); a runtime reload moves the
source of truth from tested code to runtime data, and the oracle's
foundation moves with it. Own milestone, oracle re-based, contract
enforced at load with violations named. The #13(b) override layer stays
**above** the file either way — one fact, one truth; never a second
name source inside the layout file. **Multi-floor** (roll-in Side 2's
toggle) rides here — a layout-contract change, not a step.

### 6. Ack-triggers-mitigation — open scope decision, Mike's call

**The intent (Mike, roll-in #6):** Ack = a recorded issue ("temperature
too high in cold storage") — Ack it and it goes silent. Approve = an
automatic mitigation is about to start, like replacing an item from
emergency storage.

**Today's truth:** the distinction is by **target kind** in the
gateway's `DECISION_MATRIX` — `ack`/`resolve` on violations/findings
(recorded issues), `approve` on recommendations (AI advice). Mike's
model maps. **But approve records consent only — no mitigation runs
automatically behind it.** If "approve starts the mitigation" is the
intent, that automation is a named m8 scope decision: the gateway
executes the approved action through the lane's write path (the
emergency-stock swap is already m5's `Recommendation` shape — the
execution seam is new). Not built, not assumed.

### 7. Per-placement icons — small UI gap, flagged

P11's config pop-up ships ranges / alert schedule / severity tiers /
duration debounce; the icon rides the profile. Icon **picking** per
placement (the review's Main 3 "icon" field) is a UI addition — flagged
in the roll-in, never built. Small; picks up whenever Mike wants it.

### 8. Simulator retest — immediate (Mike, 2026-12-30)

Mike hit issues with the simulator while testing on 2026-12-30; parked
for a later talk. He retests after this session's changes and gives
feedback. If it still misbehaves: dig into the sim lane with the log —
scenario menu, lane mailbox (`lane.ts`), what-if fold, and the P1
named-gap states are the suspects in order. Baseline: web **233**
green, live stack green at `af4f0bb`.

### 9. Cursor-based history seed — conditional (build when the cap gap first lights)

**What:** `af4f0bb`'s boot seed fetches each of the 11 `HISTORY_SEED_TYPES`
whole — one typed `?type=X&limit=1000` fetch per type, all under the cap
at today's volumes. The day a type grows past 1000 rows the seed
truncates and `historyTruncated` lights — honest, but the fold then runs
over a partial history. **The trigger is that light: do not build
before it** (the fetch is 11 parallel reads at boot today; the upgrade
exists to keep the seed whole, not to be early machinery).

**The upgrade (scoped now, re-verified against `read_events`):**
`read_events` answers with `type` + `since` (a **time** lower bound) +
`limit`, tail-keeps the newest rows, and reports `truncated` — there is
no upper-bound cursor, so walking a type backwards needs one new
parameter. Preferred shape: **`max_line`** — the exact key (every row
carries its evidence `line`; no timestamp ties to untangle). Optional
query param on m4, omitted → byte-identical answer (the O2 habit —
existing contracts never move silently). The gateway needs **no change**
(it forwards the full query string verbatim, `url_path = parsed.path +
"?" + qs`); pin the passthrough with one test. Store-side, the seed
loop generalises from fetch-once to page-until-done: newest 1000 per
type, and while truncated re-fetch with `type=X&max_line=<smallest line
seen so far>` until a page returns whole or a per-type page budget (say
5 pages) is hit — budget-out still sets `historyTruncated`, never a
silent partial.

**Cost:** one m4 parameter + tests · zero gateway code · store seed
loop generalised. Rejected and staying rejected: raising MAX_LIMIT (the
cap is the guard; raising it just moves the wall), `/v1/kpis` for the
panels (per-order contract — the KPI strip owns it).

### 10. Babylon bundle split — standing suggestion (deferred, not planned)

**What:** the Babylon engine ships in the main chunk today
(`vite build` warns past the 500 kB advisory). It works, it's honest,
and splitting it is pure payload hygiene — never correctness. Preferred
shape when someone picks it up: a dynamic `import()` of the floor
package (or just `@babylonjs/core` behind it) so the shell paints
before the 3D arrives; the import-graph gate must learn the new seam.
Do it inside m8's infrastructure touches, not as its own milestone.
Rejected for now: hand-rolling chunk maps (vite/rolldown owns that
knob) — revisit only if the dynamic import fights the gate.

### What this brief does NOT carry

The standing list narrows to what only Mike can do (2026-12-30, end of
session): O1–O7 sign-offs, the Exit walkthrough (staging picked — the
live-feed ack path), the root README row, the simulator retest (item 8
above), the 10 untracked O7 PNGs, and the windowed-throughput ruling
(item 4's (a)/(c)). The leaked-PAT scrub (flagged 2026-12-30) was
dropped 2026-12-31 — Mike's ruling: the PAT lives only in the separate
`DTOps-devops-digital-twin` reference checkout; nothing from that tree
was copied into this repo, so there is nothing to scrub here. The
flagged decisions are dispositioned: #1 built,
#2 closed, #3 → m8 login cluster, #6 parked (TODO.md, gitignored), #7
accepted, #8 dispositioned (a closed / b → m8 / c built), #12's
recipient tail built. None of Mike's remaining items is discharged by
m8 work — the Exit comes first or in parallel; that sequencing nod is
his.

---

## Conventions (inherited)

- One idea at a time; every gate verified against explicit criteria with
  tool output or Mike's sign-off — **never self-certify**.
- The canonical log is never mutated; ack/resolve lives only in the audit lane.
- Motion-honest: values come only from state; nothing fabricated.
- The plant is never named — only "Food Processing Plant."
- Web tests: zero-dep `node --test` (babylonjs-hello-world strategy);
  backend glue: pytest; python via uv.
- Screenshots/media → `assets/`, named `milestone-7-app_*`.
- **No new backend capability.** Every surface consumes `/v1/`. If a surface
  needs a new endpoint, stop and flag it — that's a scope change, not a step.
- Nexus Edge lineage: patterns and design language borrowed (Apache-2.0),
  no code copied; CoreUI shell lineage is MIT. Attribution noted in README.
- When a gate closes, add the milestone-7 row to the root README milestone
  table (the graph gains its last row).

---

## Verification log

*Filled as gates close — tool output or Mike's sign-off, with dates.*

| Gate | Closed | Evidence |
| :-- | :-- | :-- |
| O1 — shell knows no domains | 2026-12-28 — built; sign-off pending (not self-certified) | import-graph test green (shell imports zero domain packages) · i18n missing-key test red→green · **43** web tests + **109** m4 + **87** m6 pytest green · `tsc --noEmit` + `vite build` clean · `curl` shapes verified: `/v1/kpis` (oee 1.0, cycle 174/158 min, gates 80/80, energy 97.57 kWh), `/v1/perception-health` (CAM-224 `camera_offline`, stale schema `ingest/1` ×11), `/v1/hierarchy` · screenshot `assets/milestone-7-app_o1_energy_health.png`.<br>**Scope changes (Mike-approved):** (1) `/v1/perception-health` route — action `read:perception` (contractor grant not widened), honest `503` without `--ingest-log`; (2) energy telemetry — virtual meter, deterministic from the frozen log, sidecar regenerated whole, `basis` always "modeled".<br>**Q2 correction:** m4 folds **four** KPIs (OEE · cycle · WIP age · gate pass); energy is the **fifth**, *added* by the approved scope change (new math), not pre-existing — "no new math" held for four, not five. |
| O2 — floor + detail | 2026-12-28 — built; sign-off pending (not self-certified) | **Scope change (Mike-approved):** `/v1/layout` route — action `read:layout`, its own action (contractor's narrow grant NOT widened; covered by the ops/analytics/auditor `"read"` prefix). Serves the full Layout contract (zones · kindColors · stepZone · jitterExtent · floor{rooms,doors,doorWidth,conveyor}) from `zones.py`, which now carries m2's floor geometry. **Landed + mirrored:** m4 `server.py` + m6 `server.py` (vendored mirror) + m6 gateway `ACTION_MAP`; the r1 drift test pins m6 ROUTES ↔ gateway and passes. `read_layout()` is **byte-identical to m2's `layout_json()`** (parity-oracle foundation; static geometry, no evidence stamp — `read_layout()` takes no record input). Evidence: m4 **112** + m6 **87** pytest green (3 new layout tests: contract shape · contractor 403 citing `read:layout` · no-evidence-stamp) · live curl ops→200 full contract.<br>**O2 build evidence:** **98** web tests green (86 ported + 12 chart-grammar) incl. import-graph gate · `tsc --noEmit` + `vite build` clean · parity oracles: live `/v1/layout` deep-equals `position_oracle.layout`; lifted `positionAt`/`computeJitter` match all **169** oracle samples · live click-through via CDP: P1 unit pop-up, P2 zone pop-up, P8 traceability all opened by real clicks · screenshots `assets/milestone-7-app_o2_{floor,p1,p2,p8}.png`.<br>**Fixes landed with the build:** (1) doorway badges recompute on the cursor's 0.1-min gate (store-mutation-only refresh left them frozen at boot values); (2) Babylon picking was dead until `Culling/ray.js` registered the real `scene.pick` (pure Scene ships a dummy) — 12th ALLOWED_EXTERNAL specifier, **flagged for review**; (3) `button.tab` UA-chrome reset + `.lot-card-sub` block display.<br>**Open design question (Mike's call, not built):** DESIGN §4 P2 lists per-station temperature callout pills with ▲ triangles + station legend chips + bath table. The frozen log carries **no per-station temperature stream** (only the single cold-store reading) and **no bath entities**; `/v1/machines` gives work-center states, not temperatures. As built, P2 = zone plan + KPI grid + telemetry + alarm violations, honest empty states throughout. Options: (a) honest-empty pills/chips/bath-table from existing routes (in scope), (b) virtual bath-temp stream like the energy meter (**scope change, approval needed**), (c) accept condensed P2 for this gate. |
| O3 — roles at the edge | 2026-12-28 — built; sign-off pending (not self-certified) | **UI half:** `registry/roles.ts` — the DESIGN §6.9 ladder (Full > Configure > Control > View > Service) as an inclusion chain, Q1 roles on it (Viewer=View · Operator=Control · Engineer=Configure), `can(role, cap)` gate, fail-closed default role, role-change subscription. Header switcher LIVE: click → re-render from the last good data, **no page reload, no refetch** (a refetch would lie about why the surface changed); pills carry their rung's §6.9 tone (View=blue · Control=yellow · Configure=red), active pill pressed + `aria-pressed`. Service named as `RESERVED_RUNGS` — outside the chain, a decision not an oversight. **Edge half:** m4 test — denied responses carry **zero domain fields** (envelope is exactly `{error, detail, subject, action}` across 5 denied subject/route pairs: contractor→kpis/layout/entities, analytics→findings, auditor→kpis); m6 test — denials **logged as one JSON line each** at the real loopback edge (allow + forbidden lines, policy row cited in `why`). **Live CDP demo:** Viewer→Operator→Engineer with a window marker proving no reload, floor canvas surviving every re-render, exactly one pressed pill per role · screenshots `assets/milestone-7-app_o3_{viewer,operator,engineer}.png`. **Tests:** web **110** green (98 + 12 role) · m4 **113** · m6 **88** · `tsc --noEmit` + `vite build` clean · import-graph gate: `roles.ts` joined the approved infra set via a reviewed edit (O3 review note in the test).<br>**Honest scope note:** today's `/v1/` surface carries **no role-differentiated fields** — every card is read-only ops data. All three roles render the same shell until O4 (ack/resolve → Operator) and O6 (sim lane → Engineer) land; that is the truth today, not a stub. The "Viewer response lacks Engineer-only fields" criterion is pinned **structurally**: denied responses carry no domain fields at all, so when O4/O6 fields land, absent-not-hidden is enforced at both layers from day one.<br>**Flagged for Mike (not built, needs his call):** (1) **inclusion reading** — Engineer ⊇ Operator ⊇ Viewer (a higher rung carries the lower); confirm or flip. (2) **subject mapping** — `policies.json` is subject-based (ops/analytics/contractor/auditor) with no Viewer/Operator/Engineer notion, and no route serves policies to the UI; if the switcher should swap subjects for a real API-level role diff (e.g. Viewer=contractor), that is a scope change. As built, roles are UI scope; the edge still decides via subjects. |
| O4 — alarms, sacred log | 2026-12-28 — built; sign-off pending (not self-certified) | **Backend (approved scope):** twin stays read-only — the write lives in the m6 gateway as a narrow `POST /v1/alarms/decisions` (`ack`/`resolve` + stable target id, 16 KiB body cap, authn → method → authz-403-citing-policy → body-400 → 201); decisions land in an **audit sidecar** (`run/audit.jsonl`), the canonical log is never touched — m4 `/v1/audit` reads it in m4 AND m6 ROUTES maps + gateway ACTION_MAP (r1 drift test pins parity). Violations get deterministic occurrence-indexed ids (`kind:subject#n`) at ROUTE level in both twins — `scan()` untouched. Policies: `ops` gains `write:alarms`; `analytics` loses nothing it uses (`read:audit` denied). **Hard proof:** sha256 of `milestone-1-app/run/events.jsonl` **identical before/after a live ack**: `b828439ab34914bfc5c2c1581ac3bad9baba5533da75f829ea931233f8dfa7c1` (10-step curl chain against twin :8799 + gateway :8798, ack row recorded, canonical hash re-checked). **Web half:** live bell (`shell/bell.ts` + registry `bell?()` hook — counts sum across packages, worst severity colors it, ANY package error fails the bell closed to "!", never a confident 0) · **P9** via bell click: Active/New/All tabs, severity chips with counts, process filter, search (table-only re-render, input keeps focus), Time·Process·Message·Status·Action table, ack/resolve buttons gated by `can(role,…)` — POST → refetch both routes → re-render · **P5** (Maintenance doorway): Now/Soon/Planned groups, all three always visible (a missing section would hide the absence) + advisory findings table from the replay store, the route's own `note` renders as the empty-state reason · **P7** (Event log doorway): canonical replay events, newest-first, plain-language rows (`eventPlain` labels + payload facts, fallback renders the raw type), honest `—` for the log's missing actor field · **Logs surface** (sidebar nav, inert-until-registered like the doorways): audit lane newest-first, Time·Actor·Target·Action·Origin, avatar chip, action filter + search + ↻ refresh. Alarms package owns its own 2 s poll (in-flight guard, 3 failures → error state); module-level state survives shell re-renders. **Tests:** web **131** green (110 + 20 alarms model tests + 1 new i18n guard) · m4 **117** · m6 **92** · m5 **36** (sacred-log gate re-run) · `tsc --noEmit` + `vite build` clean. **Live CDP check PASS:** bell quiet → P9 → Logs (renders the one proof-row: `14:01:35 · ops · gate_failed:PIN-001#1 · Ack · human`) → P5 → P7 (263 events, no truncation flag on a 263-line log) · screenshots `assets/milestone-7-app_o4_{bell_p9,logs,p5,p7}.png`. **O4 lesson, made structural:** a popup referenced a `popup.p5.*` key the table lacked — `t()` would have thrown at first *click*, in production. New build-time test scans every static `t("literal")` in `src` against the locale table and fails the suite naming file+key (proved red on purpose, then green).<br>**Honest scope notes:** (1) **clean shift** — the canonical log carries no firing violations, so the bell is honestly **0** and P9 says "All clear"; ack/resolve has nothing to act on until O6's sim data lights the demo. The write path itself is proven (live curl + the sha256 row above); the *button flow* awaits O6. (2) **Q7 scope held** — ack + resolve only; no mute/snooze/dismiss/bulk despite DESIGN P9's fuller row. (3) **Deep links + bulk checkboxes deferred** (Q7) — P9 opens via bell only today. (4) **"As" column omitted** — the lane carries no Value/As data (O5's cited-insights territory); the Logs table says Time·Actor·Target·Action·Origin, nothing invented. (5) **Backend quirk flagged, not fixed:** m4 `_cap` keeps the **HEAD** — an audit lane over 200 entries serves the *oldest* rows and truncates the newest; the UI warning states exactly that truth rather than pretending.<br>**Flagged for Mike (needs his call):** (1) the canonical-log sha gate proves the ack path is narrow; when O6's sim data makes the bell light up, re-run the before/after hash through a *UI* ack (curl-proven, UI-path-proof pending). (2) `Culling/ray.js` review from O2 still open. |
| O5 — cited insights | 2026-12-29 — built; sign-off pending (not self-certified) | **Backend (Mike's O5 ruling: same Qwen4 model Vi runs, via the local Strata bridge):** m6 gateway gains `POST /v1/ask` — an **edge-owned** surface, deliberately NOT in `ACTION_MAP` (the r1 drift test asserts strict set equality with the twin's ROUTES, so the ask can never be mistaken for a twin route); action `read:ask` rides the policies' existing `"read"` prefix grants — **no policies.json edit**, contractor stays default-denied (live 403 cites the policy line). Grounding: the gateway fetches events/findings/kpis from the twin **with the client's own bearer**; `build_grounding` = shift census + last-40 events + findings lane (or its honest note) + KPI headline; citations validated against the fetched event ids (`EV-\d{4,}`), unknowns returned as `unknown_citations` — **named, never laundered**; model failure → honest 502. `llm_answer` is the only I/O in the module (urllib, loopback, 90 s cap, 1024 max tokens). **Decision vocabulary widened (gate-mandated):** `DECISION_ACTIONS` += `approve`, `DECISION_TARGET_KINDS` += `recommendation` (matrix: approve targets recommendations only) — the same narrow `/v1/alarms/decisions` path + `write:alarms` action; the twin stays read-only. m6 **115** pytest green (92 + 23 O5 tests).<br>**Web half:** **quality package** — pure `fold.ts`: family split per m1's contract (cv_quality/cv_label graded → banded chart with the contract's own thresholds as dashed limit lines, **labelled per value** — grammar gained `ChartLimits.labels`; cv_cut/cv_box boolean → counts only, **never plotted** on a 0–10 axis; unknown models counted, never banded); verdicts counted from the log's OWN `gate` field, never recomputed; findings: cited rows render with resolving citation chips → P7 deep link, uncited claims **blocked** with the count as the honest remainder. **insights package** — ask pop-up (id `"ask"`, non-P: P10 is reserved; Ask/Recommendations tabs, opener-owned wiring per the P9 pattern) over ONE ask wire (`askOnce` — the only path to `/v1/ask`); answers render **verbatim** and are flagged by kind (cited / UNGROUNDED warning / unknown citations named); ADVISORY recs folded from `emergency_stock_set` (m5's `Recommendation` shape — `ADV-nnnnnn`, evidence = exact event ids), approve gated `can(role, "rec:approve")` (control rung added to roles.ts), approved state **data-driven** off the audit lane's decision index, never closure state; **per-object AI panel** — scoped through a neutral `src/scope.ts` mailbox (the floor's pick seam writes, the panel reads; no backwards package import), subject dropdown = the log's own ids, task dropdown pre-seeds the prompt ("Analyse the state of X now: what works, what is off and why"), inert "Open in AI Assistant" seam with its reason stated. **P7 deep link:** `p7Opener` accepts `{eventId}` → highlight + scroll to that line; not-found renders a named warning, never silence. Tests: web **151** green (131 + 20: 14 quality-fold/citation + 6 recs/scope) · `tsc --noEmit` + `vite build` clean.<br>**Live evidence (ONE lean model call, sequential, per Mike's ruling):** edge refusals first (GET→405 · contractor→403 citing policy · empty question→400 naming the problem — each logged as a JSON line with its why) · live CDP PASS: quality panel (2 banded charts, series paths + both labelled limit lines verified in the DOM; counts for all four models; honest "no findings sidecar yet") · AI panel scoped to PIN-001 (54 subject options harvested from the log, pre-seeded prompt, inert seam) · ask pop-up: live question → grounded answer citing **21 event ids, all resolved** to chips · citation click → P7 highlighted **exactly one** row (`08:31:00 Entity packed — BOXOUT-2`) · 3 ADVISORY rows → approve → "Approved — in the audit lane" · audit lane shows `Approve · ADV-000001` beside the O4 ack (append-only held) · bell quiet throughout. Screenshots `assets/milestone-7-app_o5_{quality,ai_panel,ask_answered,p7_deeplink,recs_approved,logs_approve}.png`.<br>**Honest scope notes:** (1) **the live twin serves the M1 run** — zero `finding_reported` events and no findings sidecar, so the findings strip renders its honest empty state; the citation-resolves and blocked-uncited-claim rules are proven by unit fixtures, not live data. The richer M2 artifacts (`run-m2/`, 92 inspections, FND-001/002) are NOT served — a route for them would be a scope change. (2) **Recs fold from stock signals, not findings** (the served log has none) — m5-shaped advice, one rec per signal; the fold grows a findings path when findings exist. (3) **The AI panel renders as a column panel, not DESIGN §10's literal right-dock** — the shell's `.panels` mount is a flex column and docking would need layout surgery; the substance (scoped subject/task, pre-seeded prompt, send, inert seam) is all there. Deviation flagged, not hidden. (4) **The live answer truncated mid-sentence** — the model is a reasoning model and `max_tokens` (1024) covers reasoning + content together; raising the cap is a one-line change but needs a second live call to re-prove — **Mike's call, not taken**. (5) **Pick→scope wiring**: the live check scoped the panel through the mailbox API (the exact function the floor's `onPick` seam calls); the one-line onPick write is type-checked and the mailbox is unit-tested, but a real canvas-click scope path wants a human click (or O6). (6) Consumption doorway stays inert — the O5 gate does not require its ledger. |
| O6 — named lanes | 2026-12-29 — built; sign-off pending (not self-certified) | **Gateway half (committed `ae6ac98`):** `--sim-root` flag; `?lane=sim[&scenario=slug]` on `/v1/events` folds the m5 sim log at the edge in the twin's **exact envelope**; edge-owned `GET /v1/sim` (deliberately outside `ACTION_MAP` — the r1 drift test pins parity with the twin's ROUTES, so it can never be mistaken for a twin route) serves the scenario menu (slug · label · question · problem group · events · report) plus **both** deviation folds (physical + simulation) and the scan's refused directories as a named note. Lane param validated on **every** request: `lane=` blank is a malformed 400 (`keep_blank_values=True`), slug regex `[a-z0-9][a-z0-9_-]*\Z`, handler tripwire re-parses on 200/201. `read:sim` rides the policies' existing `"read"` prefix grants — **policies.json untouched**, contractor default-denied stays denied (live 403 cites the policy line). m6 **165/165** (incl. the 50 O6 tests + drift parity).<br>**Web half:** lane mailbox (`lane.ts` — single-feeder by design: exactly one scenario id or null = baseline sim run; `setLane`/`selectScenario`/`clearScenario`/`onLaneChange`/`resetLane`; 12 tests) · header lane pill for **all roles** (LIVE / SIM / SIM·slug, `aria-pressed`, in-place repaint on lane change, teardown with the shell) · **lane-dependent fetch policy:** `/v1/events` folds thread `?lane=sim[&scenario=]`; `/v1/findings`, `/v1/alarms`, `/v1/audit` **skip on the sim lane and render named gaps** (P9's named state, Logs' named gap — the absence is named, never silent); `/v1/layout` + `/v1/health` lane-agnostic; `/v1/ask` stays physical-grounded; bell goes quiet (null, not an error) on sim lane · **simulator pop-up** (sidebar nav gated `can(role,"sim:run")`, absent-not-greyed per DESIGN #4, inert-until-registered): table Scenario · Problem group · Question · Events · State + per-row ON/OFF; row 0 is the **baseline** row (clean sim run); ON switches scenario, ON-again returns to baseline, baseline OFF drops the lane to physical · **what-if pop-up** (depth two, from the scenario name): injected-fault rows (station · mode · factor · window), run summary, citation chips → P7 deep link with `{eventId}`; unknown slug → named "no such scenario"; id missing from the log → P7's own named gap (the deep link degrades honestly) · **P1 plan-vs-actual curve from the real m5 folds:** plan dashed / actual solid, x = the fold's 8 boundaries in plan order, y = minutes, unit dots at (boundary, unit-minutes) from the fold's own event stream; named states for scenario-active (a note **instead of** a chart — an invented chart is the lie), loading, missing fold, empty fold, skipped boundaries; clean fold → "plan held" note · curve brain pure + unit-tested (`curve.ts`: deviationCurve / isCleanReport / foldEpochMs / unitDotPoints; 8 tests) · chart grammar gained `xLabels` aligned to ticks.<br>**Tests:** web **181** green (151 + 12 lane + 8 curve + grammar/alarms/import-graph updates) · `tsc --noEmit` + `vite build` clean · m6 **165/165** · import-graph gate: `lane.ts` joined the approved infra set via a reviewed O6 comment in the test.<br>**Live evidence (CDP against the restarted gateway, `--sim-root`):** contractor `/v1/sim` → **403** citing policy · ops → **200** with 3 scenarios + both folds · physical lane default **LIVE** pill · P1 opened by a **real canvas click** on an entity token (pixel-scanned cluster) → curve svg + "Plan vs actual" + plan-held note + boundary-named x axis (`receiving`…`cycle_closed` present as `<text>`) · lane flip → **SIM** pill, `aria-pressed=true` · findings/P9/Logs named gaps on the sim lane · engineer-only Simulator nav live · sim menu 4 rows (baseline + bottleneck / demand_spike / machine_down) with toggles · scenario ON → pill **"SIM · bottleneck"**, exactly 1 active row · what-if pop-up: 1 injected-fault row, 4 citation chips carrying `SIM-` ids · citation click → P7 with **263 `source:"sim"` source-chips** (the sim fold flows verbatim) · scenario-active P1 → named gap, **no invented chart** · scenario OFF → pill drops to plain **SIM** (baseline sim run). Screenshots `assets/milestone-7-app_o6_{physical_lane,p1_curve_physical,sim_p9_named_gap,sim_menu,whatif_report,p7_sim_chip,p1_scenario_named_gap}.png`.<br>**Bug fix found by the evidence run (committed here, flagged):** floor picking could land off-target — the Babylon engine's backing buffer goes stale when the stage resizes **without** a window-resize event (panel growth / font swap); the browser stretches the buffer to fit the CSS box while `scene.pick` casts from CSS pointer coords, so big zone pads absorb the error and 28px entity tokens miss entirely (O2's evidence picks worked by a layout race — buffer 1100×388 vs CSS 1100×478 in the failing runs). Fix: a `ResizeObserver` on the canvas keeps the buffer glued to the element's box (`renderer.ts`, disconnected on dispose). Proven by scene introspection before/after: `scene.pick` at the entity pixel went from `null` to `ent-PIN-003` with correct depth ordering.<br>**Honest scope notes:** (1) **the O6 approval's reading, flagged prominently:** "O6 lane param" is read as including the new edge-owned `/v1/sim` **read** route (scenario menu + folds). It is a read route riding existing `read` grants with no policies edit — but it is a new route, so it is named here rather than buried. (2) **§6.4's control surface, partial by necessity:** per-row ON toggles are built (single-feeder: the lane mailbox holds exactly one scenario — m5's multi-source table is reframed as a lane selector, a settled decision). Group and State are named **columns**; the All-groups / All-statuses dropdowns are **deferred** — three groups over four rows is a filter in name only, and DESIGN's "Status Active pill" presumes a source lifecycle the read-only edge does not model (scenarios are completed runs, not live sources). The header's green **"Live" badge is NOT built**: no live engine sits behind the edge, and a green badge would claim a run that isn't running. Mike's call: accept the columns, or approve a gateway/engine field. (3) **adjust / gear / trash / expand / pagination not built** — CRUD over the data factory is outside the approved read-only + narrow-write scope; the what-if report carries expand's job. (4) **P1's x axis is a named deviation from §5's "one clock" rule:** the plan curve's x is the fold's 8 boundaries in plan order — the deviation report's own frame — not a continuous clock; the one-clock rule holds for events and the log, and the curve names its axis instead of pretending. (5) **`SIM-` ids are visible in the citation chips' tooltips and P7's per-row source chip,** not as the chip text (text = the citation's description, which reads better for a supervisor). One-line flip to id-first if Mike wants the id on the face. (6) **P2's zone pop-up keeps a snapshot** of KPI facts across a lane switch until reopened (the unit pop-up re-reads fresh and subscribes to lane changes; the zone pop-up's pattern predates the lane) — known limitation, named here, not hidden. (7) **The folds on disk are clean** (both physical and simulation: findings `[]`, deltas `{}`), so the curve shows both series plus the plan-held note; the scenario-active named gap is the state that matters and it is proven live. Richer m5 runs would light up deltas — the curve is built for them.<br>**Flagged for Mike (needs his call):** (1) the `/v1/sim` route reading (note 1). (2) group/status filters + Live badge (note 2). (3) `SIM-`-id chip-text priority (note 5). Carried over: O1–O5 gate sign-offs, the O5 `max_tokens` raise, and the Exit test's supervisor persona — all still his. |
| O7 — devices onboarded by a human | 2026-12-29 — built; sign-off pending (not self-certified) | **Backend (the six Mike-approved scope changes):** m4 `read:devices` route (`discovered` + `placed` + `profiles` + `users` + `levels`/`bindable_subjects`/`users_version`, own action, contractor's grant NOT widened) · gateway `write:devices` + `write:users` as WRITE_PATHS (never ACTION_MAP; shape-validated BEFORE staleness; ladder 405→403→400→503→409→201) · `alarms.py` rule-doc consumption (severity tier + duration + schedule window as data) · `users.json` (username → level → gateway subject; settles O3's subject-mapping question) · NBIRTH emitter CLI (`m4-devices emit`, topics derived `nbirth/<device>/<metric>`, `--discovery-log` optional-stream discipline, committed logs never rewritten). Placements store the *point*; room is **derived** by half-open containment (parity-pinned against `zones.py` FLOOR_ROOMS); 0.25m raster snap; `base_version` optimistic concurrency — stale base 409 names the current version; audit sidecar records ONLY allowed writes (`version: base+1`, refusals never land). **Web (five committed layers):** client shapes · devices mailbox + side-nav rebuild (rooms fold closed → sensors with live readouts → read-out visualization; nav stays data-driven) · P10 device detail (readings + sparkline) / P11 config pop-up (flat TB-shape JSON, structural edits) / P12 devices manage (discovered pool + binding) / P13 users menu · floor pick → placement (renderer computes WHERE, index.ts decides WHAT IT MEANS; `[hidden]` discipline). **Evidence chain: ALL CHECKS PASSED** — 30+ assertions, live CDP against twin :8799 + gateway :8798 + vite :5173: place v1 → 3 moves v2–v4 → config save v5, final point inside cold_store, room derived, sensor row `temp_c 3.9 degC`, P10 sparkline, stale base 409 naming version 5, bad-shape 400, audit no-growth on refusals, canonical sha256 `b828439a…` unchanged, P13 user add (users_version 2), exactly 6 O7 audit records with a clean version chain. **Bugs found by the evidence run, fixed + pinned (commits `8300e2d`, `2e81513`):** (1) all three web write call sites POSTed to `/v1/devices` — dead at the edge (405) — now the real WRITE_PATHS lanes; (2) `PendingPlacement` dropped `profile_id` → placed records had `profile_id: None` → readings folds empty — now carried on place only; (3) the shared audit sidecar leaked write-journal records (no `target`) into the decision lane → bell's `decisionIndex` crashed every fresh boot once any O7 write existed — `/v1/audit` now serves decision-shaped rows only, both mirrors byte-identical, regression pin each side. **Tests:** m4 **146** + m6 **171** pytest (3 new pins) · web **212** green · `tsc --noEmit` clean. **Honest scope notes:** (1) three evidence screenshots (`floor_markers`, `sidebar_cold_store`, `p13_added`) are stale/black-canvas frames — headless chromium captures the WebGL layer black under swiftshader; DOM/API assertions are the proof, screenshots supplementary (Mike deferred the retake until the UI fixes land). (2) Re-placement after `remove`, `inputs_used`, and remove-not-exposed: **built per Mike's 2026-12-29 rulings** (UUID identity `a9fe277`/`be2d6da`, `inputs_used` `e9dec55`/`9097fb6`, remove exposed `be2d6da`); profile-authoring (#12) still awaits his nod *(superseded same day: Mike ruled option (b) — datatype rides discovery; built `74edefb`, see the live-feed row below; the `write:profiles` editor stays a named seam)*. Display names (conflict-2 ruling) shipped `0a436a4`/`cdd0d4b`. (3) The emitter ships synthetic births; a real Sparkplug bridge is the production source (deferred under O7, named so it does not leak in). |
| Live feed + datatype inference (post-gate rulings, Mike-approved) | 2026-12-29 — built; sign-off pending (not self-certified) | **#12 datatype inference (`74edefb`):** typed emitter (`name:datatype` specs validated against the primitive vocabulary) + fold-time inference — `inferred` on every metric (null for legacy/unknown), never creates a binding, legacy births fold byte-identically. 5 new m4 tests. P12's "inferred {type}" chip on every typed row.<br>**Live feed (`2b30c40` + `924698e` + `4c9413f`):** `m4-live` emitter — deterministic 5-step NOMINAL/DRIFT/RECOVERY cycle, drift step fires a full probe verdict arc (`PROBE-NNNN` entity, `INQ-LIVE-NNNN` inspection), appends to **its own lane only** (`run/live.jsonl`), canonical log read-only; reasons text cites the real value + the declared 2.0–6.0 window from `quality.py`'s constants, and an import-time `_check_cycle()` refuses a dishonest cycle. Twin `--live-log`: canonical + live under **one contract** — continuing line numbers, stat fingerprint over BOTH files, missing lane = optional default, corrupt lane = last-good snapshot, torn tail dropped loudly. Gateway needed **no changes** (forwards all `/v1/` reads untouched; ack path unchanged). Stable violation ids derived at route level (`gate_failed:PROBE-NNNN#N`, numbered per occurrence — appends never renumber, acked never collide). `_cap` tail-keeping (`2b30c40`) so the growing lane's newest rows survive.<br>**The KPI boot-kill, found + fixed (`4c9413f`):** the drift arc's `entity_created` originally carried an order id; `kpi._order_ids` (per-order KPI contract) loudly refuses >1 order id per log → `/v1/kpis` (the web app's BOOT route) 500'd and the whole surface died at launch. Fix: the probe arc declares **no** order — verdict traffic, not production (the fold's `job_started` guard is `"always"`, absent job_id flows cleanly; violation identity unchanged). Pinned twice: arc-shape test asserts no `order_id`; a new end-to-end test folds a full cycle and demands `/v1/kpis` 200.<br>**Tests:** m4 **173** + m6 **173** pytest (incl. 16 live-feed tests with the two KPI regression pins) · web **218** green + `tsc --noEmit` clean.<br>**Live-stack evidence:** fresh `run/live.jsonl` growing on a 15 s tick; `/v1/kpis` + `/v1/events` + `/v1/alarms` all 200 **through the gateway**; drift fired `gate_failed:PROBE-0002#1` open. **CDP UI smoke PASS** (real chromium, fresh profile): bell badge ≥1 + worst-severity class → P9 row with evidence → engineer role pill → **real UI click** on Ack → gateway → audit lane grew by exactly **one** `ack` row (`actor: ops`, `origin: ui`, `target: gate_failed:PROBE-0002#1`) → bell decremented 2→1 → P12 rendered **"inferred float"** on the typed birth → canonical sha `b828439a…` **unchanged throughout**. This discharges O4's flagged UI-path sha re-run (flag #4).<br>**Honest scope notes:** (1) the live feed is a PoC loop emitter — the real Sparkplug bridge / sim scenario is the production source (named under O7, does not leak in). (2) O6's simulator-page green "Live" badge is still NOT built — this feed is the twin's lane, not per-source lifecycle data on `/v1/sim`; the badge question (O6 flag) stays Mike's. (3) Screenshots deferred until the final UI (Mike's standing call). |
| UI_REVIEW roll-in + fresh-boot fix (post-gate rulings, Mike-approved) | 2026-12-30 — built; sign-off pending (not self-certified) | **Mike's rulings, all built or dispositioned:** nav removal `8969b4a` · logo `6fcd4e4` · `.env.example` `2301c63` · P2 pills honest-empty `8b154f2` (flag #1) · `SIM-` chip face `e961d54` (flag #8c) · TODO.md gitignored `5f8fe17` (flag #6 — ignore verified via `git check-ignore`) · P11 recipient dropdown `69e7ee9` (flag #12's tail; notifier engine out of scope) · flags #2/#8a closed (reviewed/by-design), #3/#8b → m8, #7 accepted. **The fresh-boot fix (`af4f0bb`):** boot-time per-type history seed (`HISTORY_SEED_TYPES`, one typed `?type=X` fetch each, all under the cap today) + append-only `mergeEventRows` (union by the evidence `line` field both lanes stamp; same-reference-when-unchanged keeps the poll's change check free) + `historyTruncated` naming any seed gap; boot AND lane switch seed, steady-state polls merge. Rejected: `/v1/kpis` for panels (per-order contract; the KPI strip owns it), m4 `_cap` change (tail-keeping deliberate), client-side windowed counts (duplicate math — option (b) stays rejected). **Evidence:** web **233** green (7 new: merge dedupe/order/ref-equality/content-key fallback/seed-set coverage + TP/gate folds over the seeded union, the old headless-window zero pinned beside them) · `tsc --noEmit` + `vite build` clean · live-stack verification: served window lines 3086–4085 with **0** `entity_step_passed` (the headless window, reproduced) vs seed 1678 rows → merged 2303, TP **80/80** canonical, gates 80 pass / 478 fail · canonical sha `b828439a…` (263 lines) unchanged throughout. |
| Exit — non-technical walkthrough | — | — |

---

## Next

O1–O7 are built with evidence (verification log), every post-gate
ruling is built and committed too (#12 `74edefb` · live feed `2b30c40` +
`924698e` + `4c9413f` · display names `0a436a4`/`cdd0d4b` · UUID identity +
`inputs_used` + remove `a9fe277`/`be2d6da`/`e9dec55`/`9097fb6`), and the
2026-12-30 session closed out the UI_REVIEW roll-in, every flagged
decision, and the fresh-boot finding (`8969b4a` · `6fcd4e4` · `2301c63` ·
`b6aa84f` · `0c4a913` · `8b154f2` · `e961d54` · `5f8fe17` · `69e7ee9` ·
`af4f0bb`). **Everything unattended-doable for m7 is done.** What's left
is all Mike's:

1. **Sign-offs** close O1–O7 + the live-feed + roll-in rows in the
   verification log; then the root README milestone table gains its last
   row (conventions — added when a gate closes, so it stays Mike's last
   keystroke).
2. **Exit walkthrough** — Mike, unaided, as the supervisor persona (Q8);
   staging picked (Mike, 2026-12-30): **ack a live-feed violation** —
   bell → P9 → ack → one audit row, and the drift violation re-fires
   every cycle (`PROBE-NNNN` numbered per occurrence), so the path is
   always ready. Screenshots land in `assets/` as
   `milestone-7-app_exit_*`.
3. **Simulator retest** (m8 brief item 8) — Mike, after this session's
   changes; suspects in order if it still misbehaves.
4. **Windowed-throughput ruling** — roll-in item 4 / m8 brief item 4:
   (a) approve the throughput fold + windowed chart together, or
   (c) defer past Exit. Option (b) stays rejected (duplicate math). The
   fresh-boot gap that rode this item is fixed (`af4f0bb`) either way.
5. **Untracked gate-evidence PNGs** — 10 `milestone-7-app_o7_*.png` sit
   in `assets/` uncommitted; Mike's standing call: he updates them when
   the UI is final (O7's note 1: three were stale/black frames under
   swiftshader).
6. **Leaked-PAT scrub/rotate — CLOSED 2026-12-31, dropped from the list.**
   Mike's ruling: the PAT sits only in the separate
   `DTOps-devops-digital-twin/config.json.twbs.bootstrap` reference
   checkout; nothing from that tree was copied into this repo, so there
   is nothing here to scrub. (Rotation there, if he wants it, is off
   this list.)
7. **m8 sequencing nod** — Exit-first recommended; the pickup brief is
   written either way.

*Sources: `DRAFT.md` (roll-up) · `DESIGN.md` (UI catalog, 33/41 Nexus
screenshots + 6 webm frames) · ROADMAP gap #7 · root README milestone graph.*