#!/usr/bin/env bash
# m9 dev loop: THE ONE-COMMAND STACK (m9 T2). The laptop path and the
# container path are the same command surface — this script.
#
#   run/dev.sh             # the stack, up and healthy (same as --compose)
#   run/dev.sh --compose   # the same, said explicitly
#   run/dev.sh --down      # tear the stack down (volumes stay: the store
#                          #   is the plant's memory; 'down -v' drops them)
#   run/dev.sh --ps        # docker compose ps
#   run/dev.sh --logs SVC  # one service's logs (default: gateway)
#
# What it guarantees the manual `docker compose up` does not:
#   - preflight: .env present (named refusal — the stack refuses
#     anonymous AND refuses to start half-configured; the script
#     refuses earlier), docker present, the five loopback ports free;
#   - the healthy WAIT: every long-running service is polled until
#     `healthy`, the one-shot bootstrap until exit 0 — with the
#     service's own logs printed on failure. No "it's probably up".
#
# The stack's shape (deploy/compose.yaml): timescale + hardened broker
# (anonymous refused) + one-shot migrate + twin (/v1/ over the PG
# store) + gateway (the only public surface) + sim (lane-gated emitter)
# + web (m7 surface, nginx, SSE-safe proxy) + grafana (T6 dashboards,
# read-only over twin_ro — the TSDB's second consumer). The canonical
# log mounts READ-ONLY; the sha256 pin across any drill is the proof.
#
# m9's host-venv laptop lanes are NOT named yet — the container stack
# IS the dev surface until a later milestone names them. (m8's
# run/dev.sh is the host-shape precedent this script's --compose mode
# replaces for m9.)
set -euo pipefail
cd "$(dirname "$0")/.."

M9_DIR="$(pwd)"
PROJECT="m9-twin"                      # compose.yaml's `name:` — pinned there
COMPOSE=(docker compose --env-file "$M9_DIR/.env" -f "$M9_DIR/deploy/compose.yaml")

# The port a service ACTUALLY binds: .env's knob, else compose's default.
# The preflight and the up-banner both read THIS — a hardcoded list once
# checked 8800 while the surface had moved to 8802 (Langfuse holds 8800),
# refusing the stack over its own neighbour's bind.
env_port() {
  local v
  v="$(sed -n "s/^$1=//p" "$M9_DIR/.env" | head -1 | tr -d '"')"
  printf '%s' "${v:-$2}"
}

usage() { sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'; }

# --- preflight: named refusals, never a half-up stack ---------------------
preflight() {
  if ! command -v docker >/dev/null 2>&1; then
    echo "error: docker not found — the stack runs in containers" >&2
    echo "       (m9's laptop lanes are not named yet; see the header)" >&2
    exit 1
  fi
  if [[ ! -f "$M9_DIR/.env" ]]; then
    echo "error: no .env at $M9_DIR/.env — the stack refuses to run on" >&2
    echo "       placeholders AND refuses half-configured; do:" >&2
    echo "         cp .env.example .env   # then FILL IT IN: PG creds," >&2
    echo "         MQTT creds, GATEWAY_TOKENS (placeholders are fine for" >&2
    echo "         the loopback dev stack — nothing here is a secret yet)" >&2
    exit 1
  fi
  # The five loopback binds — each read from .env's knob (the SAME list
  # compose interpolates), never hardcoded. A squatter is a named refusal
  # HERE, not a compose error ten seconds into `up`.
  local busy port
  for port in "$(env_port PG_HOST_PORT 5436)" \
              "$(env_port BROKER_HOST_PORT 18884)" \
              "$(env_port GATEWAY_HOST_PORT 8798)" \
              "$(env_port WEB_HOST_PORT 8800)" \
              "$(env_port GRAFANA_HOST_PORT 8801)"; do
    busy="$(ss -ltn 2>/dev/null | awk -v p=":$port" '$4 ~ p {print $1}' | head -1)"
    if [[ -n "$busy" ]]; then
      echo "error: port $port is already taken ($busy) — the stack's loopback" >&2
      echo "       binds need their ports free; override the host side in .env:" >&2
      echo "       PG_HOST_PORT / BROKER_HOST_PORT / GATEWAY_HOST_PORT /" >&2
      echo "       WEB_HOST_PORT / GRAFANA_HOST_PORT" >&2
      exit 1
    fi
  done
}

# --- the healthy wait -------------------------------------------------------
cid_of() {  # one service's container id (labels are compose's contract)
  docker ps -aq --filter "label=com.docker.compose.project=$PROJECT" \
                --filter "label=com.docker.compose.service=$1" | head -1
}

wait_healthy() {  # long-running service: until docker says healthy
  local svc="$1" waited=0 state="" cid
  printf 'waiting for %-10s healthy…' "$svc"
  while (( waited < 180 )); do
    cid="$(cid_of "$svc")"
    if [[ -n "$cid" ]]; then
      state="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$cid" 2>/dev/null || true)"
      if [[ "$state" == "healthy" ]]; then
        printf ' healthy\n'
        return 0
      fi
    fi
    sleep 2
    waited=$((waited + 2))
    printf '.'
  done
  printf ' NOT healthy after %ss (last state: %s)\n' "$waited" "${state:-no container}" >&2
  "${COMPOSE[@]}" logs --tail 30 "$svc" >&2 || true
  exit 1
}

wait_migrate() {  # the one-shot: exit 0 is the health; any other exit is named
  local waited=0 state="" cid
  printf 'waiting for migrate  (store build)…'
  while (( waited < 120 )); do
    cid="$(cid_of migrate)"
    if [[ -n "$cid" ]]; then
      state="$(docker inspect --format '{{.State.Status}}:{{.State.ExitCode}}' "$cid" 2>/dev/null || true)"
      case "$state" in
        exited:0) printf ' done\n'; return 0 ;;
        exited:*)
          printf ' FAILED (%s) — its logs:\n' "$state" >&2
          "${COMPOSE[@]}" logs --tail 30 migrate >&2 || true
          exit 1 ;;
      esac
    fi
    sleep 2
    waited=$((waited + 2))
    printf '.'
  done
  printf ' still running after %ss\n' "$waited" >&2
  "${COMPOSE[@]}" logs --tail 30 migrate >&2 || true
  exit 1
}

# --- the modes ----------------------------------------------------------------
cmd="${1:---compose}"
case "$cmd" in
  --compose|"")
    preflight
    # The model path: bridge docker0 (host.docker.internal) to strata-bridge's
    # loopback so the gateway container can reach the LLM. Best-effort — a relay
    # failure warns, it never aborts the stack (telemetry/dashboards don't need it).
    bash "$M9_DIR/deploy/twin-relay.sh" || \
      echo "warning: twin-relay did not start — the ask/model path stays down until it does." >&2
    "${COMPOSE[@]}" up -d --build
    wait_migrate
    for svc in timescale broker twin gateway web grafana; do wait_healthy "$svc"; done
    # sim is lane-gated (wait-lane.py): healthy once it is EMITTING —
    # its healthcheck probes the wire, so give it its start window here.
    wait_healthy sim
    echo
    "${COMPOSE[@]}" ps
    echo
    echo "the plant is up:"
    echo "  surface   http://127.0.0.1:$(env_port WEB_HOST_PORT 8800)   (sign in via the gateway)"
    echo "  gateway   http://127.0.0.1:$(env_port GATEWAY_HOST_PORT 8798)   (the only public surface)"
    echo "  store     127.0.0.1:$(env_port PG_HOST_PORT 5436)          (psql in: the live projection)"
    echo "  broker    127.0.0.1:$(env_port BROKER_HOST_PORT 18884)         (anonymous REFUSED — creds in .env)"
    echo "  grafana   http://127.0.0.1:$(env_port GRAFANA_HOST_PORT 8801)   (Grafana — twin_ro, read-only)"
    echo
    echo "the sim is emitting; the floor updates WITHOUT a reload (the SSE"
    echo "lane). The canonical log is read-only — its sha256 is the drill's"
    echo "proof, not this script's promise."
    ;;
  --down)
    "${COMPOSE[@]}" down
    echo "stack down. Volumes stay (the store is the plant's memory);"
    echo "drop them with: ${COMPOSE[*]} down -v   (next up rebuilds via migrate)"
    ;;
  --ps)
    "${COMPOSE[@]}" ps
    ;;
  --logs)
    "${COMPOSE[@]}" logs -f --tail 100 "${2:-gateway}"
    ;;
  -h|--help|help)
    usage
    ;;
  *)
    echo "error: unknown mode '$cmd' — run/dev.sh --help" >&2
    exit 1
    ;;
esac