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
TWIN_BIN="$REPO_ROOT/milestone-4-app/.venv/bin/m4-api"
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

# The twin edge — the ONE data path. ops role so the shell sees everything
# policies.json allows; nothing here is UI-side privilege.
"$TWIN_BIN" serve \
  --events "$EVENTS" \
  --port "$TWIN_PORT" \
  --tokens "ops:${M7_DEV_TOKEN}" &
TWIN_PID=$!

cleanup() { kill "$TWIN_PID" 2>/dev/null || true; }
trap cleanup EXIT INT TERM

echo "twin /v1/ on :$TWIN_PORT (token subject: ops) — Vite starting…"
cd web
npm run dev