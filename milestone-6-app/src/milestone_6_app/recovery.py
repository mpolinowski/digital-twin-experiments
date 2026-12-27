"""Backup / recovery / retention enforcement (R4 / ROADMAP 5.5).

The design is m3's L5 retention, enforced on the twin's ingest-side
artifacts — the working set the health doc actually reads:

- ``ingest.jsonl`` — the append-only ingestion log (the truth),
- ``snapshots/``   — payload-adjacent camera blobs the log cites.

Three enforcement pieces, one invariant each:

1. **Snapshot cadence** (5.5): snapshots cover a *committed prefix* of
   the log and are NEW files only — an existing boundary is refused,
   never overwritten. The canonical log is never rewritten in place by
   any operation here (a test pins its bytes). Cadence is line-count
   driven — deterministic, testable; wall-clock cadence is a production
   seam, deliberately not faked here.
2. **Replay drill** (the exit test): snapshot → simulated disk loss →
   restore → clean replay → the health doc shows recovery. Every phase
   cites its evidence (shas, line counts, doc states); a phase that
   fails names itself — the report collects failures, it does not hide
   them behind the first one.
3. **Retention enforcement** (m3's L5 policy): ``log_retention`` is
   ``forever`` for every class — retention never prunes log lines. The
   only storage it may reclaim is payload-adjacent blobs (camera JPEGs,
   30 days hot). Expiry is **recorded, never silent** (append-only
   retention ledger), and a citation degrades to "blob expired" — it
   never becomes a broken citation. Applying is explicit (``apply``);
   the default run is a dry report.

Recovery refuses loudly rather than guessing: a snapshot whose
derivation no longer holds (log altered or truncated below the
boundary) names the fallback — full replay from the log, which always
works. A torn tail never breaks anything: the snapshot covers the
committed prefix only, and the pipeline's WAL truncation (R3) owns the
tail on resume.

CLI:  m6-recovery drill [--run-dir ...] [--backup-dir ...]
      m6-recovery snapshot --run-dir ... --backup-dir [--every N] [--force]
      m6-recovery retention --run-dir ... [--now EPOCH] [--apply]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import health, registry
from .adapter import IngestPipeline

RETENTION_VERSION = "1.0.0"  # m6 enforcement format; m3's 1.0.0 is the design
SNAPSHOT_FORMAT = "milestone-6-recovery-snapshot/1"
BLOB_RETAIN_S = 30 * 24 * 3600        # m3 L5: camera JPEGs, 30 days hot
DEFAULT_SNAPSHOT_EVERY = 50           # committed lines between snapshots
LEDGER_NAME = "retention.jsonl"       # expiry is recorded, never silent
LOG_NAME = "ingest.jsonl"             # same name the pipeline writes

_DRILL_ORIGIN = datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp()


class RecoveryError(RuntimeError):
    """A recovery/retention operation refused. Loudly, with the reason
    and the fallback named — a silent recovery is not a recovery."""


def _epoch(at: str | None) -> float | None:
    if not at:
        return None
    try:
        return datetime.fromisoformat(at).timestamp()
    except ValueError:
        return None


def _now_stamp(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat(
        timespec="seconds")


# ---------------------------------------------------------------------------
# committed-prefix scan: the snapshot covers committed lines only
# ---------------------------------------------------------------------------
def _scan_committed(data: bytes, where: str) -> list[tuple[int, dict, int]]:
    """(line_number, record, end_offset) for every COMMITTED line.

    A torn last line (no trailing newline) is uncommitted — it is
    excluded, exactly as every reader in this repo excludes it. A
    corrupt line in the middle is a dirty log: refuse to snapshot over
    it (the snapshot would certify corruption as committed)."""
    lines = data.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()  # trailing newline — end of file, not a record
    out: list[tuple[int, dict, int]] = []
    offset = 0
    for i, line in enumerate(lines):
        end = offset + len(line) + 1  # the line + its newline
        try:
            out.append((i + 1, json.loads(line), end))
        except json.JSONDecodeError:
            if i == len(lines) - 1 and not data.endswith(b"\n"):
                break  # torn tail — uncommitted, excluded
            raise RecoveryError(
                f"{where}: line {i + 1} is corrupt — the log is dirty; "
                "fix it before snapshotting (a snapshot certifies "
                "committed data)")
        offset = end
    return out


# ---------------------------------------------------------------------------
# snapshot: a new file, citing its derivation
# ---------------------------------------------------------------------------
def take_snapshot(log_path: str | Path, backup_dir: str | Path,
                  boundary_event_id: str | None = None) -> dict:
    """Fold the committed prefix into a NEW snapshot file.

    The canonical log is never touched (a test pins its bytes). A
    snapshot at an existing boundary is refused, never overwritten —
    compaction writes new snapshots, m3's discipline, m6's enforcement.
    """
    log_path = Path(log_path)
    if not log_path.exists():
        raise RecoveryError(f"{log_path}: no log — nothing to snapshot")
    data = log_path.read_bytes()
    committed = _scan_committed(data, str(log_path))
    if not committed:
        raise RecoveryError(f"{log_path}: no committed records — "
                            "nothing to snapshot")

    if boundary_event_id is None:
        _, record, covered = committed[-1]
    else:
        match = [(n, r, e) for n, r, e in committed
                 if r.get("event_id") == boundary_event_id]
        if not match:
            raise RecoveryError(
                f"{log_path}: boundary {boundary_event_id} is not a "
                "committed record — a snapshot boundary must end at a "
                "committed log line")
        _, record, covered = match[0]

    prefix = data[:covered]
    digest = hashlib.sha256(prefix).hexdigest()
    backup_dir = Path(backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    name = f"SNAP-{record['event_id']}-{digest[:8]}.json"
    path = backup_dir / name
    if path.exists():
        raise RecoveryError(
            f"{path}: a snapshot for this boundary already exists — "
            "compaction writes new snapshots, never rewrites them")

    manifest = {
        "format": SNAPSHOT_FORMAT,
        "retention_version": RETENTION_VERSION,
        "registry_version": registry.REGISTRY_VERSION,
        "boundary_event_id": record["event_id"],
        "boundary_line": sum(1 for _, _, e in committed if e <= covered),
        "created_at": _now_stamp(datetime.now(timezone.utc).timestamp()),
        "source_log": log_path.name,
        "covered_lines": sum(1 for _, _, e in committed if e <= covered),
        "covered_bytes": len(prefix),
        "covered_prefix_sha256": digest,
        "covered_data": prefix.decode("utf-8"),
    }
    path.write_text(json.dumps(manifest, indent=None, sort_keys=True))
    return {k: v for k, v in manifest.items() if k != "covered_data"} | {
        "path": str(path)}


def load_snapshot(path: str | Path) -> tuple[dict, str]:
    """(manifest, covered_data) — format and version gates, fail-closed
    (m3's discipline: a snapshot from another world is refused, not
    guessed at)."""
    path = Path(path)
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise RecoveryError(f"{path}: unreadable snapshot — {exc}") from exc
    if data.get("format") != SNAPSHOT_FORMAT:
        raise RecoveryError(
            f"{path}: unknown snapshot format {data.get('format')!r} — "
            f"expected {SNAPSHOT_FORMAT!r}; rebuild from the full log")
    major = str(data.get("retention_version", "")).split(".")[0]
    if major != RETENTION_VERSION.split(".")[0]:
        raise RecoveryError(
            f"{path}: snapshot retention major {major} != "
            f"{RETENTION_VERSION} — semantics changed; rebuild from the "
            "full log")
    if data.get("registry_version") != registry.REGISTRY_VERSION:
        raise RecoveryError(
            f"{path}: snapshot built against registry "
            f"{data.get('registry_version')}, current is "
            f"{registry.REGISTRY_VERSION} — the model moved under the "
            "snapshot; rebuild from the full log (R5 versioning is the "
            "migration seam that will relax this)")
    covered = data.get("covered_data")
    if not isinstance(covered, str):
        raise RecoveryError(f"{path}: snapshot carries no covered data")
    manifest = {k: v for k, v in data.items() if k != "covered_data"}
    return manifest, covered


def validate_against_log(manifest: dict, log_path: str | Path) -> None:
    """The snapshot's derivation must still hold in the live log.

    Refuses when the log was truncated below the boundary or altered
    anywhere in the covered prefix. The snapshot is an optimization, so
    the loud refusal names the fallback: full replay from the log, which
    always works."""
    log_path = Path(log_path)
    if not log_path.exists():
        raise RecoveryError(
            f"{log_path}: log is gone — this is a disk-loss restore, not "
            "a validation; use restore()")
    data = log_path.read_bytes()
    covered_bytes = manifest["covered_bytes"]
    if len(data) < covered_bytes:
        raise RecoveryError(
            f"{log_path}: truncated below the snapshot boundary "
            f"({len(data)} < {covered_bytes} bytes) — the log was altered; "
            "the snapshot is an optimization: fall back to full replay "
            "from whatever log remains")
    if hashlib.sha256(data[:covered_bytes]).hexdigest() != \
            manifest["covered_prefix_sha256"]:
        raise RecoveryError(
            f"{log_path}: covered prefix hash mismatch — the log was "
            "altered below the snapshot boundary; fall back to full "
            "replay from the log")


def restore(snapshot_path: str | Path, run_dir: str | Path) -> dict:
    """Rebuild the ingest log from a snapshot after a disk loss.

    Writes a NEW file — it never overwrites a live log (that would not
    be recovery, it would be tampering). The restored bytes are
    validated against the manifest immediately: sha256 and line count
    must match, or the restore is refused and the partial file removed.
    """
    manifest, covered = load_snapshot(snapshot_path)
    run_dir = Path(run_dir)
    target = run_dir / LOG_NAME
    if target.exists():
        raise RecoveryError(
            f"{target}: a log is already present — restore is for lost "
            "logs; refuse to overwrite a live log (that is not recovery)")
    run_dir.mkdir(parents=True, exist_ok=True)
    target.write_text(covered, encoding="utf-8")

    # Validate what was written, against the manifest that promised it.
    data = target.read_bytes()
    if hashlib.sha256(data).hexdigest() != manifest["covered_prefix_sha256"]:
        target.unlink()
        raise RecoveryError(
            f"{target}: restored bytes do not match the snapshot manifest "
            "— restore aborted and cleaned up")
    lines = data.decode("utf-8").splitlines()
    if len(lines) != manifest["covered_lines"]:
        target.unlink()
        raise RecoveryError(
            f"{target}: restored line count {len(lines)} != snapshot "
            f"{manifest['covered_lines']} — restore aborted and cleaned "
            "up")
    return {
        "path": str(target),
        "boundary_event_id": manifest["boundary_event_id"],
        "bytes": len(data),
        "lines": len(lines),
        "sha256": manifest["covered_prefix_sha256"],
    }


# ---------------------------------------------------------------------------
# cadence: line-count driven, deterministic
# ---------------------------------------------------------------------------
def _latest_snapshot(backup_dir: Path) -> dict | None:
    best = None
    for path in sorted(backup_dir.glob("SNAP-*.json")):
        try:
            manifest, _ = load_snapshot(path)
        except RecoveryError:
            continue  # a foreign snapshot in the dir is not this run's cadence
        if best is None or manifest["boundary_line"] > best["boundary_line"]:
            best = manifest | {"path": str(path)}
    return best


def maybe_snapshot(log_path: str | Path, backup_dir: str | Path,
                   every: int = DEFAULT_SNAPSHOT_EVERY,
                   force: bool = False) -> dict | None:
    """Snapshot if the cadence says so: at the next multiple of ``every``
    committed lines past the last snapshot boundary (or immediately when
    there is no snapshot yet). Returns the manifest, or None when the
    cadence is not due — no wall clock, no surprises."""
    log_path = Path(log_path)
    committed = _scan_committed(log_path.read_bytes(), str(log_path)) \
        if log_path.exists() else []
    if not committed:
        return None
    last = _latest_snapshot(Path(backup_dir))
    if last is None or force:
        return take_snapshot(log_path, backup_dir)
    if len(committed) - last["boundary_line"] >= every:
        return take_snapshot(log_path, backup_dir)
    return None


# ---------------------------------------------------------------------------
# retention: blobs expire, recorded; the log never shrinks
# ---------------------------------------------------------------------------
def _blob_records(events: list[dict]) -> list[tuple[dict, str]]:
    """(record, blob_relpath) for every snapshot_captured that cites a
    payload-adjacent blob."""
    out = []
    for r in events:
        payload = r.get("payload") or {}
        if r.get("type") == "snapshot_captured" and payload.get("path"):
            out.append((r, payload["path"]))
    return out


def resolve_citation(record: dict, run_dir: str | Path) -> dict:
    """What a log citation points at, now. A live blob cites its path;
    an expired one degrades to "blob expired" — a citation is never
    broken, it is aged honestly."""
    rel = (record.get("payload") or {}).get("path", "")
    if rel and (Path(run_dir) / rel).exists():
        return {"state": "live", "citation": rel}
    return {"state": "expired", "citation": "blob expired"}


def enforce_retention(run_dir: str | Path, now: float,
                      apply: bool = False) -> dict:
    """Enforce the blob retention window (m3 L5: 30 days hot).

    The canonical log is never pruned — ``log_retention`` is ``forever``
    and stays that way. What retention may reclaim is payload-adjacent
    blobs only, and expiry is recorded in an append-only ledger
    (``retention.jsonl``), never silent. ``apply=False`` (the default)
    is a dry report: nothing is deleted, nothing is written. Already
    recorded expiries are not re-recorded."""
    run_dir = Path(run_dir)
    events, _, _ = health.read_ingest_log(run_dir / LOG_NAME)
    ledger_path = run_dir / LEDGER_NAME
    recorded: set[tuple[str, str]] = set()
    if ledger_path.exists():
        for line in ledger_path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
                recorded.add((row.get("event_id"), row.get("blob")))
            except json.JSONDecodeError:
                pass  # a dirty ledger is named by readers, not rewritten here

    expired = []
    for record, rel in _blob_records(events):
        age = now - (_epoch(record.get("at")) or now)
        if age > BLOB_RETAIN_S and (record["event_id"], rel) not in recorded:
            expired.append({"event_id": record["event_id"], "blob": rel,
                            "age_s": round(age, 1)})

    rows_added = 0
    if apply and expired:
        with open(ledger_path, "a", encoding="utf-8") as fh:
            for item in expired:
                blob_path = run_dir / item["blob"]
                existed = blob_path.exists()
                if existed:
                    blob_path.unlink()
                fh.write(json.dumps({
                    "at": _now_stamp(now),
                    "action": "blob_expired",
                    "event_id": item["event_id"],
                    "blob": item["blob"],
                    "age_s": item["age_s"],
                    "blob_present": existed,
                    "reason": "retention window exceeded (m3 L5 design: "
                              "30 days hot; log_retention is forever)",
                }, sort_keys=True) + "\n")
                rows_added += 1

    return {"expired": expired, "applied": bool(apply and expired),
            "rows_added": rows_added,
            "ledger": str(ledger_path) if apply and expired else None}


# ---------------------------------------------------------------------------
# the drill: snapshot → disk loss → restore → replay → health doc
# ---------------------------------------------------------------------------
def drill(run_dir: str | Path, backup_dir: str | Path,
          feed_n: int = 6, post_restore_n: int = 2) -> dict:
    """The rehearsed recovery drill — milestone 6's exit test.

    Runs against real files in scratch dirs with a deterministic clock
    (same discipline as the chaos suite): feed the pipeline, snapshot
    the committed prefix, lose the disk (delete the log), restore from
    the snapshot, replay fresh wire messages through the real resume
    path, and read the health doc — it must show recovery, with every
    phase citing its evidence."""
    from .chaos.runner import SimClock  # same deterministic clock, one source
    from .lifecycle import LifecycleMonitor

    run_dir, backup_dir = Path(run_dir), Path(backup_dir)
    if (run_dir / LOG_NAME).exists():
        raise RecoveryError(
            f"{run_dir}: a drill needs a clean run dir — a previous "
            "drill's log would lie about freshness; point --run-dir at "
            "a fresh directory")

    report: dict = {"verdict": "PASS", "failures": [], "phases": []}

    def phase(name: str, ok: bool, evidence: dict) -> None:
        report["phases"].append({"phase": name, "ok": ok, **evidence})
        if not ok:
            report["verdict"] = "FAIL"
            report["failures"].append(name)

    clock = SimClock(origin=_DRILL_ORIGIN)
    pipeline = IngestPipeline(run_dir, "drill",
                              clock=lambda: clock.stamp(),
                              method="emulator")
    monitor = LifecycleMonitor(pipeline, clock=clock.epoch)
    sid = pipeline.source_entity_id
    topic = f"{pipeline.root}/mute/state/0"

    # -- phase 1: feed (the world before the loss) --------------------------
    wires = []
    for i in range(feed_n):
        clock.advance(1.0)
        wires.append(monitor.ingest(topic, json.dumps({"val": i})))
    doc_before, _, _ = _doc_for(run_dir, clock.epoch())
    phase("feed", len(wires) == feed_n
          and all(w is not None for w in wires)
          and doc_before["sources"][sid]["state"] == "online",
          {"records": len(wires), "log_bytes": (run_dir / LOG_NAME)
           .stat().st_size,
           "doc_state": doc_before["sources"][sid]["state"]})

    # -- phase 2: snapshot (a new file, citing its derivation) --------------
    snap = take_snapshot(run_dir / LOG_NAME, backup_dir)
    phase("snapshot", Path(snap["path"]).exists()
          and snap["covered_lines"] == feed_n + 1,  # wires + birth record
          {"path": snap["path"], "boundary_event_id": snap["boundary_event_id"],
           "covered_lines": snap["covered_lines"],
           "sha256": snap["covered_prefix_sha256"]})

    # -- phase 3: simulated disk loss ---------------------------------------
    lost_bytes = (run_dir / LOG_NAME).stat().st_size
    (run_dir / LOG_NAME).unlink()
    phase("disk_loss", not (run_dir / LOG_NAME).exists()
          and Path(snap["path"]).exists(),
          {"lost_file": LOG_NAME, "lost_bytes": lost_bytes,
           "backup_survived": snap["path"]})

    # -- phase 4: restore (new file, validated against the manifest) --------
    restored = restore(snap["path"], run_dir)
    phase("restore", restored["bytes"] == snap["covered_bytes"]
          and restored["sha256"] == snap["covered_prefix_sha256"],
          restored)

    # -- phase 5: replay (the real resume path: seq/ids continue) -----------
    pipeline2 = IngestPipeline(run_dir, "drill",
                               clock=lambda: clock.stamp(),
                               method="emulator")
    monitor2 = LifecycleMonitor(pipeline2, clock=clock.epoch)
    clock.advance(1.0)
    after = [monitor2.ingest(f"{pipeline2.root}/mute/state/0",
                             json.dumps({"val": 100 + i}))
             for i in range(post_restore_n)]
    seqs = [w["payload"]["seq"] for w in wires] + \
           [a["payload"]["seq"] for a in after]
    ids = [w["event_id"] for w in wires] + [a["event_id"] for a in after]
    phase("replay", seqs == list(range(1, feed_n + post_restore_n + 1))
          and len(set(ids)) == len(ids),
          {"seqs": seqs, "ids_unique": len(set(ids)) == len(ids),
           "resumed_from": restored["boundary_event_id"]})

    # -- phase 6: the health doc shows recovery ------------------------------
    doc_after, torn, corrupt = _doc_for(run_dir, clock.epoch())
    src = doc_after["sources"][sid]
    phase("health_doc", src["state"] == "online" and src["open_gaps"] == 0
          and not torn and not corrupt,
          {"state": src["state"], "open_gaps": src["open_gaps"],
           "log_torn": torn, "corrupt_lines": corrupt,
           "last_seen_at": src["last_seen_at"]})

    return report


def _doc_for(run_dir: Path, t: float):
    events, torn, corrupt = health.read_ingest_log(run_dir / LOG_NAME)
    return health.health_doc(events, t, torn_tail=torn), torn, corrupt


def drill_transcript(report: dict) -> str:
    """The drill, phase by phase, with its evidence — the recovery
    transcript the gate asks for. Evidence, not vibes: every line cites
    numbers that came off real files."""
    lines = ["recovery drill — " + report["verdict"],
             "=" * 60]
    for p in report["phases"]:
        mark = "ok  " if p["ok"] else "FAIL"
        lines.append(f"[{mark}] {p['phase']}")
        for k, v in p.items():
            if k in ("phase", "ok"):
                continue
            lines.append(f"        {k}: {v}")
    if report["failures"]:
        lines.append(f"failed phases: {', '.join(report['failures'])}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="m6-recovery",
        description="backup/recovery/retention enforcement (ROADMAP 5.5): "
                    "snapshot cadence, replay drill, blob retention")
    sub = ap.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("drill", help="the rehearsed recovery drill "
                                     "(the exit test)")
    d.add_argument("--run-dir", default="run/recovery-drill")
    d.add_argument("--backup-dir", default="run/recovery-drill-backup")
    d.add_argument("--feed-n", type=int, default=6)
    d.add_argument("--post-restore-n", type=int, default=2)

    s = sub.add_parser("snapshot", help="take a snapshot (or report the "
                                        "cadence as not due)")
    s.add_argument("--run-dir", required=True)
    s.add_argument("--backup-dir", required=True)
    s.add_argument("--every", type=int, default=DEFAULT_SNAPSHOT_EVERY)
    s.add_argument("--force", action="store_true")

    r = sub.add_parser("retention", help="enforce the blob retention "
                                         "window (dry by default)")
    r.add_argument("--run-dir", required=True)
    r.add_argument("--now", type=float, default=None,
                   help="epoch seconds for the retention check "
                        "(default: now)")
    r.add_argument("--apply", action="store_true",
                   help="delete expired blobs and record expiries in the "
                        "append-only ledger (default: dry report)")

    args = ap.parse_args(argv)
    try:
        if args.cmd == "drill":
            report = drill(args.run_dir, args.backup_dir,
                           feed_n=args.feed_n,
                           post_restore_n=args.post_restore_n)
            print(drill_transcript(report))
            return 0 if report["verdict"] == "PASS" else 1
        if args.cmd == "snapshot":
            manifest = maybe_snapshot(Path(args.run_dir) / LOG_NAME,
                                      args.backup_dir, every=args.every,
                                      force=args.force)
            if manifest is None:
                print("cadence: not due — no new committed lines past the "
                      "last snapshot boundary")
                return 0
            print(json.dumps(manifest, indent=2, sort_keys=True))
            return 0
        # retention
        import time as _time
        now = args.now if args.now is not None else _time.time()
        result = enforce_retention(args.run_dir, now, apply=args.apply)
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    except RecoveryError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())