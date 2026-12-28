"""Auth edge (R1 / ROADMAP 5.2): authn + RBAC terminate HERE, stateless.

Ditto gateway pattern: this is the stack's only public surface. The twin
(api/server.py) runs behind it with zero authorization logic — a request
that reaches the twin has already been decided. Tokens are config (env,
``subject:token`` pairs), policy is data (the SAME ``policies.json`` the
twin's surface is documented against — deny wins, default-deny). Every
request is logged as one JSON line, so a denial is visible in
``docker compose logs gateway`` with the policy row that caused it.

Decision order per request — fail-closed at every step:

1. authn: ``Authorization: Bearer <token>`` -> subject (stateless env
   lookup). Missing or unknown token -> 401. No routing knowledge is
   used and no handler runs.
2. method: GET only; writes are 405 at the edge (the twin is read-only
   by construction too — the edge refuses first, loudly). Authn comes
   first: a stranger's POST is 401, never a method hint.
3. action: path -> policy action via ACTION_MAP (mirrors the twin's
   ROUTES; a test asserts the two never drift). Unknown path -> no
   action -> step 4's default.
4. RBAC: policies.json. Denied -> 403 citing the policy row. No action
   for the path -> denied by the file's default ("the gateway refuses
   what it cannot grant" — fail-closed, no route-existence oracle).
5. allow: forward to the twin (X-Subject rides along for traceability),
   stream the response back verbatim. Upstream down -> 502, never a
   silent 404.

Standalone by discipline: imports stdlib ONLY — it cannot reach into
the app's internals (an AST test proves it, the m4 consumer pattern).
The gateway could be replaced by any Ditto-shaped edge tomorrow; the
contract is this file's decision order, nothing more.

Run it:  python gateway.py --upstream http://twin:8799 \
             --policy .../policies.json [--host 0.0.0.0] [--port 8799]
         tokens: --tokens 'subject:token,...'  (default: $GATEWAY_TOKENS)
"""
from __future__ import annotations

import argparse
import hmac
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

# Path -> policy action. Mirrors the twin's ROUTES (api/server.py);
# tests/test_r1.py asserts the two maps never drift. /v1/entities/<id>
# is the one dynamic family (prefix rule below).
ACTION_MAP: dict[str, str] = {
    "/v1/health":    "read:health",
    "/v1/hierarchy": "read:hierarchy",
    "/v1/entities":  "read:entity",
    "/v1/lineage":   "read:lineage",
    "/v1/machines":  "read:state",
    "/v1/events":    "read:events",
    "/v1/kpis":      "read:kpis",
    "/v1/alarms":    "read:alarms",
    "/v1/findings":  "read:findings",
    "/v1/telemetry": "read:telemetry",
    # O1 scope change (Mike-approved): perception health doc over /v1/.
    # Mirrored here so the route is never an unguarded production endpoint.
    "/v1/perception-health": "read:perception",
    # O2 scope change (Mike-approved): the floor layout contract. Mirrored
    # here so the route is never an unguarded production endpoint; covered
    # by the ops/analytics/auditor "read" prefix, contractor stays out.
    "/v1/layout": "read:layout",
}
ENTITY_PREFIX = "/v1/entities/"

WRITE_METHODS = ("POST", "PUT", "PATCH", "DELETE")

FORWARD_TIMEOUT_S = 10


class GatewayError(ValueError):
    """The edge's own configuration is broken — refuse to serve."""


# ---------------------------------------------------------------------------
# the decision brain — pure data checks, no sockets (tests drive it directly)
# ---------------------------------------------------------------------------
def parse_tokens(spec: str) -> dict[str, str]:
    """Parse 'subject:token,subject:token' into {token: subject}.

    Tokens are edge CONFIGURATION, not policy data — but the shape is
    strict and duplicates are loud: one subject, one token, no sharing.
    """
    tokens: dict[str, str] = {}
    for pair in spec.split(","):
        pair = pair.strip()
        if not pair:
            continue
        if ":" not in pair:
            raise GatewayError(f"bad token spec {pair!r} — want subject:token")
        subject, _, token = pair.partition(":")
        subject, token = subject.strip(), token.strip()
        if not subject or not token:
            raise GatewayError(f"bad token spec {pair!r} — empty subject/token")
        if token in tokens:
            raise GatewayError(f"duplicate token for {subject!r}/{tokens[token]!r}")
        tokens[token] = subject
    if not tokens:
        raise GatewayError("no tokens configured — the edge refuses to serve "
                           "without authn")
    return tokens


def load_policies(path: str | Path) -> dict:
    """Parse and validate policies.json. Malformed policy = loud refusal.

    Same validation contract as the twin's former edge (m4 3.4):
    default must be 'deny', subjects must be a non-empty dict, grants
    must be string lists. The gateway owns the policy now; the file
    itself did not move.
    """
    path = Path(path)
    try:
        policies = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise GatewayError(f"cannot read policies {path}: {exc}") from exc
    if policies.get("default") != "deny":
        raise GatewayError("policies.json default must be 'deny' "
                           "(default-deny is the pattern; an allow-by-default "
                           "file is not a policy)")
    subjects = policies.get("subjects")
    if not isinstance(subjects, dict) or not subjects:
        raise GatewayError("policies.json needs a non-empty 'subjects' object")
    for name, subj in subjects.items():
        for key in ("allow", "deny"):
            grants = subj.get(key, [])
            if not isinstance(grants, list) or not all(
                    isinstance(g, str) for g in grants):
                raise GatewayError(f"subject {name!r}: {key} must be a list "
                                   "of permission strings")
    return policies


def _pattern_grants(action: str, patterns: list[str]) -> bool:
    """Prefix-segment match: 'read' grants 'read:kpis'; 'read:k' does not."""
    return any(p == action or action.startswith(p + ":") for p in patterns)


def authorize(policies: dict, subject: str,
              action: str) -> tuple[bool, str]:
    """The edge's whole authorization decision: (allowed, why).

    Deny wins over allow; an unknown subject falls through to the file's
    default (deny). The 'why' cites the policy — a denial a human can
    read and fix in data, not in code.
    """
    subj = policies.get("subjects", {}).get(subject)
    if subj is None:
        return False, (f"denied: subject {subject!r} is not in policies.json "
                       f"— default {policies['default']}")
    if _pattern_grants(action, subj.get("deny", [])):
        return False, (f"denied: policies.json denies {action!r} for "
                       f"{subject!r} (deny wins)")
    if _pattern_grants(action, subj.get("allow", [])):
        return True, f"allowed: policies.json grants {action!r} to {subject!r}"
    return False, (f"denied: policies.json grants nothing for {action!r} on "
                   f"{subject!r} — default {policies['default']}")


def route_action(path: str) -> str | None:
    """Path -> policy action, or None (unknown path = no grantable action).

    The gateway deliberately keeps NO routing knowledge beyond the
    action map: it grants or denies, it never guesses what a path means.
    An unknown path yields None and the decision falls through to the
    policy default — fail-closed, and no route-existence oracle.
    """
    if path in ACTION_MAP:
        return ACTION_MAP[path]
    if path.startswith(ENTITY_PREFIX) and len(path) > len(ENTITY_PREFIX):
        return ACTION_MAP["/v1/entities"]
    return None


def decide(method: str, auth_header: str | None, path: str,
           policies: dict, tokens: dict[str, str]) -> dict:
    """One request, one decision. Pure: (status, payload, log row).

    The whole edge in one function — tests drive this directly, no
    sockets, and the access log is assembled from the same fields the
    client sees, so a denial is never quieter than its 403.
    """
    at = datetime.now(timezone.utc).isoformat()

    def row(subject: str | None, action: str | None, verdict: str,
            status: int, payload: dict, why: str | None = None) -> dict:
        return {"status": status, "payload": payload, "log": {
            "at": at, "method": method, "path": path, "subject": subject,
            "action": action, "decision": verdict, "status": status,
            "why": why,
        }}

    # 1. authn — bearer token -> subject. Stateless; no routing involved.
    #    Authn before method discipline: an unauthenticated POST is 401,
    #    never a method hint to a stranger (m4's edge order, kept).
    subject = _bearer(tokens, auth_header)
    if subject is None:
        return row(None, None, "unauthorized", 401,
                   {"error": "unauthorized",
                    "detail": "Authorization: Bearer <token> is required — "
                              "every route, including health"},
                   "missing or unknown bearer token")

    # 2. method discipline — the edge refuses writes before forwarding.
    if method in WRITE_METHODS:
        return row(subject, None, "method_not_allowed", 405,
                   {"error": "method not allowed",
                    "detail": "the stack is read-only by design — the "
                              "gateway refuses writes before the twin"},
                   "write method refused at the edge")

    # 3+4. action, then RBAC. Unknown path -> no action -> default-deny.
    action = route_action(path)
    if action is None:
        return row(subject, None, "forbidden", 403,
                   {"error": "forbidden", "subject": subject,
                    "detail": f"no policy action for {path} — the gateway "
                              f"refuses what it cannot grant "
                              f"(default {policies['default']})"},
                   "path has no grantable action")
    allowed, why = authorize(policies, subject, action)
    if not allowed:
        return row(subject, action, "forbidden", 403,
                   {"error": "forbidden", "detail": why,
                    "subject": subject, "action": action},
                   why)

    # 5. allow — the handler forwards; this brain stays pure.
    return row(subject, action, "allow", 200, {}, why)


def _bearer(tokens: dict[str, str], header: str | None) -> str | None:
    """Bearer token -> subject, or None. Pure: no state, no sockets.

    The token comparison is constant-time (hmac.compare_digest): a dict
    lookup short-circuits on the first differing byte, which leaks how
    much of a guessed token was right — a prefix oracle for anyone
    patient enough to hammer the edge. Tokens are unique by construction
    (the parser refuses duplicates), so at most one can ever match.
    """
    if not header:
        return None
    parts = header.split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    supplied = parts[1].encode("utf-8")
    for token, subject in tokens.items():
        if hmac.compare_digest(supplied, token.encode("utf-8")):
            return subject
    return None


# ---------------------------------------------------------------------------
# stdlib http.server wiring — the only part that touches sockets
# ---------------------------------------------------------------------------
def forward(upstream: str, method: str, path: str,
            subject: str) -> tuple[int, bytes, str]:
    """GET one path from the twin, verbatim. (status, body, content-type).

    The twin's answer is streamed back untouched — the gateway forwards,
    it does not re-render. Upstream failure is 502 with the reason: an
    edge that hides its upstream's death invents a silent 404.
    """
    url = upstream.rstrip("/") + path
    request = urllib.request.Request(url, method=method,
                                     headers={"X-Subject": subject or ""})
    try:
        with urllib.request.urlopen(request, timeout=FORWARD_TIMEOUT_S) as resp:
            return (resp.status, resp.read(),
                    resp.headers.get("Content-Type", "application/json"))
    except urllib.error.HTTPError as exc:  # the twin said something itself
        return exc.code, exc.read(), "application/json"
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return 502, json.dumps({
            "error": "bad gateway",
            "detail": f"twin unreachable at {url}: {exc}",
        }, indent=2, sort_keys=True).encode("utf-8"), "application/json"


class _GatewayHandler(BaseHTTPRequestHandler):
    policies: dict = {}            # set by serve()
    tokens: dict = {}              # set by serve()
    upstream: str = ""             # set by serve()

    def do_GET(self) -> None:  # noqa: N802 — stdlib naming
        self._handle("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._handle("POST")

    def do_PUT(self) -> None:  # noqa: N802
        self._handle("PUT")

    def do_PATCH(self) -> None:  # noqa: N802
        self._handle("PATCH")

    def do_DELETE(self) -> None:  # noqa: N802
        self._handle("DELETE")

    def _handle(self, method: str) -> None:
        parsed = urlparse(self.path)
        decision = decide(method, self.headers.get("Authorization"),
                          parsed.path, self.policies, self.tokens)
        status, payload, log_row = (decision["status"], decision["payload"],
                                    decision["log"])

        # Allowed: forward and stream the twin's answer verbatim.
        if status == 200:
            qs = parsed.query
            url_path = parsed.path + (f"?{qs}" if qs else "")
            status, body, ctype = forward(
                self.upstream, method, url_path, log_row["subject"])
            payload = None
        else:
            body = json.dumps(payload, indent=2, sort_keys=True).encode("utf-8")
            ctype = "application/json"

        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

        # One JSON line per request — denials land here with the policy
        # row that caused them (the R1 gate's evidence, in the log).
        print(json.dumps(log_row, sort_keys=True), flush=True)

    def log_message(self, fmt, *args) -> None:  # quiet but honest
        print(f"m6-gateway: {self.address_string()} {fmt % args}",
              file=sys.stderr)


def serve(policies: dict, tokens: dict[str, str], upstream: str,
          host: str = "127.0.0.1", port: int = 8799) -> ThreadingHTTPServer:
    _GatewayHandler.policies = policies
    _GatewayHandler.tokens = tokens
    _GatewayHandler.upstream = upstream
    server = ThreadingHTTPServer((host, port), _GatewayHandler)
    return server


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="m6-gateway",
        description="The stack's auth edge: bearer authn + policy-as-data "
                    "RBAC terminate here; the twin behind it is a pure "
                    "reader.")
    parser.add_argument("--upstream", required=True,
                        help="twin base URL (e.g. http://twin:8799)")
    parser.add_argument("--policy", required=True,
                        help="policies.json (the twin's, unchanged)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8799)
    parser.add_argument("--tokens", default=None,
                        help="'subject:token,subject:token' "
                             "(default: $GATEWAY_TOKENS)")
    args = parser.parse_args(argv)

    try:
        policies = load_policies(args.policy)
        tokens = parse_tokens(args.tokens
                              or os.environ.get("GATEWAY_TOKENS", ""))
    except GatewayError as exc:
        print(f"refused to serve: {exc}", file=sys.stderr)
        return 1

    server = serve(policies, tokens, args.upstream,
                   host=args.host, port=args.port)
    print(f"m6-gateway: authn+RBAC on http://{args.host}:{args.port} -> "
          f"{args.upstream} — {len(tokens)} token(s), "
          f"{len(policies['subjects'])} subject(s), fail-closed",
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


__all__ = [
    "GatewayError", "parse_tokens", "load_policies", "authorize",
    "route_action", "decide", "forward", "serve", "ACTION_MAP",
    "WRITE_METHODS", "main",
]