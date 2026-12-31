#!/usr/bin/env bash
# O4 dev loop: the twin's /v1/ edge (m4-api, :8799) + the m6 gateway
# (authn + RBAC + the narrow alarm-decision write path, :8798) + Vite
# (:5173). The topology production runs — the browser talks ONLY to the
# gateway, which forwards (bearer included) to the twin.
#
#   run/dev.sh          # twin + gateway + Vite; Ctrl-C stops all three
#
# The Vite proxy injects the dev bearer (M7_DEV_TOKEN) toward the gateway;
# the gateway authenticates it, applies policies.json, and forwards it to
# the twin, which re-verifies it — both edges share the token (dev stands
# in for the real credential story). Alarm decisions (ack/resolve) land in
# the audit-lane sidecar (run/audit.jsonl), never the canonical log.
set -euo pipefail
cd "$(dirname "$0")/.."

REPO_ROOT="$(cd .. && pwd)"
EVENTS="$REPO_ROOT/milestone-1-app/run/events.jsonl"
INGEST="$REPO_ROOT/milestone-3-app/run/ingest.jsonl"
M4_DIR="$REPO_ROOT/milestone-4-app"
M4_PY="$M4_DIR/.venv/bin/python"
TWIN_BIN="$M4_DIR/.venv/bin/m4-api"
M6_DIR="$REPO_ROOT/milestone-6-app"
M6_PY="$M6_DIR/.venv/bin/python"
M6_POLICY="$M6_DIR/src/milestone_6_app/api/policies.json"
ENERGY="$M4_DIR/run/energy.jsonl"
AUDIT_LANE="$REPO_ROOT/milestone-7-app/run/audit.jsonl"
# The device-discovery sidecar (O7): m4-devices emit appends device_discovered
# records here; the twin's /v1/devices fold reads them via --discovery-log.
# Same family as the audit lane — a run artifact, never the canonical log.
DISCOVERY_LANE="$REPO_ROOT/milestone-7-app/run/discovery.jsonl"
# The live telemetry lane (MISSION Next item 6): m4-live appends a
# deterministic NOMINAL/DRIFT/RECOVERY cycle with real wall-clock stamps;
# the twin folds it into the canonical records via --live-log, so the LIVE
# toggle rides a moving tail. Same family again — a run artifact, never the
# canonical log. The emitter seeds its event-id sequence from the canonical
# log (read-only) and writes ONLY to this lane.
LIVE_LANE="$REPO_ROOT/milestone-7-app/run/live.jsonl"
LIVE_BIN="$M4_DIR/.venv/bin/m4-live"
TWIN_PORT="${M7_TWIN_PORT:-8799}"
GATEWAY_PORT="${M7_GATEWAY_PORT:-8798}"
export M7_DEV_TOKEN="${M7_DEV_TOKEN:-local-dev-token}"

if [[ ! -x "$TWIN_BIN" ]]; then
  echo "error: m4-api not found at $TWIN_BIN — build milestone-4-app first" >&2
  exit 1
fi
if [[ ! -x "$M6_PY" ]]; then
  echo "error: m6 venv not found at $M6_PY — build milestone-6-app first" >&2
  exit 1
fi
if [[ ! -f "$EVENTS" ]]; then
  echo "error: canonical log not found at $EVENTS" >&2
  exit 1
fi

# The energy virtual meter's sidecar — derived state, regenerable from the
# canonical log alone. If it's missing, write it now rather than serving a
# KPI strip with a dead energy tile. (The INGEST log is NOT auto-created:
# it is m3's run artifact, and the perception-health route answers 503 —
# "unknown is not healthy" — when it's absent. That's the honest failure.)
if [[ ! -f "$ENERGY" ]]; then
  echo "energy sidecar missing — regenerating from the canonical log…"
  "$M4_PY" -m milestone_4_app.energy --events "$EVENTS" --out "$ENERGY" \
    || { echo "error: could not write $ENERGY" >&2; exit 1; }
fi

# The live lane is a RUN ARTIFACT — every dev.sh run is a fresh shift.
# Truncate it before the twin opens it: /v1/events caps at 1000 rows
# (tail retention), so a lane inherited across sessions grows past the
# cap and the typed history seed gaps — entity_created, entity_rejected
# and inspection_recorded exceed it first (~21 h of continuous feed at
# the dev cadence) — and the floor panel then warns "history incomplete"
# with under-counted WIP/gate numbers. The canonical log, the audit
# sidecar and the discovery lane are untouched; only the emitter's
# ephemeral tail resets. (2026-12-31: a 25 h-old lane hit 10× the cap.)
: > "$LIVE_LANE"

# The twin edge — the ONE data path. ops role so the shell sees everything
# policies.json allows; nothing here is UI-side privilege. The twin serves
# the audit lane (--audit-log) in BOTH its routes map and its ACTION_MAP,
# exactly like the gateway (the drift test pins the parity).
"$TWIN_BIN" serve \
  --events "$EVENTS" \
  --ingest-log "$INGEST" \
  --energy-log "$ENERGY" \
  --discovery-log "$DISCOVERY_LANE" \
  --live-log "$LIVE_LANE" \
  --port "$TWIN_PORT" \
  --tokens "ops:${M7_DEV_TOKEN}" \
  --audit-log "$AUDIT_LANE" &
TWIN_PID=$!

# The live feed's plant stand-in — the deterministic telemetry cycle the
# twin folds. Started BEFORE the UI polls so the first paint already has
# a moving tail; its output lane is the twin's --live-log above.
if [[ ! -x "$LIVE_BIN" ]]; then
  echo "error: m4-live not found at $LIVE_BIN — reinstall milestone-4-app" >&2
  exit 1
fi
"$LIVE_BIN" \
  --out "$LIVE_LANE" \
  --events "$EVENTS" \
  --interval "${M7_LIVE_INTERVAL:-15}" &
LIVE_PID=$!

# The gateway — authn + RBAC at the edge (the topology production runs).
# --port is explicit ON PURPOSE: the gateway's default (8799) collides
# with the twin. The audit lane is the SAME sidecar the twin serves, so a
# decision written through the edge is readable back through it.
# --sim-root wires the O6 sim lane: the gateway serves the m5 artifact
# root read-only (sim-run/events.jsonl + the whatif-*/ scenarios +
# deviation reports). Without it EVERY sim-lane request answers 503 by
# name — the unit-detail plan curve, the scenario menu and the sim
# popup all die together. The value is the PARENT of sim-run (the
# scanner appends "sim-run" itself). (2026-12-31: dev.sh never passed
# it, so every shot taken against a dev.sh stack showed the 503.)
"$M6_PY" -m milestone_6_app.deploy.gateway.gateway \
  --upstream "http://127.0.0.1:${TWIN_PORT}" \
  --policy "$M6_POLICY" \
  --host 127.0.0.1 \
  --port "$GATEWAY_PORT" \
  --tokens "ops:${M7_DEV_TOKEN}" \
  --audit-log "$AUDIT_LANE" \
  --sim-root "$REPO_ROOT/milestone-5-app" &
GATEWAY_PID=$!

cleanup() { kill "$GATEWAY_PID" "$TWIN_PID" "$LIVE_PID" 2>/dev/null || true; }
trap cleanup EXIT INT TERM

echo "twin /v1/ on :$TWIN_PORT + gateway on :$GATEWAY_PORT (token subject: ops) + live feed ($LIVE_LANE) — Vite starting…"
cd web
npm run dev