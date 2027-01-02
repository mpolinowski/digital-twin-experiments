# milestone-9-app — Deployable

The leg that makes the stack **deployable**: the live store becomes
TimescaleDB (the canonical log stays sacred — the store is a
regenerable projection of it), the whole stack runs as one
`docker compose` command including a hardened broker, telemetry rides
the TSDB with retention that never touches the log, and devices join
the twin **dynamically** — a client that publishes the right payload to
the right topic becomes placeable automatically, with its readouts
rendered from a coded device template.

**Build order and gates:** [`MISSION.md`](MISSION.md) — the source of
truth. T1 (store swap) → T2 (one-command stack) → T3 (telemetry into
the TSDB) → T4 (the template registry) → T5 (dynamic onboarding) → T6
(observability + recovery). Every gate closes against explicit
criteria — tool output or Mike's sign-off, never self-certified. The
verification log in `MISSION.md` is the record of what closed and how.

## The device template registry (T4)

What a device **IS**, as data: metrics, units, ranges, coded zones —
`templates/`, one JSON file per template. The registry is the
vocabulary the stack and the surface both speak about devices; it is
**data, never code**, and it is fail-closed at the door.

### The files

Each template carries:

| field | what it is |
| --- | --- |
| `template_id` | the name devices are born under (T5's NBIRTH carries it) |
| `schema_version` | the registry's own version key — `templates/1` today |
| `standard_ref` | the schema's SOURCE, stated plainly — or the honest absence |
| `metrics[]` | id, value type, unit (omitted = the wire carries none), range where a standard defines one, coded zones |
| `readout` | the hint: `sparkline` / `gauge` / `jpeg` / `table` |
| `placement_profile` | the m7 P11 profile this template places devices under — or `null`, the honest absence |

The seeds:

- **temperature** — °C; IEC 60751 probe-class naming borrowed. Placed
  under `cold-store-temp`; sparkline.
- **vibration** — mm/s RMS; ISO 20816-1 zone bands A/B/C/D as coded
  thresholds (boundaries borrowed from ISO 20816-3:2022 Table A.2,
  Group 2 rigid: A/B 1.4, B/C 2.8, C/D 4.5). The first template where
  the readout **paints zones** — the registry drives rendering. Placed
  under `work-center-vibration`; sparkline.
- **humidity** — %RH, gauge. **pressure** — bar, gauge. Both name the
  absence: a unit convention, no standard behind the readout schema.
- **energy** — kWh; IEC 62053 meter-class naming borrowed. Sparkline.
- **camera** — the EXISTING INSTAR vocabulary (base64/JPEG snapshot,
  alarm state, trigger counter); the device's own vocabulary is its
  standard. Placed under `vision-cam`; jpeg.
- **generic** — the honest fallback: declares NO metrics, because a
  generic device's metrics arrive on the wire, named at birth. Table.

### Borrowed schemas, not certification

Every `standard_ref` names what the template borrows and where the
boundary sits: the standard's class tables, its zone bands, its unit
conventions. **Nobody claims certification of any device, probe, or
machine.** A zone band borrowed from ISO 20816 is a rendering schema,
not a statement that this plant's machines pass or fail anything — the
standard itself disclaims the boundaries as acceptance specifications.
Where there is no standard, the template says so (humidity, pressure,
camera, generic). The README's plain statement lives here, in every
`standard_ref`, and in the loader's refusal of a template that names
no source.

### The doors — fail-closed, by name

The registry is validated **at startup, at both entry points**
(`stack.py` the gateway, `twin.py` the twin — the T1 two-doors
precedent): every template parses and validates or the stack refuses
to start, and the refusal **names** the broken file and the field that
broke. A broken registry never serves invented facts.

- Unknown `schema_version` is **named, never guessed** (m6 R5's
  discipline): the claimed tag and the full known vocabulary appear in
  the refusal. The version key is a vocabulary — a new template schema
  JOINS it, never replaces it, so old devices keep replaying under the
  schema they were born with.
- Ranges, zones, value types, placement profiles: each validated
  against its own vocabulary (profiles/1's read primitives, the P11
  profile ids, contiguous ascending zones open at the top, `[from, to)`
  coding with a boundary riding the upper band).
- Missing registry: a named refusal listing every path tried — never
  an empty vocabulary.

**Path resolution** (first existing wins): an explicit argument >
`$TEMPLATE_REGISTRY_PATH` > `/opt/templates` (the image's explicit
COPY) > the repo's `templates/`. The knob is authoritative when set —
a typo'd knob that quietly served the packaged copy would be worse
than a refusal. The compose stack hardcodes `/opt/templates` in its
own environment blocks (container env is the only knob inside the
image); the knob is for running the pieces outside compose.

### The surface's copy

`milestone-7-app/web/src/device-templates.ts` imports the SAME seed
files at build time (JSON imports — data, no fetching, no logic):
hint resolution, the zone coding, the unit lookup (template-first,
the profile's vocabulary as fallback), and the id/profile lookups
(unknown: `undefined`, never a guess). The web suite pins the surface's
reads; the Python suite pins the validator; the parity tests pin that
where template and profile agree, the rendered bytes are identical.

Two divergences are **recorded, not reconciled**: the vibration
device's `status` rides the wire as a string while the profile's
vocabulary says int, and the camera's `alarm_state` rides as an int
while the profile says string. The template carries the wire's truth;
the profile keeps its own vocabulary; both render through the same
text branch, so the surface's bytes never changed. The divergence is
pinned in `tests/test_t4_templates.py` as a fact about the wire.

### Tests

- `tests/test_t4_templates.py` — the loader's vocabulary, every
  refusal by name, the seed facts against m4's profiles (the parity
  surface), the twin's door refusing a corrupt registry end to end
  (PG-dependent; skips by name when no server answers).
- `milestone-7-app/web/tests/device-templates.test.ts` — the
  surface's reads: hints, zone coding, unit fallback, lookups.
- The m8 suite (unmodified) stays the wire oracle: the template is
  the new DESCRIPTION of the same facts, and the camera/temp/vibration
  readouts re-render byte-identically.

## How to run

With the gates in: `run/dev.sh` brings up the container stack — Timescale
(host :5436), the hardened broker (host :18884, anonymous refused), a
one-shot migrate that seeds the schema, the twin (internal :8799), the
gateway (the only public twin surface, 127.0.0.1:8798), the sim, the web
surface, and Grafana (127.0.0.1:8801). Every bind is loopback-only and
every port is an `.env` knob (`PG_HOST_PORT` and friends) — the script
checks and echoes the SAME knobs compose interpolates, so the preflight
and the up-banner never lie about where things live. The browser's front
door is **http://127.0.0.1:8802** — not 8800, which the Langfuse stack
(a separate compose) holds for its own web. Broker/session config rides
`.env.example` (placeholders only; live values in the gitignored `.env`,
never in git). The store is Timescale, not a file: `run/dev.sh --down`
keeps the volumes (the store is the plant's memory); the `down -v` it
prints on the way out drops them, and the next up rebuilds via migrate.

**First start — the roster starts empty, on purpose.** The seed roster
carries no names ("names are the operator's, not ours") and nothing
bootstraps one, so a fresh stack answers `no roster user` to every
login attempt — that is the gate working, not a misconfiguration. The
FIRST user has their own door (Mike's 2027-01-02 ruling): the sign-in
card shows a **sign-up entry** to every visitor, and the EDGE decides.
On an empty roster it creates the first user — the reserved **Full**
rung, bound to `ops` (the one subject policies.json carries read + all
four writes) — and answers **201 with the landed record and no token**:
the bounce to login is real, the new name proves its own credential
there. The door opens ONCE — after the first user exists, every further
signup is a **403 naming itself**, a permanent verdict no retry can
change, which the surface renders verbatim. There is no pre-auth roster
probe: a fresh stack is not distinguishable by probing, only by asking.
Proven end-to-end 2027-01-02 on a fresh-volume stack, walked by Mike
himself: signup → 201 (full/ops), login → 200, second signup → 403
verbatim; the credential sidecar holds the scrypt hash only — no
plaintext in lane, store, or log.

After the first user, the UI's users menu (P13) manages names, and the
write:users lane is the wire path for more (this is the shape that used
to bootstrap the FIRST name — no longer needed for that):

    curl -X POST http://127.0.0.1:8798/v1/users \
      -H "Authorization: Bearer local-dev-token-ops" \
      -H 'Content-Type: application/json' \
      -d '{"action": "add", "username": "dev", "level": "engineer",
           "subject": "ops", "base_version": 1,
           "password": "local-dev-password"}'

Two shapes trip people up: the bearer is the TOKEN alone — `subject:token`
is the env-list shape, not the wire shape — and `base_version` is the
users doc's version you just read. The roster record lands in the audit
lane; the password lands ONLY in the credentials sidecar
(`/data/state/credentials.json`) as a scrypt hash — never in the lane,
the store, or any log. The `dev` name and `local-dev-password` above are
an EXAMPLE and a loopback placeholder password, like the dev tokens —
never a secret.

## The grounded Ask — a tool boundary, and its Langfuse mirror

The Twin answers an operator's question about the Food Processing Plant
— *"any open findings, and what is the latest packing event?"* — from
the twin's own events, findings and KPIs, with citations back to real
event ids. That grounded ask (`POST /v1/ask`) now runs **behind a tool
boundary**, and every ask is **mirrored to Langfuse**.

### Why a tool boundary

A later milestone has to **secure** the model call — policy, budget,
audit between the twin and the model. That seam only exists if the call
sits behind a named interface the gateway reaches through, not inline in
the gateway's source. So a new module, `ask_tool.py`, owns the **whole**
grounded ask: grounding reads → model call → citation validation. The
gateway's `_answer_ask` does one thing — hand the ask to the injected
tool — and **no tool injected is a named 503**, never a guess.

The tool is a hand-rolled **stdio MCP server** (JSON-RPC 2.0, protocol
`2024-11-05`, stdlib only) exposing one tool, `grounded_ask(question)`.
It is **ungated** — the AST whitelist scans `gateway.py` + `consumer.py`
and nothing else, so the gateway stays stdlib-only while the tool
carries the subprocess/JSON-RPC machinery. It is injected from
`stack.py`, never imported into the gateway.

**The contract did not move, only the owner.** The 502-never-guess rule
(a grounding failure is a 502, never a guessed answer), the citation
validation, and every error string are test-pinned and unchanged; the
tool answers in the exact payload shape the gateway always returned.

### The Langfuse mirror (fail-soft, no image change)

One ask = one trace: a root `grounded_ask` span plus three children —
`grounding`, `model_call` (a generation carrying the prompt and the
answer), `citation_validation`. It is **stdlib OTLP-JSON** — no SDK, no
exporter package, no image change — POSTed to Langfuse's OTLP traces
endpoint (`/api/public/otel/v1/traces`) with Basic auth from the
`LANGFUSE_*` keys (in `.env`; inert placeholders in `.env.example`).
**Fail-soft by construction:**
exports are fire-and-forget on daemon threads, the first failure is
named to stderr and then quiet — an ask never waits on, or fails because
of, its own mirror. **Keys ride only in the Authorization header; no
credential ever lands in a trace.**

One gotcha worth knowing: under Langfuse v4's `events_only` write mode a
trace's input/output are read off its **root observation** row, not the
canonical `langfuse.trace.*` pair — so the root span carries both
families, or the UI shows an empty ask. It is pinned in `ask_tool.py`.

### Seeing it

Bring the stack up (`./run/dev.sh`), ask a question through the surface
(or `curl` the edge), then open the trace in Langfuse. The gate and the
live `POST /v1/ask` are the mechanical proof; the visual look in the
Langfuse UI was Mike's (D10 — discharged 2027-01-02, shots below). The
full evidence is `MISSION.md`'s verification-log row "Ask tool +
Langfuse (post-Exit)".

## Shots from the run

*Mike's own screenshots — the run never regenerates them (D2's rule,
inherited). The Twin UI's front door is `127.0.0.1:8802` (8800 belongs
to Langfuse's web, D6).*

![The compose stack, whole — twin, gateway, sim, web, Timescale, broker and Grafana, with the Langfuse side (web, worker, ClickHouse, Postgres, Redis, MinIO) beside them; every container Up and healthy](./assets/milestone-9-docker-deploy.png)

![The Grafana dashboard with data — live telemetry per device+metric, 1-hour aggregates across 24h, and the per-bucket detail table, all read through the read-only twin_ro role](./assets/milestone-9-grafana-dashboard.png)

![The grounded ask answered — "Any open findings, and what is the latest packing event?" comes back with FND-TL-001 named open (nothing in the 263 events resolves it), the bundle's own gaps stated plainly (no telemetry_read details in it), and the latest packing pinned to EV-000246 at 08:37:00 — the answer cites, or it doesn't render](./assets/milestone-9-ask-popup.png)

![The never-guess contract rendered — "What is the current temperature in the PACKING room?" comes back "I can't answer that one from this bundle — there is no temperature data in it": the refusal names what the log actually covers, the specific gap (the telemetry_read payloads are absent), and the one plausible lead (FND-TL-001's transport outage) — a refusal is information, not an outage](./assets/milestone-9-ask-popup-never-guess.png)

![The Langfuse tracing list — every grounded ask lands as a trace with its spans, input, output and metadata; the mirror the ask tool writes is fail-soft, and the list shows it landed](./assets/milestone-9-langfuse-tracing.png)

![One ask, open — the 4-span tree (grounding, the generation, citation validation) with the question in and the grounded answer out; the answer names its own caveats (stale timestamp, no lifecycle event) because the edge grounds, never guesses](./assets/milestone-9-langfuse-tracing-details.png)

![The ask's latency shape in Langfuse's own dashboards — P95 ~8.7s per trace, the model call dominating while grounding runs in 0.02s](./assets/milestone-9-langfuse-dashboard-latency.png)

![The engine behind the model call — strata monitor: decode 152 tok/s, prefill 3,769 tok/s; the bridge the tool's llm_answer rides](./assets/milestone-9-strata-monitor.png)

## Status

Gates close against `MISSION.md`'s verification log — mechanically,
or with Mike's sign-off, never self-certified. **T1–T6, the Exit, and
the post-Exit rows are signed off (Mike, 2027-01-02)** — every row
closed mechanically first, then re-read at sign-off; the evidence
stands, nothing erased. What sign-off does NOT answer stays open as
named seams: D3 (invoice/bill source) · D4 (ack-triggers-mitigation) ·
D5 (broker certificates) · D7 (retention numbers before `--apply`) ·
D8 (Timescale image re-pin once Docker Hub recovers). The grounded-ask
tool boundary + Langfuse mirror and the stack-usability fixes ride the
same sign-off — see MISSION.md's verification log and the section above.
