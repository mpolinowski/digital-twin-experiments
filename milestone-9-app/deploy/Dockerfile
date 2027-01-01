# The stack's app image (m9 T2) — ONE image, four roles (m6's precedent):
#   m9-twin     m4's /v1/ surface over the PG live store (twin.py)
#   m9-gateway  the stdlib-only edge + bridge + store injection (stack.py)
#   m9-migrate  the explicit store build (bootstrap.py wraps migrate.py)
#   m9-sim      the SIM- sensor emitter (sim.py, gated by wait-lane.py)
#
# Config separated from code: no tokens, no credentials, no data baked
# in — the runtime env feeds them (compose substitutions from .env), the
# lanes mount in, the store lives in PG. m8 rides TESTS ONLY — never an
# image dependency (one store implementation ships).
#
# Base: python:3.14-slim from the local image cache (Docker Hub is
# unreachable from this machine — repo precedent since m4).
FROM python:3.14-slim

# NO apt layer: the sim's wire healthcheck is wire-probe.py (stdlib
# MQTT — CONNECT/SUBSCRIBE/PUBLISH on the wire, the sim's own
# credential) — one less network dependency at build time, one less
# surface at runtime. The BROKER image keeps mosquitto-clients: that
# image IS mosquitto, and its probe rides the broker's own package.

WORKDIR /app

# The three sibling packages, installed from source (build context =
# repo root; uv_build backends resolve from PyPI, psycopg ships its
# binary wheel — no system libpq on a slim base).
COPY milestone-4-app/pyproject.toml milestone-4-app/README.md ./milestone-4-app/
COPY milestone-4-app/src ./milestone-4-app/src/
COPY milestone-6-app/pyproject.toml milestone-6-app/README.md ./milestone-6-app/
COPY milestone-6-app/src ./milestone-6-app/src/
COPY milestone-9-app/pyproject.toml milestone-9-app/README.md ./milestone-9-app/
COPY milestone-9-app/src ./milestone-9-app/src/

RUN pip install --no-cache-dir ./milestone-4-app ./milestone-6-app ./milestone-9-app

# The data files the packages' DEFAULT paths expect but a wheel build
# does not guarantee to carry (uv_build package-data is not the
# contract) — COPY'd explicitly, and every entry point is passed EXPLICIT
# paths. Deterministic either way; the defaults are the laptop's business.
COPY milestone-4-app/src/milestone_4_app/placements.json \
     milestone-4-app/src/milestone_4_app/users.json \
     milestone-4-app/src/milestone_4_app/names.json /opt/seeds/
# The edge's policy-as-data (m6's) and the twin's own (m4's) — the two
# files the two sides parse; COPY'd, never rediscovered at runtime.
COPY milestone-6-app/src/milestone_6_app/api/policies.json /opt/policies.json
COPY milestone-4-app/src/milestone_4_app/api/policies.json /opt/m4-policies.json
# The retention policy (T3) — same discipline: the m9-retention CLI
# finds /opt/policies/retention.json in the image (its resolution
# order names this path before the repo file); explicit, never
# rediscovered.
COPY milestone-9-app/policies/retention.json /opt/policies/retention.json
# The device template registry (T4) — the templates' data the twin and
# the gateway validate AT THE DOOR (fail-closed: a malformed template
# refuses the stack BY NAME). Same discipline: COPY'd, never
# rediscovered at runtime — the image's copy is the stack's registry.
COPY milestone-9-app/templates/ /opt/templates/
# The camera fixture the sim's sensor walks (its named refusal if
# unreadable — a fake frame would be worse than none).
COPY milestone-9-app/assets/camera_snapshot.jpg /opt/assets/camera_snapshot.jpg
# The stack's stdlib helpers: the idempotent bootstrap, the sim's lane
# gate, the healthcheck probe both servers share, and the sim's WIRE
# probe (stdlib MQTT — the app image carries no apt layer).
COPY milestone-9-app/deploy/bootstrap.py \
     milestone-9-app/deploy/wait-lane.py \
     milestone-9-app/deploy/healthcheck.py \
     milestone-9-app/deploy/wire-probe.py /opt/

# The stack writes only into its volumes — pre-created UNPRIVILEGED so
# named volumes inherit nobody's ownership on first use (docker's
# volume-init copies the image directory's ownership).
RUN mkdir -p /data/state /data/lanes && chown -R nobody:nogroup /data

USER nobody
EXPOSE 8798 8799
CMD ["m9-gateway"]
