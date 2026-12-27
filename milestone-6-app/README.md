# milestone-6-app · "Boring & Recoverable"

Stage 5 of the digital-twin build: **make it survive production.**
Hardened orchestration, gateway auth, observability, a chaos suite,
backup/recovery/retention drills, and schema versioning — earned, not
promised.

**Goals, gates, evidence, and deviations live in [MISSION.md](MISSION.md)** —
that file is the build spec and the verification log; this README points
at its goals, it does not restate them.

## The stack (R1)

One-command hardened dev stack — broker + twin + **gateway** + consumer.
Authn/RBAC terminate at the gateway (Ditto pattern: stateless edge,
policy-as-data); the twin behind it is a pure reader and publishes no
port. The canonical log mounts read-only — the stack serves the plant,
never rewrites it.

    cd src/milestone_6_app/deploy
    cp .env.example .env                          # tokens: config, not code
    docker compose up -d --build                  # stack up
    docker compose ps                             # every service healthy
    docker compose logs gateway                   # the edge — denials land here
    docker compose down

## Phase tools

    uv sync --group dev
    uv run pytest tests/            # no network, no mocks
    uv run milestone-6-app          # point at the phase tools
    uv run m6-health --run-dir run  # the health doc (m3 L3 port)
    uv run m6-observability alert --run-dir run
                                    # health doc -> alerts -> findings
                                    # sidecar (ADVISORY); console
                                    # metrics + traces on stdout,
                                    # JSON logs on stderr
    uv run m6-chaos --run-dir run/chaos --seed 7
                                    # chaos suite: partition, broker
                                    # restart, torn tail, clock skew —
                                    # inject -> observe -> assert;
                                    # same seed = byte-identical logs;
                                    # --svg renders the timeline visual
    uv run m6-recovery drill \
        --run-dir run/recovery-drill \
        --backup-dir run/recovery-drill-backup
                                    # the exit test: feed -> snapshot ->
                                    # simulated disk loss -> restore ->
                                    # replay -> health doc shows
                                    # recovery; also: snapshot (cadence,
                                    # new files only) and retention
                                    # (blob expiry recorded, log never
                                    # pruned; dry by default, --apply)
    uv run m6-versioning replay ../milestone-1-app/run/events.jsonl
                                    # schema + model versioning: every
                                    # event carries its schema tag; old
                                    # logs replay under the new schema
                                    # (read-only, never rewritten);
                                    # unknown versions are named, never
                                    # guessed. Also: vocabulary

All five phases done — this is the whole app: orchestration + gateway
auth, observability, chaos, recovery drills, schema versioning.

## Naming guard

The plant is never named — "Food Processing Plant" only.