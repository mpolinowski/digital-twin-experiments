# The TimescaleDB substrate image (m9 T1).
#
# WHY A SELF-BUILT IMAGE: the cached `timescale/timescaledb:latest-pg18-oss`
# is the APACHE-only build — it physically lacks the TSL library
# (timescaledb-tsl), so continuous aggregates, retention policies, and
# compression all answer "functionality not supported under the current
# 'apache' license". The mission's T1/T4 gates require continuous
# aggregates; the apache build cannot serve them. Docker Hub is
# unreachable (repo precedent since m4), so the full community build
# comes from Timescale's own apt repo (packagecloud — reachable) on
# top of the SAME PostgreSQL the oss image ran: postgres 18.7.
#
# The package version (2.32.3~debian13-1807) matches the oss image's
# extension version exactly — same substrate, complete feature set.
# shared_preload_libraries is set at RUN time (compose command), not
# baked in: the store's init_schema runs CREATE EXTENSION IF NOT EXISTS
# timescaledb, and the extension loads into a server that preloaded it.
FROM postgres:18@sha256:64c8b0d31e4ab6ea665e8426ea406a94bf52de3c05b3a4a8bf713704eefa9328

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl gnupg ca-certificates \
    && curl -sL --max-time 60 https://packagecloud.io/timescale/timescaledb/gpgkey \
         -o /usr/share/keyrings/timescaledb.gpg \
    && echo "deb [signed-by=/usr/share/keyrings/timescaledb.gpg] https://packagecloud.io/timescale/timescaledb/debian/ trixie main" \
         > /etc/apt/sources.list.d/timescaledb.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends timescaledb-2-postgresql-18 \
    && rm -rf /var/lib/apt/lists/*