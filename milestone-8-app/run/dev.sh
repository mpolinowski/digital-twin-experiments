#!/usr/bin/env bash
# m8 dev loop: the twin's /v1/ edge (m4-api, :8799) + the m8 gateway
# (authn + RBAC + the SQLite live-store mirror + the session layer,
# :8798) + Vite (:5173). The topology production runs — the browser
# talks ONLY to the gateway, which forwards to the twin.
#
#   run/dev.sh          # twin + live feed + gateway + Vite; Ctrl-C stops them
#
# What m8 adds over the m7 loop:
#   - The gateway is m8-gateway: it mirrors the write lanes into the
#     SQLite live store (run/twin.db) and owns the login lane
#     (/v1/auth/ — login/logout/me). The twin serves /v1/devices off
#     the same store (--db), so the projection is exercised, not just
#     filled. The canonical log stays sacred; the store is regenerable
#     from it at any time (m8-migrate).
#   - The Vite proxy injects NOTHING: the browser carries its own
#     session token (the login screen; sessionStorage, tab-scoped).
#   - The roster seeds EMPTY (names are the operator's, not ours), so
#     on a first run this script bootstraps one dev user ("dev",
#     engineer, bound to ops) through the static ops bearer's
#     /v1/users lane — the documented first-user path. The record
#     lands in the audit sidecar with actor "ops", like any other
#     write. An existing roster is left exactly as it is.
#   - No broker yet: the MQTT lane (:18883) arrives with T2; the broker
#     itself rides m6's compose stack. Everything that exists today
#     comes up here.
#
# Credential story (dev stands in for the real one): every bindable
# subject gets its own static token, because the gateway swaps a
# session's bearer for the SUBJECT's own credential before it rides to
# the twin — a subject missing from the spec is a named 503 on the
# first /v1/ read under that session. Loopback only; the tokens are
# placeholders, never secrets.
#
# Reset to a fresh shift:  rm run/twin.db run/audit.jsonl
# (the next run rebuilds the store via m8-migrate; the canonical log
#  and every seed stay untouched — the projection is regenerable).
set -euo pipefail
cd "$(dirname "$0")/.."

REPO_ROOT="$(cd .. && pwd)"
M8_DIR="$REPO_ROOT/milestone-8-app"
M8_BIN="$M8_DIR/.venv/bin"
M8_PY="$M8_BIN/python"
M4_DIR="$REPO_ROOT/milestone-4-app"
M6_POLICY="$REPO_ROOT/milestone-6-app/src/milestone_6_app/api/policies.json"
WEB_DIR="$REPO_ROOT/milestone-7-app/web"   # the surface is lifted, not rebuilt
EVENTS="$REPO_ROOT/milestone-1-app/run/events.jsonl"
INGEST="$REPO_ROOT/milestone-3-app/run/ingest.jsonl"
ENERGY="$M4_DIR/run/energy.jsonl"
DB="$M8_DIR/run/twin.db"
AUDIT_LANE="$M8_DIR/run/audit.jsonl"
DISCOVERY_LANE="$M8_DIR/run/discovery.jsonl"
LIVE_LANE="$M8_DIR/run/live.jsonl"
TWIN_PORT="${M8_TWIN_PORT:-8799}"
# The gateway port keeps the M7 name on purpose: vite.config.ts reads
# M7_GATEWAY_PORT, and the two must never disagree.
GATEWAY_PORT="${M7_GATEWAY_PORT:-8798}"

DEV_TOKEN_BASE="${M8_DEV_TOKEN:-local-dev-token}"
OPS_TOKEN="${DEV_TOKEN_BASE}-ops"
DEV_TOKENS="ops:${OPS_TOKEN}"
for subject in analytics contractor auditor; do
  DEV_TOKENS="${DEV_TOKENS},${subject}:${DEV_TOKEN_BASE}-${subject}"
done

# --- preflight: named refusals, never a half-up stack -------------------
if [[ ! -x "$M8_PY" ]]; then
  echo "error: milestone-8-app venv not found — run 'uv sync' in milestone-8-app first" >&2
  echo "       (the composite dev venv carries every entry point: m4-api, m4-live, m8-gateway, m8-migrate)" >&2
  exit 1
fi
for bin in m4-api m4-live m8-gateway m8-migrate; do
  if [[ ! -x "$M8_BIN/$bin" ]]; then
    echo "error: $bin not found at $M8_BIN/$bin — run 'uv sync' in milestone-8-app first" >&2
    exit 1
  fi
done
if [[ ! -f "$EVENTS" ]]; then
  echo "error: canonical log not found at $EVENTS" >&2
  exit 1
fi

# --- the live store: build it if missing, NEVER rebuild an existing one --
# A gateway that silently rebuilt the projection would turn every
# restart into a state-wipe; migrate refuses a populated store without
# --fresh, and this script never passes --fresh.
if [[ ! -f "$DB" ]]; then
  echo "no live store at $DB — building it (m8-migrate: seeds + sidecars, canonical log untouched)…"
  MIGRATE_ARGS=(--db "$DB")
  [[ -f "$AUDIT_LANE" ]] && MIGRATE_ARGS+=(--audit-log "$AUDIT_LANE")
  [[ -f "$DISCOVERY_LANE" ]] && MIGRATE_ARGS+=(--discovery-log "$DISCOVERY_LANE")
  "$M8_BIN/m8-migrate" "${MIGRATE_ARGS[@]}"
fi

# The energy virtual meter's sidecar — derived state, regenerable from the
# canonical log alone (same discipline as the m7 loop). The INGEST log is
# NOT auto-created: it is m3's run artifact, and the perception-health
# route answers 503 — "unknown is not healthy" — when it's absent.
if [[ ! -f "$ENERGY" ]]; then
  echo "energy sidecar missing — regenerating from the canonical log…"
  "$M8_PY" -m milestone_4_app.energy --events "$EVENTS" --out "$ENERGY"
fi

# The live lane is a RUN ARTIFACT — every dev.sh run is a fresh shift;
# an inherited tail grows past the twin's 1000-row cap and the typed
# history seed gaps (the m7 loop learned this the hard way). The
# canonical log, the audit sidecar and the discovery lane are untouched.
: > "$LIVE_LANE"

# The roster check runs against the store BEFORE the edges start: the
# seed list is empty by design, so a first run gets a named bootstrap
# below; anything else is left alone.
ROSTER_LINE="$("$M8_PY" - "$DB" <<'PY'
import sys
from milestone_8_app.store import LiveStore
state = LiveStore(sys.argv[1]).read_state()
print(len(state["users"]), state["users_version"])
PY
)"
read -r ROSTER_COUNT USERS_VERSION <<< "$ROSTER_LINE"

# --- the edges -----------------------------------------------------------
cleanup() {
  for pid in "${TWIN_PID:-}" "${LIVE_PID:-}" "${GATEWAY_PID:-}"; do
    [[ -n "$pid" ]] && kill "$pid" 2>/dev/null || true
  done
}
trap cleanup EXIT INT TERM

# The twin edge — the ONE data path. --db serves /v1/devices off the
# live store (the T1 read path); the audit lane is the SAME sidecar the
# gateway writes, so a decision recorded through the edge is readable
# back through it.
"$M8_BIN/m4-api" serve \
  --events "$EVENTS" \
  --ingest-log "$INGEST" \
  --energy-log "$ENERGY" \
  --discovery-log "$DISCOVERY_LANE" \
  --live-log "$LIVE_LANE" \
  --audit-log "$AUDIT_LANE" \
  --db "$DB" \
  --port "$TWIN_PORT" \
  --tokens "$DEV_TOKENS" &
TWIN_PID=$!

# The live feed's plant stand-in — the deterministic telemetry cycle the
# twin folds; started BEFORE the UI so the first paint has a moving tail.
"$M8_BIN/m4-live" \
  --out "$LIVE_LANE" \
  --events "$EVENTS" \
  --interval "${M8_LIVE_INTERVAL:-15}" &
LIVE_PID=$!

# The m8 gateway: authn + RBAC + the store mirror + the session layer.
# --port is explicit ON PURPOSE (the default 8799 collides with the
# twin). --sim-root wires the O6 sim lane; without it every sim-lane
# request answers 503 by name (the m7 loop learned this the hard way).
"$M8_BIN/m8-gateway" \
  --upstream "http://127.0.0.1:${TWIN_PORT}" \
  --policy "$M6_POLICY" \
  --host 127.0.0.1 \
  --port "$GATEWAY_PORT" \
  --tokens "$DEV_TOKENS" \
  --audit-log "$AUDIT_LANE" \
  --sim-root "$REPO_ROOT/milestone-5-app" \
  --db "$DB" &
GATEWAY_PID=$!

# --- the first-user bootstrap (only on an empty roster) ------------------
LOGIN_HINT="login lane ready — ${ROSTER_COUNT} user(s) on the roster; sign in by username (no passwords in the dev loop)."
if [[ "$ROSTER_COUNT" -eq 0 ]]; then
  echo "roster is empty (the seed list is empty by design) — waiting for the gateway to answer /v1/health…"
  GATEWAY_UP=0
  for _ in $(seq 1 50); do
    if curl -sf -o /dev/null -H "Authorization: Bearer ${OPS_TOKEN}" \
        "http://127.0.0.1:${GATEWAY_PORT}/v1/health"; then
      GATEWAY_UP=1
      break
    fi
    sleep 0.2
  done
  if [[ "$GATEWAY_UP" -ne 1 ]]; then
    echo "error: the gateway never answered /v1/health on :${GATEWAY_PORT} — see its banner above" >&2
    exit 1
  fi
  echo "bootstrapping dev user 'dev' (level engineer, bound to ops) through the"
  echo "static ops bearer's /v1/users lane — the record lands in ${AUDIT_LANE}…"
  if ! curl -sf -o /dev/null -X POST "http://127.0.0.1:${GATEWAY_PORT}/v1/users" \
      -H "Authorization: Bearer ${OPS_TOKEN}" \
      -H "Content-Type: application/json" \
      -d "{\"action\":\"add\",\"username\":\"dev\",\"level\":\"engineer\",\"subject\":\"ops\",\"base_version\":${USERS_VERSION}}"; then
    echo "error: the bootstrap write was refused — the gateway named why above" >&2
    exit 1
  fi
  LOGIN_HINT="login lane ready — sign in as 'dev' (engineer, bound to ops). The script bootstrapped it on an empty roster; the write is recorded in run/audit.jsonl."
fi

echo "twin /v1/ on :${TWIN_PORT} (live store: ${DB}) + gateway on :${GATEWAY_PORT} (login/logout/me on /v1/auth/) + live feed — Vite starting…"
echo "$LOGIN_HINT"
export M7_GATEWAY_PORT="$GATEWAY_PORT"
cd "$WEB_DIR"
npm run dev