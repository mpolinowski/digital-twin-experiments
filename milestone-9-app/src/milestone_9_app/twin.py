"""The stack's twin entry (m9 T2): m4's API surface over the
TimescaleDB live store — the injection seam.

Why this exists and ``m4-api serve --db`` does not: the --db branch
HARD-CODES ``milestone_8_app.store`` (m4's standalone convenience —
the SQLite oracle's shape). The m9 store is a different implementation
behind the same read surface; m4 must never name it (mirror
discipline), and the stack injects what the surface consumes. So this
module imports m4's ``TwinAPI``/``serve``/``load_policies``/
``parse_tokens`` and m9's ``LiveStore``, and hands the store to
``TwinAPI(store=...)`` — the ONE consumer is /v1/devices (the discovered
pool + write lanes read the projection, never the sidecars).

The same discipline as stack.py, verbatim: the store is NOT built here
(``m9-migrate`` is the explicit import step; a twin that silently
rebuilt the projection would turn every restart into a state-wipe), a
missing store is a named refusal, and the lanes that are NOT configured
answer 503 BY NAME — never a silent empty doc.

Lanes the compose stack deliberately does not feed (named, honest):
  --energy-log    m4's run artifact, uncommitted — the KPI energy
                  section degrades to unavailable (no stream, no number).
  --live-log      m9's live telemetry rides the bridge into the STORE,
                  never a sidecar file; the canonical log is history.
  --db            the m8 SQLite branch — one store implementation ships.
"""
from __future__ import annotations

import argparse
import os
import sys

from milestone_4_app import hierarchy, kpi
from milestone_4_app.api.server import (
    ApiError,
    PolicyError,
    TwinAPI,
    load_policies,
    parse_tokens,
    serve,
)
from milestone_4_app.statemachine import StateError

from milestone_9_app.migrate import DSN_ENV
from milestone_9_app.observability import setup_logging
from milestone_9_app.store import LiveStore, StoreError, dsn_handle
from milestone_9_app.template_registry import TemplateError, \
    load_template_registry


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="m9-twin",
        description="The stack's twin: m4's /v1/ surface over the "
                    "PG/Timescale live store (m9 T2). The store is "
                    "injected here, never named by m4. Build it FIRST: "
                    "m9-migrate --dsn ...")
    parser.add_argument("--events", required=True,
                        help="canonical log (read-only) — the twin's "
                             "history; it serves the log, never writes it")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8799)
    parser.add_argument("--policies", default=None,
                        help="policy file (default: the packaged "
                             "policies.json)")
    parser.add_argument("--tokens", default=None,
                        help="'subject:token,subject:token' "
                             "(default: $M4_API_TOKENS)")
    parser.add_argument("--findings", default=None,
                        help="findings sidecar to read (default: "
                             "run/findings.jsonl)")
    parser.add_argument("--ingest-log", default=None,
                        help="ingestion log (m3 run artifact) for "
                             "/v1/perception-health; without it that "
                             "route answers 503 — unknown is not healthy")
    parser.add_argument("--energy-log", default=None,
                        help="energy sidecar for the KPI energy section; "
                             "the compose stack omits it BY NAME — the "
                             "section degrades to unavailable")
    parser.add_argument("--audit-log", default=None,
                        help="audit lane sidecar to read — the gateway's "
                             "writes land there; the twin only reads")
    parser.add_argument("--discovery-log", default=None,
                        help="device discovery sidecar for /v1/devices; "
                             "with a store injected the discovered pool "
                             "comes from the projection (the bridge's "
                             "NBIRTH lane), not the sidecar")
    parser.add_argument("--dsn", default=None,
                        help=f"the PG/Timescale live store — build it "
                             f"FIRST: m9-migrate --dsn ... (default: "
                             f"${DSN_ENV}; the twin opens the projection; "
                             f"it never fabricates one)")
    args = parser.parse_args(argv)

    # T6's seam: the m9 logger (JSON lines, m6's formatter) — the
    # store's "store open" voice lands in THIS process's stderr, so
    # `docker compose logs twin` shows the projection opening. No
    # telemetry here: the twin is a pure reader; the stack measures.
    setup_logging()

    dsn = args.dsn or os.environ.get(DSN_ENV)
    if not dsn:
        print(f"refused to serve: no DSN — pass --dsn or set "
              f"${DSN_ENV} (the PG/Timescale store's connection string)",
              file=sys.stderr)
        return 1

    try:
        tokens = parse_tokens(args.tokens or os.environ.get("M4_API_TOKENS", ""))
        policies = load_policies(args.policies)
    except (PolicyError, ApiError) as exc:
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

    # The device template registry (T4) — the stack's vocabulary of
    # what a device IS, validated AT THE DOOR: a malformed template
    # refuses the stack BY NAME (fail-closed — a broken registry would
    # serve invented facts). Data, not code: this door is the one place
    # it is parsed; T5's bridge consumes what it validates.
    try:
        load_template_registry()
    except TemplateError as exc:
        print(f"refused to serve: {exc}", file=sys.stderr)
        return 1

    try:
        app = TwinAPI(args.events, policies,
                      findings_path=args.findings,
                      ingest_path=args.ingest_log,
                      energy_path=args.energy_log,
                      audit_path=args.audit_log,
                      discovery_path=args.discovery_log,
                      store=store)
    except (PolicyError, ApiError, kpi.KpiError, StateError,
            hierarchy.HierarchyError) as exc:
        print(f"refused to serve: {exc}", file=sys.stderr)
        return 1

    server = serve(app, tokens, host=args.host, port=args.port)
    print(f"m9-twin: read-only API on http://{args.host}:{args.port} — "
          f"{len(tokens)} token(s), {len(policies['subjects'])} "
          f"subject(s), canonical log {args.events}, live store on "
          f"{dsn_handle(dsn)} (injected; /v1/devices reads the projection)",
          file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
