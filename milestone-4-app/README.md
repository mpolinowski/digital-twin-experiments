# milestone-4-app — One Twin, Many Consumers

The operational layer on top of the honest listener: **hierarchy, state,
KPIs, and an API that knows how to say no.** An ISA-95 / IEC 62264-2
hierarchy as data (enterprise → site → area → work-center → machine),
guarded machine state machines (up-and-busy / down-pre-planned /
down-remedial, AMS 300-1 dynamic flows), an alarms + KPI service beside
the log (OEE, cycle time, WIP age, gate pass rates — pure folds,
advisory only), and a versioned read-only HTTP + MCP surface with RBAC
as policy-as-data enforced at the edge — the Ditto pattern, turned
inward.

Everything here honours the milestone-1/3 discipline: the canonical log
is append-only and never mutated, the hierarchy is data that fails loud
on an unresolved event (never a silent drop), derived state is a pure
fold of (events, t), the MCP surface has no write path to reach, and
tests use no mocks and no network. The ported core (registry/store/
adapter/lifecycle/health/process) arrives from milestone-3-app
unchanged except package names — the ported suite is the contract
against drift. The plant is never named: **Food Processing Plant** only.

**Gates, evidence, and deviations live in [MISSION.md](MISSION.md)** —
that file is the build spec and the verification log; this README points
at its goals, it does not restate them.

    uv sync --group dev
    uv run pytest tests/            # no network, no mocks
    uv run m4-hierarchy check       # contract ↔ registry ↔ floor consistency
    uv run m4-hierarchy resolve --events run/events.jsonl
    uv run m4-api                   # the versioned read-only surface