"""The stack's one-shot store bootstrap (m9 T2).

``m9-migrate`` REFUSES a populated store — correct for a human at a
shell, wrong for ``docker compose up``: a re-``up`` must stay green, and
a bootstrap that crash-looped on "already built" would turn every restart
into a red service. This wrapper is the difference:

  - the store already built (stamp present)  -> exit 0, named, done —
    and the read-only consumer role (T3) converges to its declared knob
    on the way out (an empty knob is a named note, never a guess);
  - the store not built                      -> hand the exact flags to
    m9-migrate and let IT do the build (the explicit import step —
    bootstrap never builds anything itself);
  - anything else (unreachable DB, stranger
    stamp)                                   -> the named refusal
    propagates; migrate refuses it too, by name.

The exit code IS the health (m6's one-shot precedent): 0 = ready,
1 = named refusal. ``restart: "no"`` in the compose file — a restart
policy would either mask a refusal (retry loop) or hide a success.
"""
from __future__ import annotations

import argparse
import os
import sys

from milestone_9_app.migrate import DSN_ENV, main as migrate_main
from milestone_9_app.store import LiveStore, RO_PASSWORD_ENV, StoreError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="m9-bootstrap",
        description="Build the live store if it is not built; do nothing "
                    "if it is (idempotent `docker compose up`). The exit "
                    "code is the health.")
    parser.add_argument("--dsn", default=None,
                        help=f"the PG/Timescale DSN (default: ${DSN_ENV})")
    parser.add_argument("--placements", default=None,
                        help="placements seed (forwarded to m9-migrate)")
    parser.add_argument("--users", default=None,
                        help="users seed (forwarded to m9-migrate)")
    parser.add_argument("--names", default=None,
                        help="names seed (forwarded to m9-migrate)")
    args = parser.parse_args(argv)

    dsn = args.dsn or os.environ.get(DSN_ENV)
    if not dsn:
        print("m9-bootstrap: refused: no DSN — pass --dsn or set "
              f"${DSN_ENV}", file=sys.stderr)
        return 1

    try:
        store = LiveStore(dsn)
        store.require_built()
    except StoreError as exc:
        # Not built (or not reachable) — the explicit import step runs.
        # An unreachable DB refuses here too, and migrate refuses it by
        # name as well: one vocabulary, one outcome.
        print(f"m9-bootstrap: store not built ({exc}) — running "
              f"m9-migrate", file=sys.stderr)
        cmd = ["--dsn", dsn]
        for flag, value in (("--placements", args.placements),
                            ("--users", args.users),
                            ("--names", args.names)):
            if value:
                cmd += [flag, value]
        return migrate_main(cmd)

    print("m9-bootstrap: store already built — nothing to rebuild (idempotent "
          "up; re-building is m9-migrate --fresh's job, never this one's)",
          file=sys.stderr)
    # The read-only consumer role (m9 T3) converges on EVERY up, built
    # or not: the declared knob is authoritative (an empty knob is a
    # named note, never a guessed password), and the SELECT grants
    # re-assert. A refused password (non-alnum) is the named 1, same as
    # every other refusal here — the exit code stays the health.
    try:
        note = store.ensure_readonly_role(os.environ.get(RO_PASSWORD_ENV))
    except StoreError as exc:
        print(f"m9-bootstrap: refused: {exc}", file=sys.stderr)
        return 1
    print(f"m9-bootstrap: {note}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
