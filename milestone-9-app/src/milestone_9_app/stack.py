"""The stack's gateway entry (m9 T1+): the stdlib-only edge, the
TimescaleDB live store, the session layer, and the MQTT ingestion
lane.

gateway.py is standalone BY DISCIPLINE — its AST gate forbids ANY
internal or third-party import, anywhere in the tree (lazy imports
included). The live store, the session registry, and the MQTT bridge
cannot live inside it; this entry point is the seam. It imports all
three, and hands them to ``gateway.serve()`` by injection: the edge
gains a mirror capability, a session capability, and a live-stream
capability it never names. psycopg rides HERE, in the store module —
the gateway's source never names it.

The store is NOT built here. ``m9-migrate`` is the explicit import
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
from milestone_6_app.observability import setup_telemetry

from milestone_9_app.ask_tool import AskToolClient
from milestone_9_app.bridge import MqttBridge
from milestone_9_app.config import ConfigError, load_mqtt_config
from milestone_9_app.live import LiveHub
from milestone_9_app.migrate import DSN_ENV
from milestone_9_app.observability import setup_logging, \
    start_metric_flush
from milestone_9_app.session import SessionRegistry
from milestone_9_app.store import LiveStore, StoreError, dsn_handle
from milestone_9_app.template_registry import TemplateError, \
    load_template_registry


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="m9-gateway",
        description="The stack's auth edge with the TimescaleDB live "
                    "store mirror (m9 T1): the m6-gateway argument "
                    "surface, plus --dsn. The store is injected here, "
                    "never imported by the gateway.")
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
    parser.add_argument("--findings", default=None,
                        help="the transport-lane findings sidecar the "
                             "bridge writes when the broker goes down "
                             "(T6): m4's record shape, deduped against "
                             "the sidecar's own history. The twin reads "
                             "it (--findings) and the edge proxies "
                             "/v1/findings. Default: NOT CONFIGURED — "
                             "the bridge names the omission (compose "
                             "passes /data/state/findings.jsonl)")
    parser.add_argument("--llm-url",
                        default=os.environ.get("TWIN_LLM_URL",
                                               gateway.LLM_URL_DEFAULT),
                        help="the local model's OpenAI-shaped base URL "
                             "(O5). Env TWIN_LLM_URL is the deployment "
                             "knob: the gateway runs in a container, so "
                             "the host's loopback is NOT its loopback")
    parser.add_argument("--llm-model", default=gateway.LLM_MODEL_DEFAULT,
                        help="the model name to ask (O5)")
    parser.add_argument("--sim-root", default=None,
                        help="m5 artifact root for the sim lane (O6)")
    parser.add_argument("--dsn", default=None,
                        help=f"the PG/Timescale live store to mirror "
                             f"writes into — build it FIRST: "
                             f"m9-migrate --dsn ... (default: "
                             f"${DSN_ENV}; the gateway opens the "
                             f"projection; it never fabricates one)")
    parser.add_argument("--credentials", default=None,
                        help="the login-record sidecar (default: "
                             "run/credentials.json, beside the store's "
                             "run directory)")
    args = parser.parse_args(argv)

    # T6's JSON logging installs FIRST — before any door, so the
    # store's own "store open" voice at require_built lands as a
    # structured line, not a dropped record (the refusals below are
    # print()s, never log records: a refused startup says its piece
    # plainly, and pays for no telemetry it never opened).
    setup_logging()

    dsn = args.dsn or os.environ.get(DSN_ENV)
    if not dsn:
        print(f"refused to serve: no DSN — pass --dsn or set "
              f"${DSN_ENV} (the PG/Timescale store's connection string)",
              file=sys.stderr)
        return 1
    credentials_path = Path(args.credentials) if args.credentials \
        else Path("run/credentials.json")

    try:
        policies = gateway.load_policies(args.policy)
        tokens = gateway.parse_tokens(args.tokens
                                      or os.environ.get("GATEWAY_TOKENS", ""))
    except gateway.GatewayError as exc:
        print(f"refused to serve: {exc}", file=sys.stderr)
        return 1

    try:
        # The store must EXIST AND carry its stamp — a typo'd DSN is a
        # named error at startup, never an empty projection at runtime.
        store = LiveStore(dsn)
        store.require_built()
    except StoreError as exc:
        print(f"refused to serve: {exc}", file=sys.stderr)
        return 1

    # The session layer — per-user tokens over the store's roster
    # (users.json folded over the audit sidecar). The registry never
    # opens the database: the roster provider IS the store's read
    # surface, called fresh at every login and every lockout check —
    # user writes move the roster, and a stale answer is a guard that
    # guards nothing. Sessions live in the gateway's memory: they die
    # with this process (named seam in session.py).
    sessions = SessionRegistry(roster_provider=store.roster)

    # The login records live in a SIDECAR beside the run directory —
    # NOT in the roster (users.json is a seed; the runtime roster is
    # the store's users table), NOT in the audit lane (append-only
    # forever — a hash there could never be removed, not even when the
    # user leaves).
    credentials_path.parent.mkdir(parents=True, exist_ok=True)

    # The ingestion lane — config, hub, bridge. The lane is OPTIONAL:
    # no MQTT config anywhere means NOT CONFIGURED (named, honest —
    # /v1/live answers 503 by name, the Live badge renders that, no
    # silent fallback). A config ERROR (placeholder, bad port, half
    # credential) is fatal at startup: a typo'd configuration that
    # silently disables the lane is worse than a refusal. A configured
    # broker that is unreachable AT STARTUP is also a named refusal —
    # the operator configured the lane, and a lane that cannot start
    # says so instead of half-serving.
    try:
        mqtt_config = load_mqtt_config()
    except ConfigError as exc:
        print(f"refused to serve: {exc}", file=sys.stderr)
        return 1

    # The device template registry (T4) — the stack's vocabulary of
    # what a device IS, validated AT THE DOOR: a malformed template
    # refuses the stack BY NAME (fail-closed — a broken registry would
    # serve invented facts). Data, not code: this door is the one place
    # it is parsed; the validated registry rides into the bridge, which
    # checks every NBIRTH template hint against it BEFORE a device
    # exists anywhere (T5).
    try:
        registry = load_template_registry()
    except TemplateError as exc:
        print(f"refused to serve: {exc}", file=sys.stderr)
        return 1

    # -- observability (T6): the OTel seam ---------------------------------
    # console exporters by default — OTLP is the NAMED swap (m6's
    # module owns the exporter choice; nothing here re-implements it).
    # The flush cadence is THIS process's knob: console metrics print
    # AT flush, and a server flushes on its own timer rather than
    # waiting out the periodic reader's deliberately-long default.
    # (The JSON handler is already up — setup_logging ran at the door.)
    flush_knob = os.environ.get("M9_TELEMETRY_FLUSH_S", "60")
    try:
        flush_interval_s = float(flush_knob)
    except ValueError:
        print(f"refused to serve: M9_TELEMETRY_FLUSH_S={flush_knob!r} "
              "is not a number (seconds between metric flushes)",
              file=sys.stderr)
        return 1
    tracer_provider, meter_provider = setup_telemetry(console=True)
    start_metric_flush(meter_provider, flush_interval_s)

    # The transport lane's findings sidecar (T6) — the bridge OWNS the
    # write (it observed the outage); the twin reads it, the edge
    # proxies it. None = not configured: the bridge NAMES the omission.
    findings_path = Path(args.findings) if args.findings else None

    hub: LiveHub | None = None
    bridge: MqttBridge | None = None
    ask_client: AskToolClient | None = None
    try:
        if mqtt_config is not None:
            hub = LiveHub()
            bridge = MqttBridge(mqtt_config, store, hub, registry=registry,
                                findings_path=findings_path,
                                tracer_provider=tracer_provider,
                                meter_provider=meter_provider)
            try:
                bridge.start()
            except (ConnectionRefusedError, OSError) as exc:
                print(f"refused to serve: live lane configured "
                      f"({mqtt_config.describe()}) but the broker is "
                      f"unreachable at startup: {exc}", file=sys.stderr)
                return 1

        # The grounded-ask tool (m9 Q1): the WHOLE ask — grounding
        # reads, model call, citation validation — lives in a stdio MCP
        # child this process spawns and injects. A child that cannot
        # spawn (or will not hand-shake) is a NAMED REFUSAL here: the
        # stack's ask lane is configured or it is not, and a broken
        # deployment must not hide behind honest-but-useless 502s. A
        # child that dies LATER is a per-request 502 (the client
        # answers in the gateway's shape, never raising) — the edge
        # that serves everything else does not crash with it.
        ask_client = AskToolClient(twin_base_url=args.upstream,
                                   llm_url=args.llm_url,
                                   llm_model=args.llm_model)
        try:
            ask_client.start()
        except (OSError, RuntimeError) as exc:
            print(f"refused to serve: the grounded-ask tool could not "
                  f"start: {exc}", file=sys.stderr)
            return 1

        server = gateway.serve(policies, tokens, args.upstream,
                               host=args.host, port=args.port,
                               audit_path=args.audit_log,
                               llm_url=args.llm_url,
                               llm_model=args.llm_model,
                               sim_root=args.sim_root,
                               store=store, sessions=sessions,
                               credentials_path=credentials_path,
                               live=hub if bridge is not None else None,
                               ask_tool=ask_client)
        lane = (f"live lane on {mqtt_config.describe()}"
                if bridge is not None else
                "live lane NOT CONFIGURED (no MQTT config — /v1/live "
                "answers 503 by name)")
        print(f"m9-gateway: authn+RBAC on http://{args.host}:{args.port} -> "
              f"{args.upstream} — {len(tokens)} token(s), "
              f"{len(policies['subjects'])} subject(s), fail-closed, "
              f"live-store mirror on {dsn_handle(dsn)}, "
              f"credential sidecar on "
              f"{credentials_path}, session layer (login/logout/me) "
              f"on /v1/auth/, ask tool {ask_client.describe()} (m9 Q1), "
              f"{lane}", file=sys.stderr)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
            if bridge is not None:
                bridge.stop()
                print(f"m9-gateway: lane summary "
                      f"{json.dumps(bridge.summary(), sort_keys=True)}",
                      file=sys.stderr)
    finally:
        # The ask tool goes down with the edge that spawned it (the
        # child outlives nothing it serves). Then the final dump, and
        # the providers close (m6's CLI does the same dance on the way
        # out): the console exporters print what the lane recorded — on
        # the flush timer AND on the way down. Every exit path (served,
        # interrupted, refused) pays for its own telemetry; a refused
        # startup flushes nothing and closes everything, never silently.
        if ask_client is not None:
            ask_client.close()
        meter_provider.force_flush()
        tracer_provider.shutdown()
        meter_provider.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())