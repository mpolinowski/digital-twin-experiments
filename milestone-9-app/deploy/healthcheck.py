"""The stack's healthcheck probe — stdlib only, shared by twin and
gateway (m9 T2).

m6's healthchecks were python one-liners in the compose file; this is
the same probe, readable and testable. It GETs the URL with the FIRST
pair's token from the named env (m4's every route — health included —
requires a token, so the probe is authenticated ON PURPOSE: a healthy
answer here proves authn + policy + fold + store all stand).

Exit 0 = healthy (status 'ok'); non-zero = unhealthy, named on stderr.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="healthcheck",
        description="Authenticated GET; healthy iff the doc says ok.")
    parser.add_argument("--url", required=True)
    parser.add_argument("--tokens-env", default="M4_API_TOKENS",
                        help="env carrying the 'subject:token,...' list "
                             "(the FIRST pair's token is the bearer)")
    args = parser.parse_args(argv)

    spec = os.environ.get(args.tokens_env, "")
    pair = spec.split(",")[0].split(":", 1)
    if len(pair) != 2 or not pair[1].strip():
        print(f"healthcheck: no token in ${args.tokens_env} — refusing to "
              f"probe an unauthenticated surface as if it were healthy",
              file=sys.stderr)
        return 1

    request = urllib.request.Request(
        args.url, headers={"Authorization": f"Bearer {pair[1].strip()}"})
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            doc = json.load(response)
    except Exception as exc:  # every failure is unhealthy — named
        print(f"healthcheck: {args.url} unanswered: {exc}", file=sys.stderr)
        return 1

    if doc.get("status") != "ok":
        print(f"healthcheck: {args.url} answered but NOT ok: {doc}",
              file=sys.stderr)
        return 1
    print(f"healthcheck: {args.url} ok", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
