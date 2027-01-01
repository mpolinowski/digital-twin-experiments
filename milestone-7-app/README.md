# milestone-7-app — The Operator Surface

The twin becomes **the thing operators actually watch**: an operator-facing
web app over the existing read-only `/v1/` stack — the plant-dashboard UI
paradigm, not an engineering tool. A non-technical employee, scoped to their
role, reads plant state, sees alarms, and resolves a finding **without an
engineer in the room.**

This app adds **no backend capability**. It is just another consumer of
`/v1/` — the UI talks to the gateway, the gateway enforces RBAC at the
edge from `policies.json`, and the app renders only what arrives. The
canonical log stays sacred: the only write-like actions are human-approved
alarm/finding acks + resolves, recorded in the audit lane, with the log
sha256-identical afterwards.

**Build order and gates:** [`MISSION.md`](MISSION.md) — the source of
truth. Phases O1–O7 + a non-technical walkthrough exit test, each closed
against explicit criteria (tool output or Mike's sign-off — never
self-certified).

## Status

**O1–O7 built — every gate + the Exit signed off (Mike, 2027-01-01).**
Superseded by [milestone-8-app](../milestone-8-app/) — the
production-readiness leg (SQL live store, broker ingestion, login) reuses
this surface and re-runs the O7 wire contract green against the new
store.
Live stack: the shell (sidebar nav, KPI strip, hierarchy navigation), the
`/v1/` data path through the m6 gateway, the Babylon floor (the m2 lift),
pop-ups P1/P2/P5/P7/P8/P9, the O7 device surfaces (P10 detail, P11 config,
P12 manage/binding, P13 users), the decisions write path (audit lane;
canonical log sha256-identical after), cited insights (ask + findings +
ADVISORY recs), the named sim lane, and the live feed. Tests: every suite
green — the runners are the source of truth; exact counts drift with every
suite that grows, so none are pinned here. Two scope changes were
Mike-approved on top of the original O1:

- **Perception-health route** — `/v1/perception-health` on the twin (m4),
  mirrored at the m6 gateway. Action `read:perception` (deliberately *not*
  `read:health`, so a contractor's narrow grant doesn't widen). With no
  ingest log wired it answers an honest `503` — "unknown is not healthy."
- **Energy telemetry** — a deterministic *virtual meter* (m4/m6 `energy.py`)
  derives modeled kWh from the frozen canonical log through the same
  statemachine fold OEE uses. Output is a regenerable sidecar
  (`run/energy.jsonl`); every reading carries its `basis` ("modeled …
  virtual meter, not measured"). The canonical log is untouched.

Post-gate rulings, built and signed off alongside the gates:

- **Datatype inference (#12)** — datatype rides discovery; the fold infers
  the primitive (`inferred` on every metric, null for legacy/unknown) and
  never creates a binding. P12 shows an "inferred {type}" chip on every
  typed row.
- **Live feed** — `m4-live` appends a deterministic NOMINAL/DRIFT/RECOVERY
  cycle to `run/live.jsonl`; the twin folds it through `--live-log` under
  the same contract as the canonical log, so the LIVE toggle rides a moving
  tail. Violations carry stable per-occurrence ids, and `_cap` keeps the
  tail so the growing lane's newest rows survive.
- **Two robustness fixes from the 2026-12-30 live-testing session:**
  - *The P2 pop-up summarizes* — `/v1/alarms` is the full truth by design;
    the pop-up renders a 10-row window in route order plus an honest
    overflow count pointing at P9. The overnight incident (632 violations
    as a chip wall) can't recur. `8937f44`
  - *The render failure is named* — no WebGL (or a dead driver) no longer
    kills the floor package silently: the stage explains itself, and the
    clock, panels, and pop-ups keep working without the 3D view. `7c25577`

Later scope changes (the gateway write path, `POST /v1/ask`, `GET /v1/sim`,
`/v1/layout`) are logged per-gate in the
[verification log](MISSION.md#verification-log). Nothing remains open —
the flagged decisions, the Exit walkthrough (staging: the live-feed ack
path), every gate sign-off, and the root README row are all closed
(Mike, 2027-01-01). This leg is superseded by
[milestone-8-app](../milestone-8-app/).

## Architecture

One data path, one write lane. The browser never touches a log, a fold,
or a backend module — it is a consumer of `/v1/` like any other.

![milestone-7-app architecture — the run lanes (canonical log, ingest, energy, live, discovery) folding into the read-only twin, the m6 gateway as the only edge — authn, RBAC, narrow writes — human-approved decisions terminating at the append-only audit sidecar, and the operator surface consuming only /v1/](./assets/milestone-7-app_architecture.png)

The lanes come in two families. The **canonical log** is sacred —
sha256-gated, read-only, never written by anything in this app. Everything
else is a **run artifact**: derived, local, regenerable (the energy sidecar
from the canonical log alone; the live and discovery lanes are emitters'
own output; the audit lane is where the app's only writes — human-approved
ack/resolve decisions — terminate). The canonical log is byte-identical
after every decision; that is the gate, not a hope.

## Gate shots

One run of the surface per gate, re-taken 2026-12-31 after the `--sim-root`
/ 503 fixes. The [verification log](MISSION.md#verification-log) pins what
each shot proves; these captions say what is on screen.

### O1 — the shell knows no domains

![The operator shell at boot — devices sidebar, KPI strip, doorway tabs, shop-floor plan](./assets/milestone-7-app_o1_shell.png)

The shell at boot: devices-tree sidebar with placed sensors and their live
read-outs, the KPI strip, doorway tabs, and the floor plan — every number a
pure render of what the edge delivered, nothing hardcoded.

![Perception health and the modeled energy KPI](./assets/milestone-7-app_o1_energy_health.png)

The O1 scope-change evidence: perception health names CAM-224 offline with
its silence threshold and the stale `ingest/1` schema stamp — "the legacy
era is named, never hidden" — beside the modeled energy KPI. Shot against
the pre-redesign shell; the routes it evidences are unchanged.

### O2 — the floor and its detail

![The floor mid-shift — 20 units on floor, throughput per station](./assets/milestone-7-app_o2_floor.png)

The floor mid-shift: units moving through canning and packing, throughput
bars per station, cold store in band — the m2 lift over `/v1/layout`, now
behind the gateway's RBAC edge.

![P1 unit detail — status facts and the plan-vs-actual curve](./assets/milestone-7-app_o2_p1.png)

P1: the unit's status facts beside the plan-vs-actual curve over
boundary-named steps — the curve the `--sim-root` fix restored — with
"Plan held" where the fold's findings and deltas are both empty.

![P2 zone pop-up — CANNING plan, key figures, temperature pills](./assets/milestone-7-app_o2_p2.png)

P2 on CANNING: zone plan, key figures, and station-temperature pills that
fill only where telemetry exists — the log records temperature for the cold
store alone, and the empty pills say so instead of inventing series.

![P8 traceability — lot list beside the selected box's step trace](./assets/milestone-7-app_o2_p8.png)

P8: the lot list beside BOXOUT-4's trace — step, in, out, QC-pass chips,
can ids — the record read backwards from a unit.

### O3 — roles, absent not hidden

Same data under three rungs, switched in the header with no reload and no
refetch — a refetch would lie about why the surface changed.

![Viewer rung — read-only surface, violations in the gates rail](./assets/milestone-7-app_o3_viewer.png)

Viewer: the read-only surface at a scrubbed clock — live-lane gate failures
in the gates rail, no write controls anywhere.

![Operator rung — the same data plus the order surface](./assets/milestone-7-app_o3_operator.png)

Operator: the same read-only data with the Orders tab live — the rung O4's
ack/resolve write path lands on.

![Engineer rung — Manage devices, Users and Simulator nav appear](./assets/milestone-7-app_o3_engineer.png)

Engineer: the configure additions appear — Manage devices, Users, Simulator
nav and per-device wrench icons. Absent-not-hidden: the lower rungs simply
don't carry them, never show them greyed.

### O4 — alarms are the only writes

![P9 behind the bell — live-lane gate failures as actionable rows](./assets/milestone-7-app_o4_bell_p9.png)

P9, the bell's only surface: the live lane's gate failures as rows with Ack
and Resolve — the gateway's narrow write path — the first row already acked
and its Resolve spent.

![The audit lane — acks and approves, newest-first](./assets/milestone-7-app_o4_logs.png)

The audit lane: where the app's only writes terminate. Time, actor, target,
action, origin — actor and origin rendered from the record (human), never
invented.

![P5 maintenance — open gate failures as tasks, WHEN empty](./assets/milestone-7-app_o4_p5.png)

P5: the live lane's open gate failures as maintenance tasks; the WHEN column
is honestly empty — scheduling arrives with a later gate, and the surface
carries that note rather than a fake date.

![P7 event log — plain-language rows, actor column "—"](./assets/milestone-7-app_o4_p7.png)

P7: canonical events newest-first in plain language; the actor column reads
"—" because the log carries no actor field — named, never filled.

### O5 — insights cite, or they don't render

![Quality fold — banded charts with the contract's threshold lines](./assets/milestone-7-app_o5_quality.png)

The quality fold: scored gates on banded charts with the contract's own
threshold lines, boolean gates counted below — a pass/fail on a banded axis
is a data lie, so the two never share a scale.

![AI panel — scoped object and task, inert assistant seam](./assets/milestone-7-app_o5_ai_panel.png)

The AI panel scoped and honest: object + task pickers with a pre-seeded
prompt, an inert "Open in AI Assistant" seam, unbanded models counted and
never plotted, and the findings strip's empty state named.

![Ask the factory — a grounded answer with EV citation chips](./assets/milestone-7-app_o5_ask_answered.png)

A grounded answer: the shift summarised from the twin's own data, every
claim carrying `[EV-…]` chips — and the one thing clearly off (the 0/27
cold-chain probe) named with its evidence rows.

![P7 opened by a citation click — the log at the cited event](./assets/milestone-7-app_o5_p7_deeplink.png)

The citation deep-link: clicking an EV chip opens P7 at exactly the cited
event — the pack and inspection rows in the log's own words.

![ADVISORY recommendations — advice, never orders](./assets/milestone-7-app_o5_recs_approved.png)

ADVISORY recommendations: advice, never orders — each rec cites its evidence
row, and approval lands in the audit lane; nothing executes.

![The audit lane after approval — ADVISORY approves beside the acks](./assets/milestone-7-app_o5_logs_approve.png)

The audit lane after approval: the ADVISORY approves sit beside O4's acks —
one lane, append-only, nothing overwriting anything.

### O6 — the lane is named, always

The header's lane pill is the surface's lane switch — green LIVE for the
physical fold, amber SIM for the sim lane, naming itself after the running
scenario. Both lanes appear below, each shot's pill naming the fold it
read; the verification log pins what each proves.

![The physical lane at rest — LIVE pill, scrubbed clock](./assets/milestone-7-app_o6_physical_lane.png)

The physical lane: LIVE pill, scrubbed clock, gates rail quiet — the lane
the surface defaults to, named in the header every time.

![P1 on the physical lane — plan-vs-actual with unit-step markers](./assets/milestone-7-app_o6_p1_curve_physical.png)

P1 on the physical lane: plan-vs-actual with unit-step markers on the
boundary-named axis, plan held where the fold's findings are empty.

![P1 on the sim lane — the scenario's named gap, no invented chart](./assets/milestone-7-app_o6_p1_scenario_named_gap.png)

P1 on the sim lane, amber pill: plan-vs-actual for a sim-era unit over the
boundary-named steps, and the scenario's gap named in words — "Plan held —
the fold's findings and deltas are both empty" — never drawn as a chart
that isn't there.

![P7 on the sim lane — every row wearing its SIM source chip](./assets/milestone-7-app_o6_p7_sim_chip.png)

P7 on the sim fold: every row carries its amber `SIM` source chip — the
log's own statement of where it came from — including the vision-inspection
rows in the sim fold's schema (colour/damage/discolouration/size) and the
BOXOUT-3/4 pack rows. Behind the modal, the shop floor names the sim
lane's honest limit: findings are physical-lane only.

![The Simulator, Engineer-only — the m5 artifacts as rows](./assets/milestone-7-app_o6_sim_menu.png)

The Simulator, Engineer-only: the m5 artifacts as rows — scenario, problem
group, the question it asks, event count, state. The edge serves files here
and folds no math.

![The what-if report — injected fault, run summary, SIM- citation chips](./assets/milestone-7-app_o6_whatif_report.png)

The what-if report at depth two: the scenario's injected fault (quality at
0.25×, window 130–160 min), its run summary, and citation chips carrying
`SIM-` ids — a what-if, named as such, never contaminating what-did.

![The sim lane named — amber SIM pill and P9's named gap alone](./assets/milestone-7-app_o6_sim_p9_named_gap.png)

The sim lane, named: amber SIM pill, bell quiet, and P9 rendering its named
gap alone — the edge serves alarms and audit on the physical lane only, and
the surface says so rather than faking a count.

### O7 — devices are onboarded by a human

![P10 device detail — profile, point, read-out, history sparkline](./assets/milestone-7-app_o7_p10_readout.png)

P10: profile, room, point, version, and the live read-out with its history
sparkline; Remove's note names the discipline — the journal is masked, never
rewritten, and a re-placement is a new item.

![P11 configuration — the rule doc on a base version, inert notify](./assets/milestone-7-app_o7_p11_config.png)

P11: the rule doc as JSON on a base version — a stale write is refused by
the edge — and notify recipients present-but-inert: no notifier exists, and
the form says so rather than implying delivery.

![P12 the pool — discovered devices beside assigned ones](./assets/milestone-7-app_o7_p12_pool.png)

P12: discovered devices beside assigned ones — onboarding is a human act,
and profiles are authored in the repo; the UI binds existing ones only.

![P12 mid-binding — metric to primitive with the inferred-datatype chip](./assets/milestone-7-app_o7_p12_binding.png)

P12 mid-binding: metric → primitive with the inferred-datatype chip
(`float · degC`, inferred float) — datatype rides discovery; the fold infers
it and never creates a binding from a guess.

![P13 users — versioned roster, add-user form, notifications inert](./assets/milestone-7-app_o7_p13_users.png)

P13: the roster on a versioned base (stale writes refused), the add-user
form, and notifications rendered DEACTIVATED — present-but-inert, carrying
no behaviour and never implying delivery.

## Run it

**Dev loop** — the way to see it work. Starts the twin, the live feed, the
m6 gateway, and the Vite dev server together:

    run/dev.sh        # twin :8799 + gateway :8798 + Vite :5173; Ctrl-C stops all

Vite proxies `/v1/` to the **gateway** — the topology production runs (authn
+ RBAC at the edge, twin upstream behind it) — and injects the dev bearer
(`M7_DEV_TOKEN`, default `local-dev-token`), so no token lands in the bundle.
The energy sidecar self-heals if missing (regenerated from the canonical
log); the ingest log is deliberately NOT auto-created — perception-health
answers an honest `503` without it. Prereqs: `milestone-4-app` built
(`.venv/bin/m4-api` present) and `milestone-6-app` present (gateway + policy).

The live lane (`run/live.jsonl`) is derived and regenerable: delete it for
a clean test surface — the twin treats a missing lane as optional, and
`m4-live` recreates it on the next dev.sh run.

Ports bind to localhost:

```bash
5173 → Vite (the UI)
8798 → gateway
8799 → twin / m4-api

# what's actually running right now:
ss -tlnp | grep -E ':(5173|8798|8799)'
```


**Built + served** (static only):

    cd web && npm run build          # tests + tsc + vite build → web/dist
    cd .. && uv run milestone-7-app  # serves web/dist on :8080

That server proxies **nothing** — `/v1/` answers a legible `404`
(`not_proxied`) on purpose. The real RBAC edge is the m6 gateway, which
`run/dev.sh` starts for the dev loop (O3+); the static server exists to
smoke-test the built bundle, nothing more. Its wire is byte-level
tested: a traversal attempt gets exactly **one** 403 (one response per
request, by construction), a NUL byte a 400, an encoded `/v1/` the JSON
`not_proxied`. The raw-socket tests read the whole stream — urllib's
first-response blindness once let a double response ship.
