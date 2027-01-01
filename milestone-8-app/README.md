# milestone-8-app — Production Readiness

The leg that takes the stack out of PoC shape: **the live store becomes
SQLite** (the canonical log stays sacred — SQL is the live store and write
surface, never a replacement), **the stack ingests from a real broker**
under Sparkplug discipline (Paho client behind the gateway, sim publisher
for NBIRTH/NDEATH/NDATA), and **every decision lands against a person**
(login replaces the role switcher; the audit lane's actor is the username,
bound subject behind it). Plus the material-fulfillment KPI fold and the
Babylon bundle split.

Nothing m7 shipped changes shape on screen: the wire contracts move to
SQL, the behavior stays byte-identical, and the O7 wire tests re-run green.

**Build order and gates:** [`MISSION.md`](MISSION.md) — the source of
truth. Cluster T1 (SQL) → T2 (broker) → T3 (login); T4 (KPI) independent;
T5 (bundle split) rides infrastructure touches. Every gate closes against
explicit criteria — tool output or Mike's sign-off, never self-certified.

## Architecture

One data path in, one identity at the edge: `sim → broker → bridge → the
SQL live store`, with the m8 gateway as the only edge the browser talks
to — login replaces the role switcher, every decision lands against a
username, and writes land twice, into the SQLite live store
(`run/twin.db`) and the audit sidecar. The twin folds the run lanes under
one contract and serves `/v1/devices` off the same store; the canonical
log stays sacred, and the store is a regenerable projection of it.
Editable source: `src/milestone_8_app/` — `store.py`, `bridge.py`,
`session.py`, `live.py`, `sim.py`, `stack.py`, `migrate.py`, `config.py`.

![milestone-8-app architecture — SIM- devices publish NBIRTH/NDEATH/NDATA to a loopback broker, the paho bridge rides inside the m8 gateway (the only edge), writes land in the SQLite live store and the audit sidecar, the twin folds the run lanes under one contract](./assets/milestone-8-app_architecture.png)

## Status

**Signed off (2027-01-01, Mike).** The scaffold is `pyproject.toml` (uv, py ≥ 3.14,
`paho-mqtt` for the T2 lane; sqlite3 is stdlib) + `src/milestone_8_app/`.
The live store (`store.py`), the explicit import step (`migrate.py`), the
broker bridge (`bridge.py`), the session layer (`session.py`), the live
hub (`live.py`) and the sim publisher (`sim.py`) landed gate by gate —
see MISSION.md's verification log. The gateway stays standalone stdlib
by discipline: the store and the bridge are INJECTED into
`gateway.serve()` (dependency injection), never imported by `gateway.py`
— the m6 AST whitelist test stays green, untouched.

Gate status (2027-01-01): **the milestone is signed off (Mike)** —
T1 · T2 · T3 · T4 · T5 · Exit, plus the post-review hardening and the
credential seam (Open decision #10). Each gate closed against explicit
criteria in the verification log, never self-certified.

## Gate shots

One run of the surface per gate. The [verification
log](MISSION.md#verification-log) pins what each shot proves; these
captions say what is on screen. The T2/T4/T5 shots are the headless
drill's captures; the login, roster and device-detail shots are Mike's
walkthrough (2027-01-01).

### T2 — the broker lane, live

The full chain — sim → broker → gateway → SQL → SSE → floor — with no
reload anywhere; the badge says what the hub said, never "running" on
faith.

![The chain running — FEED RUNNING, the cold store's temp riding the rail; the headless stage names its WebGL absence while the data path lives](./assets/milestone-8-app_t2_chain_running.png)

![P12's pool after the drill's births — three SIM- devices online, each carrying its own readings off the hub's deltas](./assets/milestone-8-app_t2_p12_online.png)

![The broker killed — FEED DOWN in the badge, every chip offline, readings frozen at the last observation: the gap is named, never papered over](./assets/milestone-8-app_t2_drill_down.png)

![The sim reborn — chips online again, readings advancing: recovery is the emitter's own rebirth, by design](./assets/milestone-8-app_t2_drill_resumed.png)

### T3 — login and the roster

The T3 login surface, Mike's first look (2026-12-31): the role switcher is
gone — username-only, and the edge's refusals render verbatim.

![T3 login surface — the username-only sign-in card on the dark shell](./assets/milestone-8-app_login.png)

The walkthrough's evidence shots (re-taken 2027-01-01): the shell with the
chip in place of the switcher, a decision against a username, the roster
lane, a viewer's rung, and the lockout guard.

![The shell after sign-in — the identity chip (username, level, sign-out) beside the fulfillment tile and the rail's sensor tiles: the cold-store readout, the vibration sparkline, and the camera's live frame](./assets/milestone-8-app_engineer_user_logged_in.png)

![T3 — ack/resolve: the decision lands in the audit lane against the username and its bound subject](./assets/milestone-8-app_alerts_ack_resolve.png)

![T3 — the roster lane: add/rename/remove over the users_version guard](./assets/milestone-8-app_user-management.png)

![T3 — a viewer-level sign-in: the rung gates the offered surface; the bell's lanes are refused by the edge, by name](./assets/milestone-8-app_viewer_user_logged_in.png)

![T3 — the last-engineer guard: removing the only engineer is a named 403 at the edge](./assets/milestone-8-app_user-management-lockout-protection.png)

### T4 — fulfillment and the windowed chart

One `/v1/kpis` payload rides strip, tile and chart: the tile equals the
payload to the byte, never a client guess. The first three shots predate
the relocation call; the last two are after it.

![The fulfillment tile (4 shipped / 27 received) above the 24 h window — cumulative received and shipped ramps, now-marker at the ramp's end](./assets/milestone-8-app_t4_fulfillment_throughput_24h.png)

![The same fold at 10 minutes — the ramp resolves to the shift's last hour](./assets/milestone-8-app_t4_throughput_10m.png)

![At 1 minute the window is quiet and the ramp flat — a quiet window, not a dead chart](./assets/milestone-8-app_t4_throughput_1m.png)

![After the relocation: the chart rides the floor's right rail beside the cold-store readout, drawn for the rail's width](./assets/milestone-8-app_t4_throughput_rail.png)

![The rail in context — chart, cold-store readout and the twin's own truncation banner, all from the single fetch](./assets/milestone-8-app_t4_chart_in_rail_context.png)

### T5 — the Babylon bundle split

The entry chunk goes 1,331.72 kB → 154.25 kB: the engine loads lazily
behind one seam, and the named failures name themselves.

![The floor after the split — the engine mounts from the lazy chunks, no failure note, the split invisible to the shift](./assets/milestone-8-app_t5_floor_after_split.png)

![With the Babylon URLs intercepted the shell stays alive — strip, chart, badge — while the floor's stage (below this crop) swaps to its own named chunk failure; the WebGL string never trades places](./assets/milestone-8-app_t5_chunk_failure_named.png)

![P1 after the split — the unit detail (plan-vs-actual curve and all) opens from a pixel-guided pick under a frozen clock](./assets/milestone-8-app_t5_pick_p1_unit_detail.png)

![P2 — the zone grid opens the QUALITY LAB pad: the cold store's pill fills, the others stay honest dashes](./assets/milestone-8-app_t5_pick_p2_zone_detail.png)

![P8 — the lot list beside the box's step trace, the record read backwards from a unit](./assets/milestone-8-app_t5_pick_p8_traceability.png)

### Device details — live read-outs

The details modal resolves each read-out through the same rule as the
rail's tiles — the discovered row first, the fold as fallback — and
repaints while open, so the readings advance with the lane (Mike,
2027-01-01).

![Cold-store temp — the reading with its clock and the history sparkline; the modal's oldest resident, now discovered-first like the rest](./assets/milestone-8-app_device-details-temperature.png)

![Vibration — the reading the fold never carried, now riding live off the hub's deltas: value, status and clock, advancing per cycle](./assets/milestone-8-app_device-details-vibration.png)

![The camera — its own wire vocabulary: a real JPEG frame (the sim's fixture), alarm state and trigger counter, all live](./assets/milestone-8-app_device-details-camera.png)

## How to run

With the gates in: `run/dev.sh` brings up the full stack (twin :8799,
gateway :8798, Vite :5173, dev broker :18883 — m6's loopback-only
mosquitto), and `run/twin.db` is the live store, rebuilt from the record
at any time via `m8-migrate`. Broker/session config rides `.env.example`
(placeholders only; live values in the gitignored `.env`, never in git).

**Dev login.** On an empty roster the first run bootstraps one user —
**`dev` / `local-dev-password`** (engineer, bound to ops). The password
is a placeholder like the dev tokens: loopback only, never a secret —
override it with `M8_DEV_PASSWORD` before the first run. Only its scrypt
hash is stored, in `run/credentials.json`; the plaintext rides neither
the audit lane, the store, nor any log. For a fresh shift,
`rm run/twin.db run/audit.jsonl run/credentials.json` and re-run — the
store rebuilds from the record and `dev` is re-bootstrapped. A roster
written before the credential seam has no sidecar record; the script
names the gap and points at this reset instead of repairing in place.

## Accounts and permissions

An account is a **pair** — one level, one subject — and the two are
orthogonal axes, not a hierarchy. The **level** decides what the UI
*offers*; it never authorizes. The **subject** decides what the edge
*allows* — `policies.json` is the only place authorization lives, and it is
default-deny. A read is gated by the subject alone; a write lands only when
the level offers the control *and* the subject grants the action.

**Subjects** — the edge's grants:

| Subject | Reads | Writes | In one line |
|---|---|---|---|
| `ops` | all 14 lanes | alarms, devices, users, names | the shift's own console |
| `analytics` | all but findings + audit | none | the folds, not the verdicts |
| `contractor` | events, health, telemetry only | none | raw log + liveness |
| `auditor` | all but kpis | none | the record, not OEE |

**Levels** — the UI's offer, on the rights ladder (m7 `roles.ts`):

| Level | Adds beyond the read-only shell |
|---|---|
| `viewer` | — |
| `operator` | alarm ack/resolve, advisory approve |
| `engineer` | sim lane, device/user/name writes |

The ladder is inclusive — engineer carries operator's controls, operator
carries viewer's reads.

The 14 read lanes: health, hierarchy, entities, lineage, machines, events,
kpis, alarms, findings, audit, telemetry, perception-health, layout, and
devices — the last carries the roster and the users vocabulary, so a
contractor (no devices lane) cannot see the roster either. The 4 write
lanes: alarm decisions, device placements, users, names.

A refusal is information, not an outage: the dashboard names a 403 as a
policy denial in the edge's own words, and a bell whose scan is refused
deactivates rather than opening a popup of refusals.

## Lineage

Patterns borrowed (Apache-2.0): Nexus Edge lineage; CoreUI shell lineage
(MIT). Attribution lives in the root README. The plant is never named —
only *"Food Processing Plant."*
