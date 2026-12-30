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

**O1–O7 built — gates open, pending Mike's sign-off (never self-certified).**
Live stack: the shell (sidebar nav, KPI strip, hierarchy navigation), the
`/v1/` data path through the m6 gateway, the Babylon floor (the m2 lift),
pop-ups P1/P2/P5/P7/P8/P9, the O7 device surfaces (P10 detail, P11 config,
P12 manage/binding, P13 users), the decisions write path (audit lane;
canonical log sha256-identical after), cited insights (ask + findings +
ADVISORY recs), the named sim lane, and the live feed. Tests: **222** web ·
**13** m7 pytest · **173** m4 · **173** m6 — all green. Two scope changes
were Mike-approved on top of the original O1:

- **Perception-health route** — `/v1/perception-health` on the twin (m4),
  mirrored at the m6 gateway. Action `read:perception` (deliberately *not*
  `read:health`, so a contractor's narrow grant doesn't widen). With no
  ingest log wired it answers an honest `503` — "unknown is not healthy."
- **Energy telemetry** — a deterministic *virtual meter* (m4/m6 `energy.py`)
  derives modeled kWh from the frozen canonical log through the same
  statemachine fold OEE uses. Output is a regenerable sidecar
  (`run/energy.jsonl`); every reading carries its `basis` ("modeled …
  virtual meter, not measured"). The canonical log is untouched.

Post-gate rulings, built and pending sign-off alongside the gates:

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
[verification log](MISSION.md#verification-log). What remains is all
Mike's: the open flagged decisions, the Exit staging pick, the
non-technical walkthrough, the gate sign-offs, and the root README row.

## Architecture

One data path, one write lane. The browser never touches a log, a fold,
or a backend module — it is a consumer of `/v1/` like any other:

```mermaid
flowchart LR
    subgraph LANES["run artifacts — sidecars, never the canonical log"]
        CANON["canonical log<br/>m1 run/events.jsonl<br/>sacred · sha256-gated"]
        INGEST["ingest log<br/>m3 artifact"]
        ENERGY["energy sidecar<br/>virtual meter · regenerable"]
        LIVE["live feed<br/>m4-live: NOMINAL / DRIFT / RECOVERY"]
        DISC["discovery lane<br/>device_discovered records"]
    end

    TWIN["twin — m4-api :8799<br/>one fold over all lanes<br/>/v1/ routes: events · kpis · alarms ·<br/>devices · hierarchy · findings · ask"]

    subgraph EDGE["m6 gateway :8798 — the only edge"]
        RBAC["authn + RBAC<br/>policies.json decides what arrives"]
        AUDIT[("audit lane<br/>run/audit.jsonl · append-only")]
    end

    subgraph UI["web — the operator surface"]
        SHELL["shell: sidebar · KPI strip"]
        FLOOR["floor: Babylon plan view · clock · panels<br/>(named failure when WebGL is absent)"]
        POPS["pop-ups: P1 P2 P5 P7 P8 P9 · P10–P13 devices"]
    end

    CANON --> TWIN
    INGEST --> TWIN
    ENERGY --> TWIN
    LIVE -->|"twin --live-log"| TWIN
    DISC -->|"twin --discovery-log"| TWIN
    UI -->|"/v1/ reads (bearer included)"| RBAC
    RBAC -->|"forwards upstream"| TWIN
    TWIN -->|"only what the fold computes"| RBAC
    RBAC -->|"only what arrives"| UI
    UI -->|"writes: human-approved ack/resolve"| RBAC
    RBAC -->|"decisions only — append"| AUDIT
    AUDIT -.->|"ack state readable back through the edge"| TWIN
```

The lanes come in two families. The **canonical log** is sacred —
sha256-gated, read-only, never written by anything in this app. Everything
else is a **run artifact**: derived, local, regenerable (the energy sidecar
from the canonical log alone; the live and discovery lanes are emitters'
own output; the audit lane is where the app's only writes — human-approved
ack/resolve decisions — terminate). The canonical log is byte-identical
after every decision; that is the gate, not a hope.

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
