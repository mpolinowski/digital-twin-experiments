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

**O1 built — gate open, pending Mike's sign-off.** The shell (sidebar nav,
KPI strip, hierarchy navigation), the `/v1/` data path, and the i18n
scaffold are live — plus the two scope changes Mike approved on top of the
original O1:

- **Perception-health route** — `/v1/perception-health` on the twin (m4),
  mirrored at the m6 gateway. Action `read:perception` (deliberately *not*
  `read:health`, so a contractor's narrow grant doesn't widen). With no
  ingest log wired it answers an honest `503` — "unknown is not healthy."
- **Energy telemetry** — a deterministic *virtual meter* (m4/m6 `energy.py`)
  derives modeled kWh from the frozen canonical log through the same
  statemachine fold OEE uses. Output is a regenerable sidecar
  (`run/energy.jsonl`); every reading carries its `basis` ("modeled …
  virtual meter, not measured"). The canonical log is untouched.

Evidence (test counts, `curl` shapes, screenshot) is in the
[verification log](MISSION.md#verification-log). Nothing here is
self-certified — the gate closes on Mike's confirmation.

## Run it

**Dev loop** — the way to see it work. Starts the twin's `/v1/` edge and the
Vite dev server together:

    run/dev.sh        # twin on :8799 + Vite on :5173; Ctrl-C stops both

Vite proxies `/v1/` to the twin and injects the dev bearer (`M7_DEV_TOKEN`,
default `local-dev-token`), so no token lands in the bundle. The energy
sidecar self-heals if missing (regenerated from the canonical log). Prereq:
`milestone-4-app` built (`.venv/bin/m4-api` present).

**Built + served** (static only):

    cd web && npm run build          # tests + tsc + vite build → web/dist
    cd .. && uv run milestone-7-app  # serves web/dist on :8080

That server proxies **nothing** — `/v1/` answers a legible `404`
(`not_proxied`) on purpose. The real RBAC edge is the m6 gateway, which
lands at O3; until then the app reads straight off the twin in dev.