"""The stack's gateway entry (m8 T1): the stdlib-only edge + the live store.

gateway.py is standalone BY DISCIPLINE — its AST gate forbids ANY
internal or third-party import, anywhere in the tree (lazy imports
included). The live store cannot live inside it; this entry point is
the seam. It imports both, and hands the store to ``gateway.serve()``
by injection: the edge gains a mirror capability it never names.

The store is NOT built here. ``m8-migrate`` is the explicit import
step, and a gateway that silently rebuilt the projection at startup
would turn every restart into a state-wipe. A missing store is a named
error, not a surprise; a populated one is simply opened (schema is
asserted per-op — a stranger stamp is refused by name).
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from milestone_6_app.deploy.gateway import gateway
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

    server = gateway.serve(policies, tokens, args.upstream,
                           host=args.host, port=args.port,
                           audit_path=args.audit_log,
                           llm_url=args.llm_url, llm_model=args.llm_model,
                           sim_root=args.sim_root,
                           store=store)
    print(f"m8-gateway: authn+RBAC on http://{args.host}:{args.port} -> "
          f"{args.upstream} — {len(tokens)} token(s), "
          f"{len(policies['subjects'])} subject(s), fail-closed, "
          f"live-store mirror on {db}", file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())