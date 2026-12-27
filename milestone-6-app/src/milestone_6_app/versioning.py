"""Schema + model versioning (R5 / ROADMAP 5.6).

The seed is m2's ``validateLayout`` freeze badge: when the world the
viewer replays no longer matches what it understands, the badge must
say so — replay must not pretend. Generalized here from one badge to
the whole log discipline:

- **Every event carries its schema tag.** New records are stamped at
  the write seam (``ingest/2`` on the adapter's log, ``canonical/2`` on
  the store's events). The tag is additive metadata: it changes no
  payload, no projector, no reader's verdict.
- **Old logs replay under the new schema.** Legacy records (no tag —
  m1's committed log, every pre-R5 line) classify as ``/1`` and
  migrate by gaining the tag. Migration is provably content-preserving:
  stripping the tag reproduces the original record exactly. The source
  log is never rewritten — migration happens in memory, on the way to
  validation, or not at all.
- **Unknown schema versions are named, never guessed.** A record
  tagged ``canonical/99`` (or with a tag from the wrong dialect) makes
  the replay report STALE-SCHEMA and names the offending lines — the
  generalized freeze badge. Fail-closed, like everything else here.

The registry (``REGISTRY_VERSION``, MAJOR = breaking model change) is
the model's version key; the schema tag is the record's. A replay
report cites both — an event validated against a model is only as
trustworthy as the schema it arrived in.

CLI:  m6-versioning replay <log> [--dialect auto|canonical|ingest] [--json]
      m6-versioning vocabulary
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import registry

TAG_FIELD = "schema"

# Dialects: the two log kinds this repo writes, told apart by the
# event-id counter that owns them (EV- = canonical store, ING- =
# ingest pipeline). The prefix is a structural fact, not a heuristic.
CANONICAL = "canonical"
INGEST = "ingest"
_DIALECT_PREFIX = {"EV-": CANONICAL, "ING-": INGEST}

# The vocabulary. "/1" is the untagged era — m1's committed log and
# every pre-R5 line. "/2" adds the tag; nothing else moved. Bump the
# major (and add a migration) when the record contract itself changes.
VOCABULARY = {
    CANONICAL: {"legacy": "canonical/1", "current": "canonical/2"},
    INGEST: {"legacy": "ingest/1", "current": "ingest/2"},
}

# The tags the write seams stamp (adapter: ingest; store: canonical).
CANONICAL_TAG = VOCABULARY[CANONICAL]["current"]
INGEST_TAG = VOCABULARY[INGEST]["current"]

VERDICT_REPLAYABLE = "REPLAYABLE"
VERDICT_STALE = "STALE-SCHEMA"
VERDICT_INVALID = "INVALID"


class VersioningError(RuntimeError):
    """A versioning operation refused — loudly, with the record named.
    A silent schema guess is how old logs turn into new lies."""


# ---------------------------------------------------------------------------
# classify / migrate
# ---------------------------------------------------------------------------
def dialect_of(record: dict) -> str | None:
    """The dialect an event-id counter belongs to, or None for a record
    this repo cannot place (an explicit dialect is required then)."""
    event_id = str(record.get("event_id", ""))
    for prefix, dialect in _DIALECT_PREFIX.items():
        if event_id.startswith(prefix):
            return dialect
    return None


def classify(record: dict, dialect: str) -> str:
    """The schema tag a record carries: its current tag, its legacy tag,
    or the exact tag it claims if that tag is not in the vocabulary
    (the caller reports it; nothing here guesses)."""
    tag = record.get(TAG_FIELD)
    if tag is None:
        return VOCABULARY[dialect]["legacy"]
    return str(tag)


def is_known(tag: str, dialect: str) -> bool:
    return tag in set(VOCABULARY[dialect].values())


def migrate(record: dict, dialect: str) -> dict:
    """The record under the current schema — a NEW dict, tag added.

    Legacy records gain the tag; current records pass through; a
    record from an unknown version or the wrong dialect is refused.
    The input is never mutated, and ``strip_tag(migrate(r)) == r`` for
    every legacy record: migration moves no content."""
    tag = classify(record, dialect)
    if tag == VOCABULARY[dialect]["current"]:
        return dict(record)
    if tag != VOCABULARY[dialect]["legacy"]:
        raise VersioningError(
            f"{record.get('event_id', '?')}: schema tag {tag!r} is not in "
            f"the {dialect} vocabulary {sorted(set(VOCABULARY[dialect].values()))} "
            "— refusing to migrate an unknown version")
    out = dict(record)
    out[TAG_FIELD] = VOCABULARY[dialect]["current"]
    return out


def strip_tag(record: dict) -> dict:
    """The record as it was before tagging — the content-preservation
    proof's other half."""
    return {k: v for k, v in record.items() if k != TAG_FIELD}


# ---------------------------------------------------------------------------
# replay: old logs under the new schema
# ---------------------------------------------------------------------------
def replay_log(path: str | Path, dialect: str = "auto") -> dict:
    """Replay a committed log under the current schema.

    Per record: classify → migrate (in memory; the file is never
    touched) → validate against the declared model. Torn tails are
    excluded exactly as every reader in this repo excludes them (the
    ported ``iter_jsonl`` discipline). The report is the generalized
    freeze badge: counts per schema version, what migrated, what the
    registry says, and a verdict — STALE-SCHEMA when any record claims
    a version outside the vocabulary, INVALID when the model rejects
    payloads, REPLAYABLE otherwise.
    """
    path = Path(path)
    if not path.exists():
        raise VersioningError(f"{path}: no such log — nothing to replay")
    if dialect not in ("auto", CANONICAL, INGEST):
        raise VersioningError(
            f"dialect {dialect!r} is not one of auto/{CANONICAL}/{INGEST}")

    # Ported module; import kept local so versioning stays importable
    # from the write seams (store imports this module for its tags —
    # registry's precedent, one reason cycle).
    from .store import iter_jsonl

    report: dict = {
        "path": str(path),
        "registry_version": registry.REGISTRY_VERSION,
        "dialect": dialect,
        "events": 0,
        "by_schema": {},
        "migrated": 0,
        "already_current": 0,
        "unplaced": [],       # records auto cannot place (explicit dialect needed)
        "stale": [],          # records claiming an out-of-vocabulary tag
        "violations": [],     # registry rejections of migrated records
        "verdict": VERDICT_REPLAYABLE,
    }
    for line_number, record in iter_jsonl(path):
        report["events"] += 1
        rec_dialect = dialect if dialect != "auto" else dialect_of(record)
        if rec_dialect is None:
            report["unplaced"].append(line_number)
            report["verdict"] = VERDICT_INVALID
            continue
        tag = classify(record, rec_dialect)
        report["by_schema"][tag] = report["by_schema"].get(tag, 0) + 1
        if not is_known(tag, rec_dialect):
            report["stale"].append({"line": line_number,
                                    "event_id": record.get("event_id"),
                                    "schema": tag})
            report["verdict"] = VERDICT_STALE
            continue
        migrated = migrate(record, rec_dialect)
        if tag == VOCABULARY[rec_dialect]["legacy"]:
            report["migrated"] += 1
        else:
            report["already_current"] += 1
        for problem in registry.validate_record(migrated):
            report["violations"].append(f"line {line_number}: {problem}")
    if report["violations"] and report["verdict"] == VERDICT_REPLAYABLE:
        report["verdict"] = VERDICT_INVALID
    return report


def vocabulary() -> dict:
    """The tag vocabulary + the model version, as data (gate evidence)."""
    return {
        "registry_version": registry.REGISTRY_VERSION,
        "tag_field": TAG_FIELD,
        "dialects": {d: dict(v) for d, v in VOCABULARY.items()},
        "bump_policy": "MAJOR = breaking record contract (add a migration); "
                       "minor/patch = additive fields only",
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _print_report(report: dict, as_json: bool) -> None:
    if as_json:
        print(json.dumps(report, indent=2, sort_keys=True))
        return
    print(f"replay: {report['path']}")
    print(f"  registry:      {report['registry_version']}")
    print(f"  events:        {report['events']}")
    for tag, count in sorted(report["by_schema"].items()):
        print(f"  schema {tag}: {count}")
    print(f"  migrated:      {report['migrated']} "
          f"(already current: {report['already_current']})")
    if report["unplaced"]:
        print(f"  unplaced:      lines {report['unplaced']} — no known "
              "event-id dialect; pass --dialect explicitly or the log is "
              "not this repo's")
    if report["stale"]:
        print(f"  stale schema:  {len(report['stale'])} record(s) claim a "
              "version outside the vocabulary:")
        for s in report["stale"][:5]:
            print(f"    line {s['line']} {s['event_id']}: {s['schema']!r}")
    if report["violations"]:
        print(f"  violations:    {len(report['violations'])}:")
        for v in report["violations"][:5]:
            print(f"    {v}")
    print(f"  verdict:       {report['verdict']}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="m6-versioning",
        description="schema + model versioning (ROADMAP 5.6): every event "
                    "carries its schema tag; old logs replay under the new "
                    "schema; unknown versions are named, never guessed")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("replay", help="replay a committed log under the "
                                      "current schema")
    r.add_argument("path", help="the log (jsonl) to replay")
    r.add_argument("--dialect", default="auto",
                   choices=["auto", CANONICAL, INGEST],
                   help="auto = per-record event-id dialect (EV-/ING-)")
    r.add_argument("--json", action="store_true", help="machine-readable report")

    sub.add_parser("vocabulary", help="the tag vocabulary + model version")

    args = ap.parse_args(argv)
    try:
        if args.cmd == "replay":
            report = replay_log(args.path, dialect=args.dialect)
            _print_report(report, as_json=args.json)
            return 0 if report["verdict"] == VERDICT_REPLAYABLE else 1
        print(json.dumps(vocabulary(), indent=2, sort_keys=True))
        return 0
    except VersioningError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())