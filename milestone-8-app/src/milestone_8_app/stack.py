"""The stack's gateway entry (m8 T1+T2+T3): the stdlib-only edge, the
live store, the session layer, and the MQTT ingestion lane.

gateway.py is standalone BY DISCIPLINE — its AST gate forbids ANY
internal or third-party import, anywhere in the tree (lazy imports
included). The live store, the session registry, and the MQTT bridge
cannot live inside it; this entry point is the seam. It imports all
three, and hands them to ``gateway.serve()`` by injection: the edge
gains a mirror capability, a session capability, and a live-stream
capability it never names.

The store is NOT built here. ``m8-migrate`` is the explicit import
step, and a gateway that silently rebuilt the projection at startup
would turn every restart into a state-wipe. A missing store is a named
error, not a surprise; a populated one is simply opened (schema is
asserted per-op — a stranger stamp is refused by name).

The lane is NOT configured here either: no MQTT config anywhere means
the bridge never starts and /v1/live answers 503 by name (the honest
"not configured" state). Config that IS present must start: a typo'd
config or a dead broker at startup is a named refusal, never a silent
half-serve.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from milestone_6_app.deploy.gateway import gateway
from milestone_8_app.bridge import MqttBridge
from milestone_8_app.config import ConfigError, load_mqtt_config
from milestone_8_app.live import LiveHub
from milestone_8_app.session import SessionRegistry
from milestone_8_app.store import LiveStore, StoreError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="m8-gateway",
        description="The stack's auth edge with the SQLite live store "
                    "mirror (m8 T1): the m6-gateway argument surface, "
                    "plus --db. The store is injected here, never "
                    "imported by the gateway.")
    parser.add_argument("--upstream", required=True,
                        help="twin base URL (e.g. http://twin:8799)")
    parser.add_argument("--policy", required=True,
                        help="policies.json (the twin's, unchanged)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8799)
    parser.add_argument("--tokens", default=None,
                        help="'subject:token,subject:token' "
                             "(default: $GATEWAY_TOKENS)")
    parser.add_argument("--audit-log", default=None,
                        help="audit lane sidecar for the writes (O4/O7) "
                             "the store mirrors — same surface as "
                             "m6-gateway")
    parser.add_argument("--llm-url", default=gateway.LLM_URL_DEFAULT,
                        help="the local model's OpenAI-shaped base URL "
                             "(O5)")
    parser.add_argument("--llm-model", default=gateway.LLM_MODEL_DEFAULT,
                        help="the model name to ask (O5)")
    parser.add_argument("--sim-root", default=None,
                        help="m5 artifact root for the sim lane (O6)")
    parser.add_argument("--db", required=True,
                        help="the live store to mirror writes into "
                             "(run/twin.db) — build it FIRST: "
                             "m8-migrate --db ... (the gateway opens "
                             "the projection; it never fabricates one)")
    args = parser.parse_args(argv)

    db = Path(args.db)

    try:
        policies = gateway.load_policies(args.policy)
        tokens = gateway.parse_tokens(args.tokens
                                      or os.environ.get("GATEWAY_TOKENS", ""))
    except gateway.GatewayError as exc:
        print(f"refused to serve: {exc}", file=sys.stderr)
        return 1

    try:
        # The store must exist AND carry its stamp — a typo'd path is a
        # named error at startup, never an empty projection at runtime.
        store = LiveStore(db)
        store.require_built()
    except StoreError as exc:
        print(f"refused to serve: {exc}", file=sys.stderr)
        return 1

    # m8 T3: the session layer — per-user tokens over the store's
    # roster (users.json folded over the audit sidecar). The registry
    # never opens the database: the roster provider IS the store's
    # read surface, called fresh at every login and every lockout
    # check — user writes move the roster, and a stale answer is a
    # guard that guards nothing. Sessions live in the gateway's
    # memory: they die with this process (named seam in session.py).
    sessions = SessionRegistry(roster_provider=store.roster)

    # m8 credentials (post-review hardening — the seam named in
    # session.py's docstring from T3's build, now CLOSED): the login
    # records live in a SIDECAR beside the store — NOT in the roster
    # (users.json is a seed; the runtime roster is the store's users
    # table), NOT in the audit lane (append-only forever — a hash
    # there could never be removed, not even when the user leaves).
    # Derived from --db so the pair can never be split across
    # directories: the store and its login records live together.
    credentials_path = db.parent / "credentials.json"

    # m8 T2: the ingestion lane — config, hub, bridge. The lane is
    # OPTIONAL: no MQTT config anywhere means NOT CONFIGURED (named,
    # honest — /v1/live answers 503 by name, the Live badge renders
    # that, no silent fallback). A config ERROR (placeholder, bad
    # port, half credential) is fatal at startup: a typo'd
    # configuration that silently disables the lane is worse than a
    # refusal. A configured broker that is unreachable AT STARTUP is
    # also a named refusal — the operator configured the lane, and a
    # lane that cannot start says so instead of half-serving.
    try:
        mqtt_config = load_mqtt_config()
    except ConfigError as exc:
        print(f"refused to serve: {exc}", file=sys.stderr)
        return 1

    hub: LiveHub | None = None
    bridge: MqttBridge | None = None
    if mqtt_config is not None:
        hub = LiveHub()
        bridge = MqttBridge(mqtt_config, store, hub)
        try:
            bridge.start()
        except (ConnectionRefusedError, OSError) as exc:
            print(f"refused to serve: live lane configured "
                  f"({mqtt_config.describe()}) but the broker is "
                  f"unreachable at startup: {exc}", file=sys.stderr)
            return 1

    server = gateway.serve(policies, tokens, args.upstream,
                           host=args.host, port=args.port,
                           audit_path=args.audit_log,
                           llm_url=args.llm_url, llm_model=args.llm_model,
                           sim_root=args.sim_root,
                           store=store, sessions=sessions,
                           credentials_path=credentials_path,
                           live=hub if bridge is not None else None)
    lane = (f"live lane on {mqtt_config.describe()}"
            if bridge is not None else
            "live lane NOT CONFIGURED (no MQTT config — /v1/live "
            "answers 503 by name)")
    print(f"m8-gateway: authn+RBAC on http://{args.host}:{args.port} -> "
          f"{args.upstream} — {len(tokens)} token(s), "
          f"{len(policies['subjects'])} subject(s), fail-closed, "
          f"live-store mirror on {db}, credential sidecar on "
          f"{credentials_path}, session layer (login/logout/me) "
          f"on /v1/auth/, {lane}", file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        if bridge is not None:
            bridge.stop()
            print(f"m8-gateway: lane summary "
                  f"{json.dumps(bridge.summary(), sort_keys=True)}",
                  file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())