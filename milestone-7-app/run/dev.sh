#!/usr/bin/env bash
# O1 dev loop: the twin's /v1/ edge (m4-api, :8799) + Vite (:5173).
#
#   run/dev.sh          # twin + Vite; Ctrl-C stops both
#
# The Vite proxy injects the dev bearer (M7_DEV_TOKEN) toward m4-api, so no
# token ever lands in the bundle. m4-api's policies.json decides what that
# token may see — the UI renders only what arrives, exactly as in production
# behind the m6 gateway (O3).
set -euo pipefail
cd "$(dirname "$0")/.."

REPO_ROOT="$(cd .. && pwd)"
EVENTS="$REPO_ROOT/milestone-1-app/run/events.jsonl"
INGEST="$REPO_ROOT/milestone-3-app/run/ingest.jsonl"
M4_DIR="$REPO_ROOT/milestone-4-app"
M4_PY="$M4_DIR/.venv/bin/python"
TWIN_BIN="$M4_DIR/.venv/bin/m4-api"
ENERGY="$M4_DIR/run/energy.jsonl"
TWIN_PORT="${M7_TWIN_PORT:-8799}"
export M7_DEV_TOKEN="${M7_DEV_TOKEN:-local-dev-token}"

if [[ ! -x "$TWIN_BIN" ]]; then
  echo "error: m4-api not found at $TWIN_BIN — build milestone-4-app first" >&2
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

# The twin edge — the ONE data path. ops role so the shell sees everything
# policies.json allows; nothing here is UI-side privilege.
"$TWIN_BIN" serve \
  --events "$EVENTS" \
  --ingest-log "$INGEST" \
  --energy-log "$ENERGY" \
  --port "$TWIN_PORT" \
  --tokens "ops:${M7_DEV_TOKEN}" &
TWIN_PID=$!

cleanup() { kill "$TWIN_PID" 2>/dev/null || true; }
trap cleanup EXIT INT TERM

echo "twin /v1/ on :$TWIN_PORT (token subject: ops) — Vite starting…"
cd web
npm run dev