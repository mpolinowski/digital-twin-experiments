#!/bin/sh
# Grafana startup (mounted read-only, run as the image's unprivileged
# grafana user). Templates the twin_ro datasource into Grafana's
# provisioning path, then hands off to the image's own entrypoint.
#
# The password + DB name come from the container env (compose-fed from
# .env); the __PLACEHOLDER__ tokens never reach a running container.
# TWIN_RO_PASSWORD is alphanumeric-only by contract, so the sed
# substitution is safe (no | & \ can appear in it).
set -e

PROV=/etc/grafana/provisioning
mkdir -p "$PROV/datasources" "$PROV/dashboards"

sed -e "s|__TWIN_RO_PASSWORD__|$TWIN_RO_PASSWORD|g" \
    -e "s|__PG_DB__|$PG_DB|g" \
    /etc/grafana/provisioning-src/datasources/twin.yaml.tmpl \
    > "$PROV/datasources/twin.yaml"

cp /etc/grafana/provisioning-src/dashboards/dashboards.yaml \
   "$PROV/dashboards/dashboards.yaml"

exec /run.sh