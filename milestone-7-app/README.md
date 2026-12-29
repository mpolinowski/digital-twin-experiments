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
truth. Phases O1–O6 + a non-technical walkthrough exit test, each closed
against explicit criteria (tool output or Mike's sign-off — never
self-certified).

## Status

**O1–O6 built — gates open, pending Mike's sign-off (never self-certified).**
Live: the shell (sidebar nav, KPI strip, hierarchy navigation), the `/v1/`
data path through the m6 gateway, the Babylon floor (the m2 lift), pop-ups
P1/P2/P5/P7/P8/P9, the decisions write path (audit lane; canonical log
sha256-identical after), cited insights (ask + findings + ADVISORY recs),
and the named sim lane. Tests: **182** web · **13** m7 pytest · **117**
m4 · **165** m6 — all green. Two scope changes were Mike-approved on top
of the original O1:

- **Perception-health route** — `/v1/perception-health` on the twin (m4),
  mirrored at the m6 gateway. Action `read:perception` (deliberately *not*
  `read:health`, so a contractor's narrow grant doesn't widen). With no
  ingest log wired it answers an honest `503` — "unknown is not healthy."
- **Energy telemetry** — a deterministic *virtual meter* (m4/m6 `energy.py`)
  derives modeled kWh from the frozen canonical log through the same
  statemachine fold OEE uses. Output is a regenerable sidecar
  (`run/energy.jsonl`); every reading carries its `basis` ("modeled …
  virtual meter, not measured"). The canonical log is untouched.

Later scope changes (the gateway write path, `POST /v1/ask`, `GET /v1/sim`,
`/v1/layout`) are logged per-gate in the
[verification log](MISSION.md#verification-log). The **Exit** — the
non-technical walkthrough — is the only gate left.

## Run it

**Dev loop** — the way to see it work. Starts the twin, the m6 gateway, and
the Vite dev server together:

    run/dev.sh        # twin :8799 + gateway :8798 + Vite :5173; Ctrl-C stops all

Vite proxies `/v1/` to the **gateway** — the topology production runs (authn
+ RBAC at the edge, twin upstream behind it) — and injects the dev bearer
(`M7_DEV_TOKEN`, default `local-dev-token`), so no token lands in the bundle.
The energy sidecar self-heals if missing (regenerated from the canonical
log); the ingest log is deliberately NOT auto-created — perception-health
answers an honest `503` without it. Prereqs: `milestone-4-app` built
(`.venv/bin/m4-api` present) and `milestone-6-app` present (gateway + policy).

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
