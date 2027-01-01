#!/usr/bin/env bash
# m8 dev loop: the twin's /v1/ edge (m4-api, :8799) + the m8 gateway
# (authn + RBAC + the SQLite live-store mirror + the session layer +
# the MQTT ingestion lane, :8798) + a loopback broker + the T2 sim
# client + Vite (:5173). The topology production runs — the browser
# talks ONLY to the gateway, which forwards to the twin.
#
#   run/dev.sh          # twin + live feed + broker + sim + gateway + Vite; Ctrl-C stops them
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
#     write, AND the login record lands in run/credentials.json (the
#     sidecar beside the store, derived from --db — the plaintext
#     never does; the gateway stores its scrypt hash). An existing
#     roster is left exactly as it is.
#   - The broker lane (T2): a run-scoped loopback mosquitto (:18883,
#     anonymous, persistence off — m6's config discipline minus compose)
#     plus the m8-sim client publishing SIM- sensors under the
#     Sparkplug convention (NBIRTH/NDATA/NDEATH, rebirth on reconnect).
#     This is the LOCAL DEFAULT: if .env declares MQTT_BROKER, the
#     edges follow .env instead (the INSTAR test-target path — no stray
#     listener here, and an unreachable test-target broker is the
#     gateway's named startup refusal).
#
# Credential story (dev stands in for the real one): every bindable
# subject gets its own static token, because the gateway swaps a
# session's bearer for the SUBJECT's own credential before it rides to
# the twin — a subject missing from the spec is a named 503 on the
# first /v1/ read under that session. Loopback only; the tokens are
# placeholders, never secrets. The dev LOGIN rides the same discipline:
# the bootstrap password (M8_DEV_PASSWORD, default below) is a
# placeholder like the tokens — the sidecar keeps only its scrypt hash.
#
# Reset to a fresh shift:  rm run/twin.db run/audit.jsonl run/credentials.json
# (the next run rebuilds the store via m8-migrate and re-bootstraps
#  'dev' with the dev password; the canonical log and every seed stay
#  untouched — the projection is regenerable. The credential sidecar
#  goes WITH the store: its records name the roster's users.)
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
# The broker lane's port (T2): the loopback mosquitto's listener — used
# only when the lane resolves to THIS box (the config section decides).
BROKER_PORT="${M8_MQTT_PORT:-18883}"

DEV_TOKEN_BASE="${M8_DEV_TOKEN:-local-dev-token}"
OPS_TOKEN="${DEV_TOKEN_BASE}-ops"
DEV_TOKENS="ops:${OPS_TOKEN}"
for subject in analytics contractor auditor; do
  DEV_TOKENS="${DEV_TOKENS},${subject}:${DEV_TOKEN_BASE}-${subject}"
done
# The bootstrap user's password — the same placeholder discipline as the
# tokens above (loopback only, never a secret). Override with
# M8_DEV_PASSWORD when the loop needs a different one.
DEV_PASSWORD="${M8_DEV_PASSWORD:-local-dev-password}"

# --- preflight: named refusals, never a half-up stack -------------------
if [[ ! -x "$M8_PY" ]]; then
  echo "error: milestone-8-app venv not found — run 'uv sync' in milestone-8-app first" >&2
  echo "       (the composite dev venv carries every entry point: m4-api, m4-live, m8-gateway, m8-migrate, m8-sim)" >&2
  exit 1
fi
for bin in m4-api m4-live m8-gateway m8-migrate m8-sim; do
  if [[ ! -x "$M8_BIN/$bin" ]]; then
    echo "error: $bin not found at $M8_BIN/$bin — run 'uv sync' in milestone-8-app first" >&2
    exit 1
  fi
done
if [[ ! -f "$EVENTS" ]]; then
  echo "error: canonical log not found at $EVENTS" >&2
  exit 1
fi

# --- the lane's config, asked of the ONE authority (T2) -------------------
# The edges resolve MQTT config through config.py (env wins over .env,
# named refusals either way) — so the shell asks THAT, instead of
# guessing at .env with grep. A copied-template .env (placeholder
# broker), a bad port, a half credential: refused HERE, by name, before
# a single edge starts. "unconfigured" is not an error — it means no
# MQTT_BROKER anywhere, and the loopback default below supplies it.
LANE_LINE="$("$M8_PY" - <<'PY'
from milestone_8_app.config import ConfigError, load_mqtt_config
try:
    cfg = load_mqtt_config()
except ConfigError as exc:
    print(f"refused\t{exc}")
else:
    print(f"{cfg.broker}\t{cfg.port}" if cfg else "unconfigured\t")
PY
)"
LANE_HOST="${LANE_LINE%%$'\t'*}"
if [[ -z "$LANE_HOST" ]]; then
  echo "error: the lane config query produced no answer — the venv's milestone_8_app is broken" >&2
  exit 1
fi
if [[ "$LANE_HOST" == "refused" ]]; then
  echo "error: the MQTT lane's config was refused before any edge started:" >&2
  echo "  ${LANE_LINE#*$'\t'}" >&2
  exit 1
fi
if [[ "$LANE_HOST" == "unconfigured" ]]; then
  # The local default: loopback, anonymous — the m6 broker's discipline,
  # run-scoped (the config file is written per run, below).
  export MQTT_BROKER=127.0.0.1
  export MQTT_PORT="$BROKER_PORT"
  LANE_HOST=127.0.0.1
  LANE_PORT="$BROKER_PORT"
  LANE_NOTE="loopback default (no MQTT_BROKER in env or .env)"
else
  LANE_PORT="${LANE_LINE#*$'\t'}"
  LANE_NOTE="declared (${LANE_HOST}:${LANE_PORT})"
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

# The credential seam (post-review hardening): a roster written BEFORE
# the credential build has no sidecar record — login refuses by name
# ("no password is set"), and the script never repairs a roster it did
# not write. It names the fix instead. (A sidecar that EXISTS carries
# every record: any add through the lane stores one.)
if [[ "$ROSTER_COUNT" -gt 0 && ! -f "$M8_DIR/run/credentials.json" ]]; then
  echo "warning: the roster has ${ROSTER_COUNT} user(s) but no credential sidecar"
  echo "         (run/credentials.json) — they predate the credential build, so"
  echo "         login refuses by name ('no password is set'). For a fresh shift:"
  echo "           rm run/twin.db run/audit.jsonl"
  echo "         (the next run rebuilds and re-bootstraps 'dev' with a password)."
fi

# --- the edges -----------------------------------------------------------
cleanup() {
  for pid in "${TWIN_PID:-}" "${LIVE_PID:-}" "${GATEWAY_PID:-}" \
           "${SIM_PID:-}" "${BROKER_PID:-}"; do
    [[ -n "$pid" ]] && kill "$pid" 2>/dev/null || true
  done
}
trap cleanup EXIT INT TERM

# --- the broker lane (T2) --------------------------------------------------
# Run a mosquitto for THIS loop only when the lane resolves to THIS box
# (the default, or a .env that declares 127.0.0.1). A declared REMOTE
# broker (the INSTAR test target) gets no stray listener — the edges
# connect to it directly, and an unreachable one is the gateway's named
# startup refusal. ("localhost" is deliberately NOT matched: it can
# resolve to ::1 first, and a listener bound to 127.0.0.1 alone would
# miss it — a declared broker gets exactly what it declared, nothing
# more.) The config is run-scoped: loopback-bound, anonymous,
# persistence off (m6's discipline minus compose — the dev broker
# forgets, so a restart never inherits yesterday's plant).
if [[ "$LANE_HOST" == "127.0.0.1" ]]; then
  if ! command -v mosquitto >/dev/null 2>&1; then
    echo "error: mosquitto not found — the broker lane needs it (the loopback default can't start without it)" >&2
    exit 1
  fi
  BROKER_CONF="$M8_DIR/run/mosquitto-dev.conf"
  cat > "$BROKER_CONF" <<CONF
# Generated by run/dev.sh — do not edit; regenerated every run.
listener ${LANE_PORT} 127.0.0.1
protocol mqtt
allow_anonymous true
persistence false
log_dest stdout
log_type error
log_type warning
CONF
  : > "$M8_DIR/run/mosquitto-dev.log"
  mosquitto -c "$BROKER_CONF" >> "$M8_DIR/run/mosquitto-dev.log" 2>&1 &
  BROKER_PID=$!
  # Wait for the listener to accept — the gateway's bridge connects at
  # startup, and a broker that is not there yet is a named refusal.
  BROKER_UP=0
  for _ in $(seq 1 50); do
    if (exec 3<>"/dev/tcp/127.0.0.1/${LANE_PORT}") 2>/dev/null; then
      BROKER_UP=1
      break
    fi
    sleep 0.1
  done
  if [[ "$BROKER_UP" -ne 1 ]]; then
    echo "error: the dev broker never accepted on 127.0.0.1:${LANE_PORT} — see run/mosquitto-dev.log" >&2
    exit 1
  fi
  echo "broker lane: mosquitto on 127.0.0.1:${LANE_PORT} (run-scoped config, log: run/mosquitto-dev.log)"
fi
echo "live lane: ${LANE_NOTE} — the gateway's bridge follows it"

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

# --- the sim client, gated on the lane answering (T2) ----------------------
# The bridge subscribes inside on_connect; a NBIRTH published BEFORE
# that subscribe is lost (no retained messages — Sparkplug state is
# ephemeral by design, and the bridge's restart rescan is the honest
# answer to a missed birth). So the sim starts only when /v1/live's
# snapshot says the transport is CONNECTED — the lane's own word, not a
# sleep. Up to 10s; then a named refusal (the broker or .env is wrong —
# the gateway banner above says which). The curl captures first: with
# pipefail, a --max-time timeout would poison a piped grep.
echo "waiting for the live lane to answer (transport connected)…"
LANE_UP=0
for _ in $(seq 1 50); do
  SNAP="$(curl -sN --max-time 2 \
            -H "Authorization: Bearer ${OPS_TOKEN}" \
            "http://127.0.0.1:${GATEWAY_PORT}/v1/live" 2>/dev/null || true)"
  if [[ "$SNAP" == *'"state": "connected"'* ]]; then
    LANE_UP=1
    break
  fi
  sleep 0.2
done
if [[ "$LANE_UP" -ne 1 ]]; then
  echo "error: the live lane never reached transport=connected — the broker lane (${LANE_NOTE}) or the .env declaration is wrong; see the gateway banner above" >&2
  exit 1
fi
"$M8_BIN/m8-sim" --interval "${M8_SIM_INTERVAL:-2}" &
SIM_PID=$!

# --- the first-user bootstrap (only on an empty roster) ------------------
LOGIN_HINT="login lane ready — ${ROSTER_COUNT} user(s) on the roster; sign in with your username AND password (the credential seam — the sidecar stores the hashes)."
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
  echo "static ops bearer's /v1/users lane — the record lands in ${AUDIT_LANE},"
  echo "the login record (scrypt hash, never the plaintext) in run/credentials.json…"
  # The add carries a password: under a session layer the edge refuses an
  # add without one (400 by name — no user who can never log in).
  if ! curl -sf -o /dev/null -X POST "http://127.0.0.1:${GATEWAY_PORT}/v1/users" \
      -H "Authorization: Bearer ${OPS_TOKEN}" \
      -H "Content-Type: application/json" \
      -d "{\"action\":\"add\",\"username\":\"dev\",\"level\":\"engineer\",\"subject\":\"ops\",\"base_version\":${USERS_VERSION},\"password\":\"${DEV_PASSWORD}\"}"; then
    echo "error: the bootstrap write was refused — the gateway named why above" >&2
    exit 1
  fi
  LOGIN_HINT="login lane ready — sign in as 'dev' (engineer, bound to ops) with the password: ${DEV_PASSWORD}  (override: M8_DEV_PASSWORD). The script bootstrapped it on an empty roster; the write is recorded in run/audit.jsonl, the hashed credential in run/credentials.json."
fi

echo "twin /v1/ on :${TWIN_PORT} (live store: ${DB}) + gateway on :${GATEWAY_PORT} (login/logout/me on /v1/auth/, live lane on /v1/live) + broker (${LANE_NOTE}) + sim client — Vite starting…"
echo "$LOGIN_HINT"
export M7_GATEWAY_PORT="$GATEWAY_PORT"
cd "$WEB_DIR"
npm run dev