# milestone-4-app — One Twin, Many Consumers

**Status: built and verified.** All five gates (C1–C5) plus the unattended
REVIEW hardening pass, each with tool-output evidence in [MISSION.md](MISSION.md)
(including Docker transcripts for the stack). Suite: **90 passed** (`uv run
pytest tests/ -q`, no network, no mocks). Evidence artifacts regenerate under
`run/` (gitignored).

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

## Roadmap fit

Covers [ROADMAP](../ROADMAP.md) **Stage 3**:

| ROADMAP item | Gate | Where |
|---|---|---|
| 3.1 ISA-95 hierarchy | C1 | `hierarchy.py` + `hierarchy.json` (every committed-log event resolves) |
| 3.2 machine state machines | C2 | `statemachine.py` — states + transitions as events with guards |
| 3.3 KPIs + alarms | C3 | `kpi.py` + `alarms.py` — derived folds, advisory only |
| 3.4 versioned read-only API + RBAC | C4 | `api/server.py` (HTTP `/v1/`) + `api/mcp_server.py` (stdio) + `policies.json` |
| 3.5 containers / one-command stack | C5 | `deploy/` — broker + twin + consumer; **viewer containerization is a documented seam** (MISSION.md note: the ROADMAP names the viewer in compose; this leg ships the read path) |

Exit test: a second consumer uses the same API without touching internals;
an unauthorized caller is denied **by policy, at the edge**; and no write
path exists (AST-proven, not promised).

## Dependencies

One: `paho-mqtt>=2,<3` — ported from milestone-3-app (the adapter is the
twin's ear; same rationale, same constraint). The operational layer —
hierarchy, states, KPIs, API, MCP — is **stdlib-only**. The consumer is
proven stdlib-only by AST.

## Quickstart

    uv sync --group dev
    uv run pytest tests/            # 90 passed — no network, no mocks

    uv run m4-hierarchy check       # contract ↔ registry ↔ floor consistency
    uv run m4-hierarchy resolve --events run/events.jsonl
    uv run m4-state                 # machine state machines + no-drift fold (C2)
    uv run m4-kpi                   # KPI + alarms sidecar (C3)
    uv run m4-api                   # the versioned read-only HTTP surface (C4)
    uv run m4-mcp                   # the stdio MCP surface — ten tools, ALL reads (C4)
    uv run m4-consumer              # the second consumer — the exit test (C5)
    uv run m4-adapter               # ported: live ingestion (the twin's ear)
    uv run m4-health                # ported: the health doc

## Architecture

The canonical log is the single source of truth; KPIs, alarms, state, and
findings are **pure folds of (events, t)** written to sidecars — never
mutating the log. Policy lives in `policies.json`; denials quote it.

### Modules

| Module | Role |
|---|---|
| `hierarchy.py` | ISA-95 hierarchy as data — the tree every event resolves against (3.1); fails loud on an unresolved event |
| `statemachine.py` | Machine state machines — states + transitions as events with guards (3.2) |
| `kpi.py` | KPI service (3.3): derived, read-only, pure folds of (events, t) — OEE, cycle time, WIP age, gate pass rates |
| `alarms.py` | Alarms (3.3): severity → prepared sentence → findings sidecar |
| `api/server.py` | HTTP surface (3.4): stdlib `http.server`, versioned `/v1/` routes |
| `api/mcp_server.py` | Stdio MCP server (3.4): ten tools, ALL reads — read-only by design |
| `consumer.py` | Second-consumer CLI (3.5) — the whole app's exit test; touches nothing but `/v1/` |
| `adapter.py`, `emulator.py`, `lifecycle.py`, `health.py`, `process.py`, `quality.py`, `scenarios.py`, `store.py`, `registry.py`, `motion.py`, `zones.py` | Ported m3 core, unchanged except package names — the ported suite is the contract against drift |

### Data, not code

| File | Role |
|---|---|
| `hierarchy.json` | The ISA-95 tree — data the resolver checks every event against |
| `policies.json` | RBAC as policy-as-data — denials at the edge quote these rules |

## The dev stack (one command)

`deploy/` holds the containers: a **broker** (mosquitto), the **twin**
(the API surface over the canonical log, mounted read-only), and the
**consumer** (a second consumer — CLI — that touches nothing but the
`/v1/` API; the app's exit test, proven stdlib-only by AST).

    cd deploy
    cp .env.example .env            # tokens: config, never code (.env is gitignored)
    docker compose up -d --wait     # broker → twin → consumer, health-gated
    docker compose logs consumer    # the shift report, via /v1/
    docker compose down

Config stays out of the image: tokens arrive via `.env`, the broker
config is a mounted file, and derived state (findings sidecar) is the
stack's only writable corner. Denied callers get a 403 that quotes
`policies.json` — the denial happens at the edge, by policy-as-data,
and lands in the twin's access log. The consumer reuses the twin
image: one build, two roles.

Note what the stack does *not* do: it doesn't ingest. The live adapter
path needs a real camera and stays an evidence-run tool; a stack that
pretended to stream would be theatre. The broker rides along because
the wire contract is real — the emulator→broker→adapter feed is
testable against it — but `docker compose up` claims exactly what it
serves.

## Verify the edge yourself

This milestone's claim is *an API that knows how to say no*. Everything below
runs against the local stack — you'll need Docker, but no camera, no plant, and
nothing leaves loopback — and the canonical log is fixed (263 events), so the
numbers reproduce exactly. Tokens come from `.env` (config, never code); every
command keeps the token *value* in a shell variable, so no secret reaches the
screen.

### Bring up the stack

    cd deploy
    cp .env.example .env          # once — tokens are config, never code
    docker compose up -d --wait   # broker → twin → consumer, health-gated
    docker compose ps

Broker and twin both report **Up (healthy)**, ports bound to `127.0.0.1` only —
the stack is never exposed to your network, so it needs no firewall rules
(loopback traffic never touches the firewall's incoming chain):

    SERVICE    STATUS               PORTS
    broker     Up (healthy)         127.0.0.1:18883->1883/tcp
    twin       Up (healthy)         127.0.0.1:8799->8799/tcp

The consumer is one-shot: it exits `0` after emitting the report, so it drops
off `ps` — `docker compose ps -a` still shows it as `Exited (0)`.

### The exit test — the report arrives via `/v1/` only

    docker compose logs consumer

    == Food Processing Plant — shift report (via /v1/) ==
    health     ok — 263 events, 2026-12-25T06:00:00 → 2026-12-25T10:06:00
    oee        1.0  (availability 1.0 × performance 1.0 × quality 1.0)
    gates      80/80 pass (rate 1.0)
    cycle      production 158 min, order 174 min (07:12 → 09:50 → 10:06)
    wip        0 units at close
    alarms     0 violations (as_of 2026-12-25T10:06:00)
    telemetry cold_store temp_c: 3.8 @07:20, 4.1 @07:40, 3.9 @08:00
    evidence   /data/events.jsonl — 263 events, as_of 2026-12-25T10:06:00

The whole exit test in one block: every number arrived through the HTTP surface
and nothing else. The consumer imports zero `milestone_4_app` modules —
`tests/test_c5.py` proves it by AST — so this report *cannot* exist unless the
API is the only door.

### The denial — policy-as-data at the edge

`auditor` is allowed `read` but denied `read:kpis`, so `/v1/kpis` is its wall.
A **valid** token held by a **denied** subject earns a 403 that names the rule:

    # Pull the auditor token into a variable — the value never prints
    AUDITOR_TOKEN=*** '^M4_API_TOKENS=*** .env | cut -d= -f2- | tr ',' '\n' | grep '^auditor:' | cut -d: -f2 | tr -d '"')

    curl -s -H "Authorization: Bearer $AUDITOR_TOKEN" \
         http://127.0.0.1:8799/v1/kpis | python3 -m json.tool

    {
        "action": "read:kpis",
        "detail": "denied: policies.json denies 'read:kpis' for 'auditor' (deny wins)",
        "error": "forbidden",
        "subject": "auditor"
    }

The denial quotes `policies.json` by name, and the twin's access log records the
same request — look for the 403 in the last lines (the source IP is your docker
bridge gateway):

    docker compose logs twin --tail 5

    m4-api: 172.19.0.1 "GET /v1/kpis HTTP/1.1" 403 -

### Two layers, two answers

Authentication and authorization fail *differently*, and that's the design. A
bad or missing token never reaches policy — it's turned away at the door with a
401 and **no** policy citation:

    curl -s -o /dev/null -w "%{http_code}\n" \
         -H "Authorization: Bearer ***" http://127.0.0.1:8799/v1/health

    401

A valid token for a denied subject gets the 403 above. The edge answers **401**
to "who are you?" and **403** to "you may not" — both layers in one picture,
which is the whole Stage-3 argument.

### Tear down

    docker compose down

## Evidence

`run/` artifacts are gitignored — they regenerate from the commands above;
the recorded verification (including Docker transcripts) lives in
[MISSION.md](MISSION.md).

| Artifact | Shape | What it shows |
|---|---|---|
| `run/findings.jsonl` | 3 records | Alarm findings sidecar — severity → sentence, derived from the log |
| `run/kpi.jsonl` | 1 record | The KPI fold (OEE / cycle time / WIP age / gate pass rates) |
| `run/events.jsonl` | the canonical shift | Same log every milestone produces; the ported suite pins it |

## Screenshots — shot list (to capture)

Files land in `assets/`, committed as-is; never regenerated or renamed by
the agent. Each caption cites the gate the shot proves.

- [ ] `m4-01-stack-healthy.png` — `docker compose ps`: every service healthy,
      broker → twin → consumer health-gated (C5).
- [ ] `m4-02-consumer-report.png` — `docker compose logs consumer`: the shift
      report rendered **via `/v1/` only** — no internals touched (exit test).
- [ ] `m4-03-denial.png` — denied caller: the 403 quoting `policies.json`,
      beside the twin's access log line (C4, policy-as-data at the edge).
- [ ] `m4-04-kpi-table.png` — `m4-kpi` output: OEE / cycle time / WIP age /
      gate pass rates, each citing the events it folds (C3).
- [ ] `m4-05-mcp-session.png` — an agent session reading the twin through
      `m4-mcp`: ten tools, all reads, no write path to reach (C4).

## Conventions

- Canonical log append-only; sidecars (findings, KPI) are the only derived writes.
- Hierarchy and policy are **data** (`hierarchy.json`, `policies.json`) — the code fails loud, never drops silently.
- Read-only by design: no write path exists in the API surface (AST-proven).
- No mocks, no network in tests; real sqlite files and real event logs.
- The consumer reuses the twin image — one build, two roles.
- The plant is never named: **Food Processing Plant** only.
- Mike's screenshots: `assets/`, as-is.

## Tests

`test_c1` … `test_c5` — one file per gate.

    uv run pytest tests/ -q    # 90 passed
