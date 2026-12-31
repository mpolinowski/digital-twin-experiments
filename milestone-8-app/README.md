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

## Status

**Under construction.** The scaffold is `pyproject.toml` (uv, py ≥ 3.14,
`paho-mqtt` for the T2 lane; sqlite3 is stdlib) + `src/milestone_8_app/`.
The live store (`store.py`), the explicit import step (`migrate.py`), the
broker bridge (`sparkplug.py`), the session layer (`session.py`) and the
sim publisher (`publisher.py`) land gate by gate — see MISSION.md's
verification log. The gateway stays standalone stdlib by discipline: the
store and the bridge are INJECTED into `gateway.serve()` (dependency
injection), never imported by `gateway.py` — the m6 AST whitelist test
stays green, untouched.

The T3 login surface, Mike's first look (2026-12-31): the role switcher is
gone — username-only, and the edge's refusals render verbatim.

![T3 login surface — the username-only sign-in card on the dark shell](./assets/milestone-8-app_login.png)

The walkthrough's evidence shots (2026-12-31, Mike): the chip in place of
the switcher, a decision against a username, the roster lane, a viewer's
rung, and the lockout guard.

![T3 — the identity chip: username, level pill, sign-out; the role switcher is gone](./assets/milestone-8-app_engineer_user_logged_in.png)

![T3 — ack/resolve: the decision lands in the audit lane against the username and its bound subject](./assets/milestone-8-app_alerts_ack_resolve.png)

![T3 — the roster lane: add/rename/remove over the users_version guard](./assets/milestone-8-app_user-management.png)

![T3 — a viewer-level sign-in: the rung gates the offered surface; the bell's lanes are refused by the edge, by name](./assets/milestone-8-app_viewer_user_logged_in.png)

![T3 — the last-engineer guard: removing the only engineer is a named 403 at the edge](./assets/milestone-8-app_user-management-lockout-protection.png)

## How to run

Once the gates land: `run/dev.sh` brings up the full stack (twin :8799,
gateway :8798, Vite :5173, dev broker :18883 — m6's loopback-only
mosquitto), and `run/twin.db` is the live store, rebuilt from the record
at any time via `m8-migrate`. Broker/session config rides `.env.example`
(placeholders only; live values in the gitignored `.env`, never in git).

## Lineage

Patterns borrowed (Apache-2.0): Nexus Edge lineage; CoreUI shell lineage
(MIT). Attribution lives in the root README. The plant is never named —
only *"Food Processing Plant."*