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

Scaffold. O1 (the shell knows no domains) is next. See MISSION.md.

## Run it

(landing with O1 — `run/dev.sh` brings up the API + the Vite dev server)