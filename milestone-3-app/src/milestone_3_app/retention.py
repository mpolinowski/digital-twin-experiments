"""Per-event-class retention policy + snapshot/replay rehearsal (ROADMAP 2.5).

The design in one paragraph: **the canonical log is retained forever and is
never compacted in place.** Compaction writes a *new* snapshot file — the
projection state folded at a committed boundary — and recovery is replay:
restore the snapshot, apply the log tail after the boundary, and the state
must come out identical to a full replay. The log stays the truth; the
snapshot is a checkpoint of the same deterministic projection, never a
second source. Enforcement (cadence, blob expiry, drills) lands in
milestone-6-app 5.5; this leg designs the policy, fixes the snapshot
boundary semantics, and rehearses the recovery on real logs.

Per-event-class policy
----------------------
Every declared registry class carries a ``ClassPolicy`` (fail-closed: an
undeclared class has no policy, and asking for one raises). The fields
that matter:

- ``tier`` — ``ledger`` (business facts; every line is evidence),
  ``telemetry`` (high-volume observations), ``lifecycle`` (source
  birth/death/gap declarations).
- ``state`` — ``projected`` (the class has a projector; its effect lives in
  the SQL projection and folds into snapshots losslessly) or ``log-only``
  (no projection; the state lives in read-side pure-function docs, so
  recovery is a full re-read and there is nothing to fold). The six
  ingestion-lifecycle classes live in the ingest stream (``ING-`` ids,
  adapter-written), not the canonical entity log — the policy covers the
  declared vocabulary; snapshots cover the entity log.
- ``log_retention`` — ``forever`` for every class, a universal invariant,
  not a per-class choice. Append-only means retention never prunes lines;
  in an append-only world the only storage retention can reclaim is
  payload-adjacent blobs (see below).
- ``blob_retain_s`` — for ``snapshot_captured`` only: the camera JPEGs a
  record cites. Design: 30 days hot for operational runs; committed
  evidence runs pin their blobs in the repo and are never expired. Expiry
  (m6) is recorded, never silent, and a citation degrades to "blob
  expired" — it never becomes a broken citation.

Snapshot boundary semantics
---------------------------
- A snapshot covers a **committed prefix** of the canonical log, ending at
  a boundary record (default: the last committed record). The manifest
  cites the derivation: boundary event id/seq, covered line count, covered
  byte count, sha256 of the covered prefix, the registry + retention
  versions, and the findings sidecar's state at snapshot time.
- The snapshot carries **data only** (INSERTs, in FK-safe table order):
  the schema is the store's own contract and Store applies it on restore.
  A full ``iterdump`` would collide with it — and a snapshot that embeds
  the schema invites the drift the version checks exist to catch. The
  manifest pins the registry version; a mismatch refuses loudly.
- Snapshots are **new files only** — taking one at an existing boundary is
  refused, never overwritten (the physical log is likewise never touched;
  a test pins the log's bytes before/after).
- Recovery **refuses** loudly rather than guessing: prefix hash mismatch
  or a missing boundary means the log was altered or truncated below the
  snapshot — the snapshot is an optimization, so the fallback is a full
  replay from the log, which always works. Version mismatches (retention
  format, registry MAJOR) refuse the same way; milestone-6's schema
  versioning (5.6) is the seam that will relax this with migrations.
- Torn tails do not break recovery: the store's established quarantine
  discipline applies, so a crash remnant after the boundary loses only the
  uncommitted debris.
"""
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import shutil
import sqlite3
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import registry
from .store import PROJECTORS, Store, iter_jsonl

# --- policy constants ---------------------------------------------------------
RETENTION_VERSION = "1.0.0"
# Bump policy: MAJOR = snapshot format or boundary semantics change (old
# manifests refuse), MINOR = new event class or tier, PATCH = doc/class fix.

SNAPSHOT_FORMAT = "milestone-3-retention-snapshot/1"

LOG_RETENTION = "forever"          # universal invariant, never per-class

TIER_LEDGER = "ledger"             # business facts: every line is evidence
TIER_TELEMETRY = "telemetry"       # high-volume observations
TIER_LIFECYCLE = "lifecycle"       # source birth/death/gap declarations

STATE_PROJECTED = "projected"      # has a projector; folds into snapshots
STATE_LOG_ONLY = "log-only"        # state lives in read-side pure docs

# Camera blobs (snapshot_captured): 30 days hot for operational runs.
# Committed evidence runs pin their blobs in the repo — the policy applies
# to operational accumulation, never to committed evidence. Expiry is
# recorded (m6 enforces); citations degrade to "expired", never "broken".
BLOB_RETAIN_S = 30 * 24 * 3600

# Every projected table, for the state fingerprint and the data dump. The
# order is FK-topological (schema.sql: purchases -> deliveries -> entities
# -> their children) and foreign_keys is ON — inserts must land parents
# first. Same list L1's A/B replay comparison fingerprints: the projection
# is compared in full, every table.
STATE_TABLES = (
    "orders", "purchase_orders", "invoices", "deliveries", "entities",
    "inspections", "counts", "disposals", "escalations", "telemetry",
    "emergency_stock", "emergency_movements", "payments", "findings", "meta",
)


class RetentionError(RuntimeError):
    """A retention operation refused — with the reason and the fallback."""


@dataclass(frozen=True)
class ClassPolicy:
    """What retention promises for one declared event class."""

    event_class: str
    tier: str                      # TIER_LEDGER | TIER_TELEMETRY | TIER_LIFECYCLE
    state: str                     # STATE_PROJECTED | STATE_LOG_ONLY
    log_retention: str             # always LOG_RETENTION ("forever")
    blob_retain_s: int | None      # payload-adjacent blobs (snapshot_captured)


def _p(cls: str, tier: str, state: str,
       blob: int | None = None) -> ClassPolicy:
    return ClassPolicy(event_class=cls, tier=tier, state=state,
                       log_retention=LOG_RETENTION, blob_retain_s=blob)


# The policy for every declared registry class. Ledger = business facts the
# plant is judged on (orders through cycle closure); telemetry = readings
# and observations; lifecycle = source-state declarations. The projected/
# log-only split is checked against the store's projector table at load —
# the policy declares, the consistency report enforces.
_LEDGER = (
    "order_placed", "po_placed", "invoice_issued", "delivery_arrived",
    "delivery_verified", "ocr_completed", "three_way_match",
    "payment_settled", "order_shipped", "entity_created",
    "entity_step_passed", "entity_packed", "entity_rejected",
    "entity_disposed", "entity_reinstated", "inspection_recorded",
    "count_checked", "escalation_opened", "escalation_resolved",
    "disposal_recorded", "finding_reported", "finding_resolved",
    "emergency_stock_set", "emergency_draw", "emergency_return",
    "emergency_reorder_in", "cycle_closed",
)
_TELEMETRY = ("telemetry_read", "heartbeat", "detection_observed",
              "snapshot_captured")
_LIFECYCLE = ("source_online", "source_offline", "source_gap")

POLICIES: dict[str, ClassPolicy] = {
    p.event_class: p
    for p in (
        *(_p(c, TIER_LEDGER, STATE_PROJECTED) for c in _LEDGER),
        _p("telemetry_read", TIER_TELEMETRY, STATE_PROJECTED),
        _p("heartbeat", TIER_TELEMETRY, STATE_LOG_ONLY),
        _p("detection_observed", TIER_TELEMETRY, STATE_LOG_ONLY),
        _p("snapshot_captured", TIER_TELEMETRY, STATE_LOG_ONLY,
           blob=BLOB_RETAIN_S),
        *(_p(c, TIER_LIFECYCLE, STATE_LOG_ONLY) for c in _LIFECYCLE),
    )
}


def policy_for(event_class: str) -> ClassPolicy:
    """The policy for one class — fail-closed on undeclared classes."""
    policy = POLICIES.get(event_class)
    if policy is None:
        raise RetentionError(
            f"no retention policy for event class {event_class!r} — the "
            "registry declares the vocabulary; a class without a policy "
            "must not silently get a default")
    return policy


def consistency_report() -> dict:
    """Policy vs registry vs store — the three must not drift apart."""
    problems: list[str] = []
    declared = set(registry.CLASSES)
    covered = set(POLICIES)
    for missing in sorted(declared - covered):
        problems.append(f"registry class {missing!r} has no policy")
    for extra in sorted(covered - declared):
        problems.append(f"policy for undeclared class {extra!r}")
    for cls, policy in POLICIES.items():
        if policy.log_retention != LOG_RETENTION:
            problems.append(f"{cls}: log_retention is not "
                            f"{LOG_RETENTION!r} — append-only is invariant")
        projected = cls in PROJECTORS
        if projected and policy.state != STATE_PROJECTED:
            problems.append(f"{cls}: has a projector but policy says "
                            f"{policy.state!r}")
        if not projected and policy.state != STATE_LOG_ONLY:
            problems.append(f"{cls}: no projector but policy says "
                            f"{policy.state!r}")
        if policy.blob_retain_s is not None and cls != "snapshot_captured":
            problems.append(f"{cls}: blob retention on a class with no blobs")
        if cls == "snapshot_captured" and not policy.blob_retain_s:
            problems.append("snapshot_captured: missing blob retention")
    return {
        "consistent": not problems,
        "registry_version": registry.REGISTRY_VERSION,
        "retention_version": RETENTION_VERSION,
        "problems": problems,
    }


def policy_table() -> dict:
    """The full policy as JSON-serializable data (gate evidence + doc)."""
    report = consistency_report()
    if not report["consistent"]:
        raise RetentionError("policy/registry/store drift: "
                             + "; ".join(report["problems"]))
    tiers: dict[str, int] = {}
    for policy in POLICIES.values():
        tiers[policy.tier] = tiers.get(policy.tier, 0) + 1
    return {
        "retention_version": RETENTION_VERSION,
        "registry_version": registry.REGISTRY_VERSION,
        "snapshot_format": SNAPSHOT_FORMAT,
        "log_retention": LOG_RETENTION,
        "blob_retain_s": BLOB_RETAIN_S,
        "tiers": dict(sorted(tiers.items())),
        "classes": [
            dataclasses.asdict(POLICIES[name])
            for name in sorted(POLICIES)
        ],
    }


# --- log scanning (mirrors iter_jsonl discipline, but byte-exact) --------------
def _scan_committed(data: bytes, where: str = "<log>") -> list[tuple[int, dict]]:
    """Committed records as (byte offset after line, record).

    Same torn-tail discipline as ``iter_jsonl``: a partial LAST line is
    crash debris (excluded, announced); corruption anywhere else raises —
    boundary recovery must classify every committed record, so a mid-file
    dud is a real problem, not debris.
    """
    records: list[tuple[int, dict]] = []
    pos = 0
    last_line = False
    while pos < len(data):
        nl = data.find(b"\n", pos)
        end = len(data) if nl < 0 else nl + 1
        raw = data[pos:end]
        pos = end
        last_line = nl < 0
        stripped = raw.strip()
        if not stripped:
            continue
        try:
            record = json.loads(stripped)
        except json.JSONDecodeError:
            if last_line:
                print(f"warning: {where}: torn last line excluded "
                      "(never committed — mid-write flush)", file=sys.stderr)
                break
            raise ValueError(f"{where}: corrupt line at byte {pos}: "
                             f"{stripped[:80]!r}")
        if not isinstance(record, dict):
            raise ValueError(f"{where}: record at byte {pos} is not a "
                             "JSON object — cannot classify for retention")
        records.append((end, record))
    return records


def _record_seq(record: dict, where: str) -> int:
    try:
        return int(str(record["event_id"]).split("-")[1])
    except (KeyError, IndexError, ValueError) as exc:
        raise RetentionError(
            f"{where}: event_id {record.get('event_id')!r} is not a "
            "canonical EV-nnnnnn id — boundary recovery must classify "
            "every record") from exc


def _find_boundary(events_path: Path,
                   boundary_seq: int | None) -> tuple[dict, int, int, int, bytes]:
    """Locate the boundary record.

    Returns (record, seq, covered_lines, covered_bytes, prefix). ``prefix``
    is the log bytes up to and including the boundary line — exactly what
    the snapshot covers.
    """
    data = events_path.read_bytes()
    records = _scan_committed(data, str(events_path))
    if not records:
        raise RetentionError(f"{events_path}: no committed records — "
                             "nothing to snapshot")
    if boundary_seq is None:
        boundary_seq = max(_record_seq(r, str(events_path)) for _, r in records)
    for offset, record in records:
        if _record_seq(record, str(events_path)) == boundary_seq:
            covered_lines = sum(
                1 for _, r in records
                if _record_seq(r, str(events_path)) <= boundary_seq)
            return record, boundary_seq, covered_lines, offset, data[:offset]
    raise RetentionError(
        f"{events_path}: boundary EV-{boundary_seq:06d} is not a committed "
        "record — a snapshot boundary must end at a committed log line")


# --- snapshot: a new file, citing its derivation -------------------------------
def default_snapshot_dir(events_path: str | Path) -> Path:
    # run/snapshots/ belongs to the ingest stream's camera blobs (L2);
    # entity snapshots get their own declared directory.
    return Path(events_path).parent / "entity-snapshots"


def _sql_literal(value) -> str:
    """One SQL value, escaped. The dump is data-only; the schema is the
    store's own contract (applied on restore), so no CREATE ever ships."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):          # before int: bool IS an int
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, (bytes, bytearray)):
        return "x'" + bytes(value).hex() + "'"
    return "'" + str(value).replace("'", "''") + "'"


def _dump_data(conn: sqlite3.Connection) -> str:
    """Every projection row as INSERTs, in FK-safe table order."""
    stmts: list[str] = []
    for table in STATE_TABLES:
        cols = [r["name"] for r in
                conn.execute(f"PRAGMA table_info({table})")]
        col_list = ", ".join(cols)
        for row in conn.execute(f"SELECT * FROM {table}"):
            vals = ", ".join(_sql_literal(v) for v in row)
            stmts.append(f"INSERT INTO {table} ({col_list}) VALUES ({vals});")
    return "\n".join(stmts)


def take_snapshot(events_path: str | Path, out_dir: str | Path | None = None,
                  boundary_seq: int | None = None) -> dict:
    """Fold the projection at a committed boundary into a NEW snapshot file.

    The canonical log is never touched (a test pins its bytes); an existing
    snapshot at the same boundary is refused, never overwritten. Returns the
    manifest (with ``path``).
    """
    events_path = Path(events_path)
    record, seq, covered_lines, covered_bytes, prefix = _find_boundary(
        events_path, boundary_seq)
    digest = hashlib.sha256(prefix).hexdigest()
    out_dir = Path(out_dir) if out_dir else default_snapshot_dir(events_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    name = f"SNAP-{seq:06d}-{digest[:8]}.json"
    path = out_dir / name
    if path.exists():
        raise RetentionError(
            f"{path}: a snapshot for this boundary already exists — "
            "compaction writes new snapshots, never rewrites them")

    # Fold at the boundary: replay the committed prefix into a scratch
    # store (the real Store path — same projectors, same torn-tail
    # discipline, same findings sync), then dump the rows. The sidecar is
    # copied in so the boundary state includes the sidecar rows that stood
    # at snapshot time.
    sidecar = events_path.parent / "findings.jsonl"
    with tempfile.TemporaryDirectory() as td:
        tmp_log = Path(td) / "events.jsonl"
        tmp_log.write_bytes(prefix)
        if sidecar.exists():
            shutil.copy2(sidecar, Path(td) / "findings.jsonl")
        scratch = Store(Path(td) / "plant.db", tmp_log)
        scratch.replay()
        dump = _dump_data(scratch.conn)
        scratch.close()

    manifest = {
        "format": SNAPSHOT_FORMAT,
        "retention_version": RETENTION_VERSION,
        "registry_version": registry.REGISTRY_VERSION,
        "boundary_event_id": record["event_id"],
        "boundary_seq": seq,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source_log": events_path.name,
        "covered_lines": covered_lines,
        "covered_bytes": covered_bytes,
        "covered_prefix_sha256": digest,
        "findings_sidecar": (
            {"present": True,
             "sha256": hashlib.sha256(sidecar.read_bytes()).hexdigest()}
            if sidecar.exists() else None),
    }
    path.write_text(json.dumps({**manifest, "data_dump": dump},
                               indent=None, sort_keys=True))
    return {"path": str(path), **manifest}


def load_snapshot(path: str | Path) -> tuple[dict, str]:
    """(manifest, data_dump) — format and version gate, fail-closed."""
    path = Path(path)
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise RetentionError(f"{path}: unreadable snapshot — {exc}") from exc
    if data.get("format") != SNAPSHOT_FORMAT:
        raise RetentionError(
            f"{path}: unknown snapshot format {data.get('format')!r} — "
            f"expected {SNAPSHOT_FORMAT!r}; rebuild from the full log")
    major = str(data.get("retention_version", "")).split(".")[0]
    if major != RETENTION_VERSION.split(".")[0]:
        raise RetentionError(
            f"{path}: snapshot retention major {major} != {RETENTION_VERSION}"
            " — semantics changed; rebuild from the full log")
    if data.get("registry_version") != registry.REGISTRY_VERSION:
        raise RetentionError(
            f"{path}: snapshot built against registry "
            f"{data.get('registry_version')}, current is "
            f"{registry.REGISTRY_VERSION} — the model moved under the "
            "snapshot; rebuild from the full log (milestone-6 5.6 is the "
            "migration seam that will relax this)")
    dump = data.get("data_dump")
    if not isinstance(dump, str):
        raise RetentionError(f"{path}: snapshot carries no data dump")
    manifest = {k: v for k, v in data.items() if k != "data_dump"}
    return manifest, dump


def validate_against_log(manifest: dict, events_path: str | Path) -> None:
    """The snapshot's derivation must still hold in the live log.

    Refuses when the log was truncated below the boundary or altered
    anywhere in the covered prefix — the snapshot is an optimization, so
    the loud refusal names the fallback: full replay from the log.
    """
    events_path = Path(events_path)
    data = events_path.read_bytes()
    covered = manifest["covered_bytes"]
    if len(data) < covered:
        raise RetentionError(
            f"{events_path}: log truncated ({len(data)} bytes) below the "
            f"snapshot boundary ({covered} bytes covered) — refusing; "
            "rebuild from the full log")
    prefix = data[:covered]
    digest = hashlib.sha256(prefix).hexdigest()
    if digest != manifest["covered_prefix_sha256"]:
        raise RetentionError(
            f"{events_path}: covered prefix hash mismatch "
            f"({digest[:16]}... != {manifest['covered_prefix_sha256'][:16]}"
            "...) — the log below the snapshot boundary was altered; "
            "refusing; rebuild from the full log")
    records = _scan_committed(prefix, str(events_path))
    if not records:
        raise RetentionError("snapshot prefix holds no committed records")
    last_record = records[-1][1]
    if last_record.get("event_id") != manifest["boundary_event_id"]:
        raise RetentionError(
            f"{events_path}: boundary record mismatch — expected "
            f"{manifest['boundary_event_id']}, prefix ends at "
            f"{last_record.get('event_id')!r}; refusing")


# --- recovery = replay ----------------------------------------------------------
def _replay_tail(conn: sqlite3.Connection, events_path: Path,
                 after_seq: int) -> int:
    """Apply every committed record above ``after_seq``; return the horizon.

    Same discipline as ``Store.replay`` (unknown type = loud refusal,
    poisoned record = named refusal), plus one stricter rule: every record
    must carry a canonical EV id, because boundary recovery has to
    classify each one as tail or non-tail.
    """
    horizon = after_seq
    for line_no, record in iter_jsonl(events_path):
        if not isinstance(record, dict):
            raise RetentionError(
                f"{events_path}: line {line_no} is not a JSON object — "
                "cannot rebuild the projection")
        seq = _record_seq(record, str(events_path))
        if seq <= after_seq:
            continue
        event_id = record["event_id"]
        event_type = record.get("type")
        projector = PROJECTORS.get(event_type)
        if projector is None:
            raise RetentionError(
                f"{events_path}: {event_id} ({event_type!r}) has "
                "no projector — cannot rebuild the projection")
        try:
            projector(conn, record.get("payload", {}), event_id)
        except sqlite3.IntegrityError as exc:
            raise RetentionError(
                f"{events_path}: {event_id} ({event_type}) cannot be "
                f"projected onto the recovered state — {exc}. The log "
                "carries an event the projection refuses; this is a "
                "poisoned log, and the fix is upstream of recovery."
            ) from exc
        horizon = max(horizon, seq)
    return horizon


def recover(snapshot_path: str | Path, events_path: str | Path,
            db_path: str | Path) -> Store:
    """Restore a snapshot and replay the log tail on top of it.

    The result must be state-identical to a full replay (the rehearsal
    proves it on real logs). The database must be fresh — recovery builds
    a new projection, it never patches an existing one.
    """
    manifest, dump = load_snapshot(snapshot_path)
    events_path = Path(events_path)
    validate_against_log(manifest, events_path)
    db_path = Path(db_path)
    if db_path.exists():
        raise RetentionError(
            f"{db_path}: refusing to recover into an existing database — "
            "recovery builds a fresh projection from snapshot + tail")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    # Store's own open applies the schema and reconciles against an empty
    # database (no horizon yet — nothing to diverge from); the dump then
    # lands the folded state, and the tail lands on top.
    store = Store(db_path, events_path)
    store.conn.executescript(dump)
    horizon = _replay_tail(store.conn, events_path, manifest["boundary_seq"])
    store._set_horizon(horizon)
    store.conn.commit()
    # The findings sidecar is part of the store of record's shape — mirror
    # it through the store's own path, exactly like Store.replay does
    # (ON CONFLICT keeps log-resolved findings resolved).
    store.sync_findings()
    return store


def state_fingerprint(conn: sqlite3.Connection) -> dict[str, list[str]]:
    """Every table as a canonical, order-insensitive row list.

    Rows are serialized per table and sorted, so two databases match iff
    they hold the same rows (duplicates included) — "identical state"
    means the same facts, not the same physical order.
    """
    fingerprint: dict[str, list[str]] = {}
    for table in STATE_TABLES:
        rows = [json.dumps(list(row), default=str)
                for row in conn.execute(f"SELECT * FROM {table}")]
        fingerprint[table] = sorted(rows)
    return fingerprint


def recovery_report(snapshot_path: str | Path,
                    events_path: str | Path) -> dict:
    """Rehearse: full replay vs snapshot+tail recovery, compared in full."""
    snapshot_path, events_path = Path(snapshot_path), Path(events_path)
    manifest, _ = load_snapshot(snapshot_path)
    validate_against_log(manifest, events_path)
    data = events_path.read_bytes()
    tail_events = sum(
        1 for _, r in _scan_committed(data, str(events_path))
        if _record_seq(r, str(events_path)) > manifest["boundary_seq"])
    with tempfile.TemporaryDirectory() as td:
        full = Store(Path(td) / "full.db", events_path)
        full.replay()
        recovered = recover(snapshot_path, events_path, Path(td) / "rec.db")
        fp_full = state_fingerprint(full.conn)
        fp_rec = state_fingerprint(recovered.conn)
        identical = fp_full == fp_rec
        rows = {t: len(v) for t, v in fp_full.items()}
        report = {
            "identical": identical,
            "boundary_event_id": manifest["boundary_event_id"],
            "boundary_seq": manifest["boundary_seq"],
            "tail_events_replayed": tail_events,
            "tables": len(STATE_TABLES),
            "rows_per_table": rows,
            "total_rows": sum(rows.values()),
            "registry_version": manifest["registry_version"],
            "retention_version": manifest["retention_version"],
        }
        full.close()
        recovered.close()
    return report


# --- CLI -------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="m3-retention",
        description="Per-event-class retention policy; snapshot/replay "
                    "rehearsal (ROADMAP 2.5 — enforcement lands in "
                    "milestone-6-app 5.5).")
    sub = parser.add_subparsers(dest="command", required=True)

    p_policy = sub.add_parser("policy", help="print the policy table")
    p_policy.add_argument("--check", action="store_true",
                          help="only run the policy/registry/store "
                               "consistency check (exit 1 on drift)")

    p_snap = sub.add_parser("snapshot", help="fold the projection at a "
                                             "committed boundary into a new "
                                             "snapshot file")
    p_snap.add_argument("--events", required=True, help="canonical log")
    p_snap.add_argument("--boundary-seq", type=int, default=None,
                        help="boundary event number (default: last committed)")
    p_snap.add_argument("--out-dir", default=None,
                        help="default: <events dir>/entity-snapshots")

    p_reh = sub.add_parser("rehearse", help="recover from a snapshot and "
                                            "compare against full replay")
    p_reh.add_argument("--events", required=True)
    p_reh.add_argument("--snapshot", required=True)

    args = parser.parse_args(argv)

    if args.command == "policy":
        # One mode, one JSON document — two documents back-to-back are
        # hostile to piping. The table's own construction is the consistency
        # proof: policy_table() raises on drift (exit 1, reason on stderr);
        # --check is the report-only mode for quick gate checks.
        try:
            if args.check:
                report = consistency_report()
                print(json.dumps(report, indent=2, sort_keys=True))
                return 0 if report["consistent"] else 1
            print(json.dumps(policy_table(), indent=2, sort_keys=True))
        except RetentionError as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return 1
        return 0

    if args.command == "snapshot":
        try:
            manifest = take_snapshot(args.events, out_dir=args.out_dir,
                                     boundary_seq=args.boundary_seq)
        except RetentionError as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(manifest, indent=2, sort_keys=True))
        return 0

    # rehearse
    try:
        report = recovery_report(args.snapshot, args.events)
    except RetentionError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["identical"] else 1


__all__ = [
    "RETENTION_VERSION", "SNAPSHOT_FORMAT", "LOG_RETENTION", "BLOB_RETAIN_S",
    "TIER_LEDGER", "TIER_TELEMETRY", "TIER_LIFECYCLE",
    "STATE_PROJECTED", "STATE_LOG_ONLY", "STATE_TABLES",
    "ClassPolicy", "POLICIES", "RetentionError",
    "policy_for", "policy_table", "consistency_report",
    "take_snapshot", "load_snapshot", "validate_against_log",
    "recover", "state_fingerprint", "recovery_report", "default_snapshot_dir",
    "main",
]