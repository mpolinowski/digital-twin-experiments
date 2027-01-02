"""The retention policy CLI (T3): m3's policy, enforced on the new
substrate.

The policy is DATA (``policies/retention.json``, schema
``milestone-9-retention/1``): per event class, what the store keeps
and for how long. Applying it is EXPLICIT — the default is a dry
report that changes nothing (m6's discipline), and ``--apply`` is a
decision a human makes. The canonical log is NEVER touched: its class
is ``forever``, and the m6 "log bytes pinned" test carries that
enforcement — this CLI has no code path that opens the log.

What enforcement means on Timescale (2.32.3, drilled):

- **compression** — ``readings`` gains the columnstore layout
  (segmentby ``device_id, metric``, orderby ``ts DESC`` — the store's
  schema design, not policy data), and a background job compresses
  chunks older than ``compress_after``. Chunks compress, tables
  don't:
  reads pass through compressed chunks transparently (drilled:
  ``compress_chunk`` then SELECT works, ``decompress_chunk`` reverts).
- **retention** — a background job drops chunks whose entire range is
  older than the drop-after horizon. Chunks are dropped, never rows:
  a chunk is the unit of time, and dropping one is O(1) DDL, not a
  DELETE storm.
- **idempotence** — both jobs are added ``if_not_exists``: a re-apply
  returns -1 + a NOTICE and leaves the existing job alone (drilled).
  The report reads the jobs back from the catalog
  (``_timescaledb_catalog.bgw_job``), so "already in place" is
  evidence, not assumption.

The role of this module is the REPORT and the DECISION; the SQL lives
in the store (its schema, its catalog views, its vocabulary). The
store's own ``DROP ROLE`` discipline applies here too: nothing in this
CLI removes a role, a grant, or a job — it only reports and adds.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

from .store import _INTERVAL_RE, LiveStore, StoreError, dsn_handle

# The store's DSN knob — the SAME name migrate.py, bootstrap.py, the
# stack, and the tests read (one knob, one name, every gate).
DSN_ENV = "TWIN_PG_DSN"

# The policy file's schema marker — a stranger file is a named refusal,
# never a guess at its meaning.
POLICY_SCHEMA = "milestone-9-retention/1"

# The class vocabulary this CLI enforces. Unknown classes are refused
# (fail-closed); the two known ones have declared shapes (below).
_CLASSES = ("telemetry", "log")

# The telemetry class's full key vocabulary — every key the CLI reads.
# A key outside it names no decision, and a key that names no decision
# is a trap: it looks authoritative, reports itself as active, and
# does nothing (the dead hot_window knob is the precedent). Refused,
# never ignored — a stale policy must fail loudly, not quietly.
_TELEMETRY_KEYS = frozenset({"class", "target", "compress_after",
                             "drop_after"})

# The log class's key vocabulary — same rule, same reason: the class
# makes exactly one decision (policy: forever); the rest is
# description, and a key that names no decision is refused, never
# ignored.
_LOG_KEYS = frozenset({"class", "target", "policy"})

# Where the policy file lives. Order: an explicit --policy (the
# operator's word, always wins) > $TWIN_RETENTION_POLICY > the image's
# explicit COPY (/opt/policies/, the Dockerfile's discipline — a wheel
# build does not guarantee package data, so the image names the path)
# > the repo file (an editable/host install finds its own). The last
# is a convenience for the laptop, never a silent default: if none of
# these exist, the refusal NAMES every path it tried.
_PACKAGED = Path("/opt/policies/retention.json")
_ENV_KNOB = "TWIN_RETENTION_POLICY"
_REPO = Path(__file__).resolve().parents[2] / "policies" / "retention.json"


class RetentionError(RuntimeError):
    """A retention operation refused — loudly, with the reason (m6's
    RecoveryError precedent: a silent retention is not a retention)."""


# ---------------------------------------------------------------------------
# the policy file — data, validated at the boundary
# ---------------------------------------------------------------------------
def load_policy(path: str | Path) -> dict:
    """Parse and validate the policy file. Malformed = named refusal.

    The checks are the shape of the decision: the schema marker, the
    class vocabulary, and — for the telemetry class — a target this
    store actually owns plus two named intervals in Timescale
    grammar. For the log class, exactly one honest answer exists:
    ``forever``. A policy that says otherwise is not enforced, not
    even parsed into meaning — it is refused, by name. Both classes
    refuse keys beyond their vocabulary: a stale knob is refused,
    never ignored."""
    path = Path(path)
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise RetentionError(f"policy file missing: {path}") from exc
    except json.JSONDecodeError as exc:
        raise RetentionError(
            f"policy file is not valid JSON ({path}): {exc}") from exc
    if not isinstance(doc, dict):
        raise RetentionError(f"policy doc must be a JSON object ({path})")
    if doc.get("schema") != POLICY_SCHEMA:
        raise RetentionError(
            f"unknown policy schema {doc.get('schema')!r} ({path}) — "
            f"expected {POLICY_SCHEMA!r}; a stranger policy is refused, "
            "never guessed at")
    classes = doc.get("classes")
    if not isinstance(classes, list) or not classes:
        raise RetentionError(f"{path}: 'classes' must be a non-empty list")
    by_class: dict[str, dict] = {}
    for item in classes:
        if not isinstance(item, dict) or "class" not in item:
            raise RetentionError(
                f"{path}: every class needs a 'class' key — got {item!r}")
        name = item["class"]
        if name not in _CLASSES:
            raise RetentionError(
                f"{path}: unknown class {name!r} — this CLI enforces "
                f"({', '.join(_CLASSES)}), and an unknown class is "
                "refused, never ignored")
        if name in by_class:
            raise RetentionError(f"{path}: duplicate class {name!r}")
        by_class[name] = item
    for required in _CLASSES:
        if required not in by_class:
            raise RetentionError(
                f"{path}: the {required!r} class is missing — the policy "
                "covers both sides of the store, or it is not a policy")
    telemetry = by_class["telemetry"]
    if telemetry.get("target") != "readings":
        raise RetentionError(
            f"{path}: the telemetry class targets "
            f"{telemetry.get('target')!r}, not 'readings' — this store "
            "owns exactly that hypertable; a policy naming another "
            "target is refused, not redirected")
    unknown = sorted(set(telemetry) - _TELEMETRY_KEYS)
    if unknown:
        raise RetentionError(
            f"{path}: the telemetry class carries unknown key(s) "
            f"{', '.join(unknown)} — the vocabulary is "
            f"{', '.join(sorted(_TELEMETRY_KEYS))}; a key that names "
            "no decision is refused, never ignored")
    for field in ("compress_after", "drop_after"):
        interval = telemetry.get(field)
        if not isinstance(interval, str) or not _INTERVAL_RE.match(interval):
            raise RetentionError(
                f"{path}: telemetry.{field} is {interval!r} — expected "
                "Timescale grammar 'N unit' (seconds/minutes/hours/"
                "days/weeks)")
    log = by_class["log"]
    unknown = sorted(set(log) - _LOG_KEYS)
    if unknown:
        raise RetentionError(
            f"{path}: the log class carries unknown key(s) "
            f"{', '.join(unknown)} — the vocabulary is "
            f"{', '.join(sorted(_LOG_KEYS))}; a key that names "
            "no decision is refused, never ignored")
    if log.get("policy") != "forever":
        raise RetentionError(
            f"{path}: the log class policy is {log.get('policy')!r} — "
            "the canonical log is FOREVER (the immutable record; m6's "
            "bytes-pin test carries the enforcement). A policy that "
            "prunes the log is refused, not obeyed")
    return doc


def _resolve_policy_path(explicit: str | None) -> Path:
    """The policy file, by the declared order — and a refusal that
    names every path it tried, so the operator knows where to put it."""
    if explicit is not None:
        return Path(explicit)
    from_env = os.environ.get(_ENV_KNOB)
    if from_env:
        return Path(from_env)
    for candidate in (_PACKAGED, _REPO):
        if candidate.exists():
            return candidate
    raise RetentionError(
        "no retention policy file — tried: an explicit --policy, "
        f"${_ENV_KNOB}, {_PACKAGED} (the image's explicit COPY), "
        f"{_REPO} (the repo file). Pass --policy, or set the knob")


# ---------------------------------------------------------------------------
# the report — the dry default
# ---------------------------------------------------------------------------
def plan(store: LiveStore, policy: dict) -> dict:
    """What enforcement WOULD do — read-only, nothing changes.

    The report reads the CURRENT state from the catalog (compression
    reloptions, policy jobs, chunk counts) and lists the actions a
    ``--apply`` would take. Every number here is evidence: a job that
    is already in place is cited by id, a compressed chunk is counted,
    an absent policy is named absent."""
    classes = {item["class"]: item for item in policy["classes"]}
    telemetry = classes["telemetry"]
    compression = store.compression_state()
    jobs = store.policy_jobs()
    chunks = store.chunk_stats()
    actions: list[str] = []
    if not compression["enabled"]:
        actions.append(
            "enable chunk compression on readings (segmentby "
            "device_id, metric / orderby ts DESC)")
    kinds = {job["kind"] for job in jobs}
    if "compression" not in kinds:
        actions.append(f"add compression policy: compress after "
                       f"{telemetry['compress_after']}")
    if "retention" not in kinds:
        actions.append(f"add retention policy: drop after "
                       f"{telemetry['drop_after']}")
    return {
        "mode": "dry",
        "telemetry": {
            "target": telemetry["target"],
            "compression": compression,
            "jobs": jobs,
            "chunks": chunks,
            "actions": actions,
        },
        "log": {
            "policy": classes["log"]["policy"],
            "action": ("never touched — the canonical log is the "
                       "immutable record; log_retention is forever "
                       "(m6's bytes-pin test carries the enforcement)"),
        },
    }


def apply(store: LiveStore, policy: dict) -> dict:
    """Enforce the policy — explicitly, idempotently, and then prove
    it by reading the state back.

    Order matters: compression first (the policy compresses chunks —
    a policy on a table that is not compressed would be a policy on
    nothing), then the two jobs. Re-applying changes nothing: the
    reloptions already say enabled, ``if_not_exists`` leaves the
    existing jobs alone, and the report cites the SAME job ids."""
    report = plan(store, policy)
    classes = {item["class"]: item for item in policy["classes"]}
    telemetry = classes["telemetry"]
    applied: list[str] = []
    if not report["telemetry"]["compression"]["enabled"]:
        applied.append(store.enable_compression())
    added = store.add_retention_policy(telemetry["compress_after"],
                                       telemetry["drop_after"])
    if added["compression_job"] >= 0:
        applied.append(f"compression policy added (job "
                       f"{added['compression_job']})")
    else:
        applied.append("compression policy already in place (unchanged)")
    if added["retention_job"] >= 0:
        applied.append(f"retention policy added (job "
                       f"{added['retention_job']})")
    else:
        applied.append("retention policy already in place (unchanged)")
    # The proof: read the state back — the same queries the dry report
    # ran. A policy that does not show up in the catalog was not
    # applied, however the add call answered.
    after = plan(store, policy)
    report.update({"mode": "applied", "applied": applied,
                   "telemetry": after["telemetry"]})
    return report


# ---------------------------------------------------------------------------
# the CLI — the exit code IS the health (m6's one-shot precedent)
# ---------------------------------------------------------------------------
def _print_report(report: dict, dsn: str, policy_path: Path) -> None:
    mode = report["mode"]
    verb = "APPLYING" if mode == "applied" else "DRY REPORT"
    print(f"m9-retention: {verb} — {dsn_handle(dsn)}", file=sys.stderr)
    print(f"m9-retention: policy: {policy_path}", file=sys.stderr)
    tel = report["telemetry"]
    compression = tel["compression"]
    state = ("enabled" if compression["enabled"] else "OFF")
    print(f"m9-retention: telemetry/{tel['target']} — compression: "
          f"{state}"
          + (f" (segmentby {compression['segmentby']}, orderby "
             f"{compression['orderby']})" if compression["enabled"] else ""),
          file=sys.stderr)
    for job in tel["jobs"]:
        print(f"m9-retention:   job {job['job_id']} ({job['kind']}): "
              f"{json.dumps(job['config'], sort_keys=True)}",
              file=sys.stderr)
    chunks = tel["chunks"]
    print(f"m9-retention:   chunks: {chunks['total']} total, "
          f"{chunks['compressed']} compressed, "
          f"{chunks['uncompressed']} uncompressed", file=sys.stderr)
    if mode == "dry":
        for action in tel["actions"]:
            print(f"m9-retention:   would: {action}", file=sys.stderr)
        if not tel["actions"]:
            print("m9-retention:   nothing to do — policy already in "
                  "place", file=sys.stderr)
    else:
        for line in report["applied"]:
            print(f"m9-retention:   {line}", file=sys.stderr)
    log = report["log"]
    print(f"m9-retention: log — {log['policy']}: {log['action']}",
          file=sys.stderr)
    if mode == "dry":
        print("m9-retention: dry run — nothing changed; re-run with "
              "--apply to enforce", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="m9-retention",
        description="Enforce the retention policy (data) on the store: "
                    "dry report by default, --apply explicit. The "
                    "canonical log is never touched — its class is "
                    "forever.")
    parser.add_argument("--dsn", default=None,
                        help="the PG/Timescale store "
                             f"(default: ${DSN_ENV})")
    parser.add_argument("--policy", default=None,
                        help="the retention policy file (default: "
                             f"${_ENV_KNOB} > {_PACKAGED} > {_REPO})")
    parser.add_argument("--apply", action="store_true",
                        help="ENFORCE the policy (compression + jobs). "
                             "Without this flag the run is a dry "
                             "report — nothing changes.")
    args = parser.parse_args(argv)

    dsn = args.dsn or os.environ.get(DSN_ENV)
    if not dsn:
        print(f"m9-retention: refused: no DSN — pass --dsn or set "
              f"${DSN_ENV}", file=sys.stderr)
        return 1
    try:
        policy_path = _resolve_policy_path(args.policy)
        policy = load_policy(policy_path)
        store = LiveStore(dsn)
        store.require_built()
        report = apply(store, policy) if args.apply else plan(store, policy)
    except (StoreError, RetentionError) as exc:
        print(f"m9-retention: refused: {exc}", file=sys.stderr)
        return 1
    _print_report(report, dsn, policy_path)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
