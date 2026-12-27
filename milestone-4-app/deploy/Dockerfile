# Twin image — milestone-4 app: the API surface (m4-api) and the
# second consumer (m4-consumer) share one build.
#
# Config separated from code (MISSION C5): no tokens, no credentials,
# no data baked in. Runtime env supplies the tokens (deploy/.env),
# the canonical log mounts read-only, derived state lands in a volume.
#
# Base pinned per MISSION: python:3.14-slim. This machine cannot reach
# Docker Hub (registry timeouts), so the base resolves from the local
# image cache — same tag, same image family upstream would serve.
FROM python:3.14-slim

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir .

# The twin writes nothing into the image — it serves and reads.
# Run unprivileged; ports above 1024 need no root.
USER nobody
EXPOSE 8799
CMD ["m4-api"]