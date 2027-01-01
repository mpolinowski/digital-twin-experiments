# The m7 operator surface, built IN-IMAGE (m9 T2).
#
# The build stage is Debian trixie's nodejs 20.19.2 + npm 9.2.0 — the
# in-image build was verified green BEFORE this Dockerfile was written
# (npm ci + the full `npm run build`: node --test suite + tsc --noEmit +
# vite build, all pass). The host's node is v26 (mise); the CONTAINER
# build is the contract — the same reason the broker and app images ride
# Debian's own repos.
#
# The runtime is the cached nginx alpine: it serves dist/ same-origin
# and proxies /v1/ to the gateway — SSE-safe (web-nginx.conf), because
# the live lane IS the product. No gateway token rides this image: the
# browser signs in, the edge authenticates, nginx only carries.
FROM python:3.14-slim AS build

RUN apt-get update \
 && apt-get install -y --no-install-recommends nodejs npm \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /surface

# The lockfile first — npm ci is reproducible, and the layer caches
# until package-lock.json moves.
COPY milestone-7-app/web/package.json milestone-7-app/web/package-lock.json ./
RUN npm ci --no-audit --no-fund

COPY milestone-7-app/web/ ./
# The device template registry (T4) — the SAME seed files the Python
# registry validates at the stack's doors, imported at BUILD time by
# src/device-templates.ts (a literal relative import: /surface/src/
# ../../../ lands at /, so /milestone-9-app/templates is the in-image
# home of the registry). Data, not code — the surface renders what the
# registry declares, and the doors refuse a malformed template before
# the stack serves a byte.
COPY milestone-9-app/templates/ /milestone-9-app/templates/
# The full build: tests + types + bundle. A red test fails the IMAGE —
# the surface never ships unverified.
RUN npm run build

FROM nginx:stable-alpine3.24-slim

COPY milestone-9-app/deploy/web-nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /surface/dist /usr/share/nginx/html

EXPOSE 80
