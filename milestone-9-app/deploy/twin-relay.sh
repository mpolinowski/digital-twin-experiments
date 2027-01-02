#!/usr/bin/env bash
# deploy/twin-relay.sh — the docker0 bridge for the LLM.
#
# Why this exists: the gateway container reaches the model via
# host.docker.internal, which on this host resolves to 172.17.0.1 (docker0).
# strata-bridge only listens on 127.0.0.1:18600 and is never re-bound. This
# relay bridges the two — the sanctioned bridge (HANDOVER §7).
#
# Idempotent: a no-op when 172.17.0.1:18600 is already listening. Safe to call
# from run/dev.sh on every `up`, and safe to call by hand.
set -euo pipefail

LISTEN_IP="172.17.0.1"
PORT="18600"
LISTEN="${LISTEN_IP}:${PORT}"
TARGET="127.0.0.1:${PORT}"
LOG="/tmp/twin-relay.log"

listening() { ss -ltn 2>/dev/null | grep -qF "$LISTEN"; }

if listening; then
  echo "twin-relay: ${LISTEN} already up — nothing to do."
  exit 0
fi

if ! command -v socat >/dev/null 2>&1; then
  echo "error: socat not found — it bridges the model for the gateway container." >&2
  echo "       install socat, then re-run this." >&2
  exit 1
fi

# Best-effort heads-up, not a refusal: strata-bridge may start after the stack,
# so the relay is useful even if the target is not up yet.
if ! ss -ltn 2>/dev/null | grep -qF "$TARGET"; then
  echo "twin-relay: note — nothing on ${TARGET} yet (strata-bridge down?); relaying anyway." >&2
fi

# One bind= per invocation: socat silently rejects a doubled bind=.
nohup socat "TCP-LISTEN:${PORT},bind=${LISTEN_IP},reuseaddr,fork" "TCP:${TARGET}" \
  >>"$LOG" 2>&1 &
sleep 0.5

if ! listening; then
  echo "error: failed to bind ${LISTEN} — see ${LOG}." >&2
  exit 1
fi

echo "twin-relay: ${LISTEN} -> ${TARGET} up (log: ${LOG})."