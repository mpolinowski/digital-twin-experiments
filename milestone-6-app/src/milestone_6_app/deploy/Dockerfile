# Twin image — milestone-6 app: the API surface (m6-api), the second
# consumer (m6-consumer), and the auth edge (gateway/gateway.py) share
# one build. One image, three roles (m4 C5 precedent).
#
# Config separated from code (R1): no tokens, no credentials, no data
# baked in. Runtime env supplies the gateway tokens (deploy/.env), the
# canonical log mounts read-only, derived state lands in a volume.
#
# Base pinned per MISSION: python:3.14-slim. This machine cannot reach
# Docker Hub (registry timeouts), so the base resolves from the local
# image cache — same tag, same image family upstream would serve.
FROM python:3.14-slim

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir .

# The auth edge: standalone stdlib, baked in next to the app it fronts.
# It imports no milestone_6_app module (an AST test proves it) — the
# gateway could be swapped for any Ditto-shaped edge tomorrow.
COPY src/milestone_6_app/deploy/gateway /opt/gateway

# The stack writes nothing into the image — it serves and reads.
# Run unprivileged; ports above 1024 need no root.
USER nobody
EXPOSE 8799
CMD ["m6-api"]