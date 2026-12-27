"""R4 gate tests: backup / recovery / retention enforcement (ROADMAP 5.5).

These tests prove the recovery leg against REAL files in scratch dirs —
no mocks, no fakes: snapshots are real manifests on disk, the "disk
loss" is a real unlink, the restore is real bytes re-read and hashed,
and the drill's health-doc phase reads the doc the health CLI would
build. The invariants under test:

- snapshots are NEW files citing a committed prefix; the canonical log
  is never rewritten by any operation here (a test pins its bytes),
- a snapshot whose derivation no longer holds is refused loudly and
  names the fallback (full replay from the log),
- restore never overwrites a live log — that would be tampering, not
  recovery — and validates what it wrote against the manifest,
- cadence is line-count driven (deterministic; no wall clock),
- retention reclaims payload-adjacent blobs only, expiry is recorded in
  an append-only ledger, and a citation degrades to "blob expired" —
  it never becomes a broken citation,
- the drill runs the full cycle — snapshot → disk loss → restore →
  replay → health doc shows recovery — with evidence per phase.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from milestone_6_app import health, recovery
from milestone_6_app.recovery import (RecoveryError, enforce_retention,
                                      load_snapshot, main, maybe_snapshot,
                                      resolve_citation, restore,
                                      take_snapshot, validate_against_log)

DAY = 24 * 3600


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _write_log(path: Path, lines: list[dict]) -> bytes:
    """Write committed jsonl lines; returns the exact bytes written."""
    data = "".join(json.dumps(row, sort_keys=True) + "\n" for row in lines)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data, encoding="utf-8")
    return data.encode("utf-8")


def _rows(n: int, start: int = 1) -> list[dict]:
    return [{"event_id": f"ING-{i:06d}", "type": "telemetry_read",
             "at": f"2026-01-01T00:00:{i:02d}+00:00",
             "payload": {"seq": start + i - 1}}
            for i in range(start, start + n)]


def _blob_run(tmp_path: Path, at: str) -> Path:
    """A run dir whose log cites one payload-adjacent blob, and the
    blob itself — the smallest world retention can act on."""
    run = tmp_path / "run"
    _write_log(run / "ingest.jsonl", [{
        "event_id": "ING-000001", "type": "snapshot_captured",
        "at": at,
        "payload": {"seq": 1, "path": "snapshots/a.jpg",
                    "sha256": "0" * 64, "bytes": 3},
    }])
    blobs = run / "snapshots"
    blobs.mkdir(parents=True)
    (blobs / "a.jpg").write_bytes(b"jpg")
    return run


def _epoch_of(at: str) -> float:
    return datetime.fromisoformat(at).timestamp()


# ---------------------------------------------------------------------------
# snapshot: new files only, committed prefix only, log never touched
# ---------------------------------------------------------------------------
def test_snapshot_covers_committed_prefix_and_never_touches_the_log(tmp_path):
    # GIVEN a three-line log:
    log = tmp_path / "ingest.jsonl"
    before = _write_log(log, _rows(3))

    # WHEN a snapshot is taken:
    snap = take_snapshot(log, tmp_path / "backup")

    # THEN the log bytes are untouched and the manifest cites the prefix:
    assert log.read_bytes() == before
    assert Path(snap["path"]).exists()
    assert snap["covered_lines"] == 3
    assert snap["covered_prefix_sha256"] == hashlib.sha256(before).hexdigest()
    _, covered = load_snapshot(snap["path"])
    assert covered.encode("utf-8") == before


def test_snapshot_at_an_existing_boundary_is_refused_not_overwritten(tmp_path):
    log = tmp_path / "ingest.jsonl"
    _write_log(log, _rows(3))
    take_snapshot(log, tmp_path / "backup")

    # WHEN a second snapshot is taken at the same boundary:
    # THEN it is refused — compaction writes new snapshots, never rewrites.
    with pytest.raises(RecoveryError, match="already exists"):
        take_snapshot(log, tmp_path / "backup")


def test_snapshot_excludes_a_torn_tail(tmp_path):
    # GIVEN committed lines plus a torn final fragment (no newline):
    log = tmp_path / "ingest.jsonl"
    data = _write_log(log, _rows(3))
    with open(log, "a", encoding="utf-8") as fh:
        fh.write('{"event_id": "ING-000004", "typ')  # torn mid-write

    # WHEN a snapshot is taken:
    snap = take_snapshot(log, tmp_path / "backup")

    # THEN only the committed prefix is covered and the log is untouched:
    assert snap["covered_lines"] == 3
    assert snap["covered_bytes"] == len(data)
    assert log.read_bytes() == data + b'{"event_id": "ING-000004", "typ'


def test_snapshot_refuses_a_dirty_middle_line(tmp_path):
    log = tmp_path / "ingest.jsonl"
    _write_log(log, _rows(2))
    with open(log, "a", encoding="utf-8") as fh:
        fh.write("not json at all\n")
        fh.write(json.dumps(_rows(1, start=4)[0], sort_keys=True) + "\n")

    # WHEN a snapshot is taken over a corrupt line:
    # THEN it refuses — a snapshot certifies committed data, and a dirty
    # log has none it can certify.
    with pytest.raises(RecoveryError, match="corrupt"):
        take_snapshot(log, tmp_path / "backup")


def test_load_snapshot_refuses_foreign_and_stale_snapshots(tmp_path):
    log = tmp_path / "ingest.jsonl"
    _write_log(log, _rows(2))
    snap = take_snapshot(log, tmp_path / "backup")
    manifest = json.loads(Path(snap["path"]).read_text())

    # GIVEN a snapshot from another world (wrong format, wrong registry):
    foreign = dict(manifest, format="someone-elses-snapshot/1")
    p1 = tmp_path / "foreign.json"
    p1.write_text(json.dumps(foreign))
    stale = dict(manifest, registry_version="0.0.0")
    p2 = tmp_path / "stale.json"
    p2.write_text(json.dumps(stale))

    # THEN both are refused, each naming the fallback:
    with pytest.raises(RecoveryError, match="rebuild from the full log"):
        load_snapshot(p1)
    with pytest.raises(RecoveryError, match="model moved"):
        load_snapshot(p2)


# ---------------------------------------------------------------------------
# validation: a snapshot is an optimization; refusal names the fallback
# ---------------------------------------------------------------------------
def test_validate_detects_truncation_and_tampering(tmp_path):
    log = tmp_path / "ingest.jsonl"
    _write_log(log, _rows(3))
    snap = take_snapshot(log, tmp_path / "backup")
    manifest, _ = load_snapshot(snap["path"])

    # GIVEN a log truncated below the boundary:
    short = tmp_path / "short.jsonl"
    short.write_bytes(log.read_bytes()[:60])
    # THEN validation refuses and names full replay as the fallback:
    with pytest.raises(RecoveryError, match="full replay"):
        validate_against_log(manifest, short)

    # GIVEN a log with one flipped byte inside the covered prefix:
    tampered = tmp_path / "tampered.jsonl"
    data = bytearray(log.read_bytes())
    data[5] = ord("X") if data[5] != ord("X") else ord("Y")
    tampered.write_bytes(bytes(data))
    # THEN validation refuses on the hash mismatch:
    with pytest.raises(RecoveryError, match="altered"):
        validate_against_log(manifest, tampered)

    # GIVEN the untouched log: validation passes silently.
    validate_against_log(manifest, log)


# ---------------------------------------------------------------------------
# restore: never overwrites a live log; validates what it wrote
# ---------------------------------------------------------------------------
def test_restore_refuses_to_overwrite_a_live_log(tmp_path):
    log = tmp_path / "src" / "ingest.jsonl"
    _write_log(log, _rows(3))
    snap = take_snapshot(log, tmp_path / "backup")

    live = tmp_path / "live"
    _write_log(live / "ingest.jsonl", _rows(1))

    # WHEN restore finds a log already present:
    # THEN it refuses — overwriting a live log is not recovery.
    with pytest.raises(RecoveryError, match="not recovery"):
        restore(snap["path"], live)
    assert (live / "ingest.jsonl").read_text() != ""


def test_restore_writes_a_validated_new_file(tmp_path):
    log = tmp_path / "src" / "ingest.jsonl"
    before = _write_log(log, _rows(3))
    snap = take_snapshot(log, tmp_path / "backup")
    manifest, covered = load_snapshot(snap["path"])

    # WHEN restoring into an empty run dir:
    result = restore(snap["path"], tmp_path / "restored")

    # THEN the file matches the manifest exactly:
    target = tmp_path / "restored" / "ingest.jsonl"
    assert target.read_bytes() == before == covered.encode("utf-8")
    assert result["sha256"] == manifest["covered_prefix_sha256"]
    assert result["lines"] == 3


# ---------------------------------------------------------------------------
# cadence: line-count driven, deterministic
# ---------------------------------------------------------------------------
def test_cadence_fires_on_committed_lines_not_on_the_clock(tmp_path):
    log = tmp_path / "ingest.jsonl"
    backup = tmp_path / "backup"
    _write_log(log, _rows(3))

    # GIVEN no snapshot yet: the first call is due immediately.
    snap = maybe_snapshot(log, backup, every=3)
    assert snap is not None and snap["covered_lines"] == 3

    # GIVEN 2 more lines (past the boundary, short of the cadence):
    _write_log(log, _rows(5))
    assert maybe_snapshot(log, backup, every=3) is None

    # GIVEN one more line (3 past the boundary):
    _write_log(log, _rows(6))
    snap2 = maybe_snapshot(log, backup, every=3)
    assert snap2 is not None and snap2["covered_lines"] == 6


# ---------------------------------------------------------------------------
# retention: blobs expire (recorded), the log never shrinks
# ---------------------------------------------------------------------------
def test_retention_dry_report_deletes_nothing_and_writes_nothing(tmp_path):
    at = "2026-01-01T00:00:00+00:00"
    run = _blob_run(tmp_path, at)
    log_before = (run / "ingest.jsonl").read_bytes()

    # WHEN retention runs 31 days after the capture, dry (the default):
    result = enforce_retention(run, _epoch_of(at) + 31 * DAY, apply=False)

    # THEN the expiry is reported, the blob lives, no ledger exists:
    assert [e["event_id"] for e in result["expired"]] == ["ING-000001"]
    assert result["applied"] is False and result["rows_added"] == 0
    assert (run / "snapshots" / "a.jpg").exists()
    assert not (run / "retention.jsonl").exists()
    assert (run / "ingest.jsonl").read_bytes() == log_before


def test_retention_apply_removes_the_blob_records_it_and_keeps_the_log(tmp_path):
    at = "2026-01-01T00:00:00+00:00"
    run = _blob_run(tmp_path, at)
    log_before = (run / "ingest.jsonl").read_bytes()
    now = _epoch_of(at) + 31 * DAY

    # WHEN retention is applied:
    result = enforce_retention(run, now, apply=True)

    # THEN the blob is gone, the expiry is recorded, the log is intact:
    assert result["applied"] is True and result["rows_added"] == 1
    assert not (run / "snapshots" / "a.jpg").exists()
    rows = [json.loads(line) for line in
            (run / "retention.jsonl").read_text().splitlines()]
    assert len(rows) == 1
    assert rows[0]["event_id"] == "ING-000001"
    assert rows[0]["blob"] == "snapshots/a.jpg"
    assert rows[0]["blob_present"] is True
    assert rows[0]["age_s"] > 30 * DAY
    assert (run / "ingest.jsonl").read_bytes() == log_before

    # GIVEN a second apply: the recorded expiry is not re-recorded.
    again = enforce_retention(run, now + DAY, apply=True)
    assert again["expired"] == [] and again["rows_added"] == 0
    assert len((run / "retention.jsonl").read_text().splitlines()) == 1


def test_retention_leaves_fresh_blobs_alone(tmp_path):
    at = "2026-01-01T00:00:00+00:00"
    run = _blob_run(tmp_path, at)

    # WHEN retention runs 29 days after the capture:
    result = enforce_retention(run, _epoch_of(at) + 29 * DAY, apply=True)

    # THEN nothing expired and the blob is untouched:
    assert result["expired"] == [] and result["applied"] is False
    assert (run / "snapshots" / "a.jpg").exists()


def test_citation_degrades_honestly_never_breaks(tmp_path):
    at = "2026-01-01T00:00:00+00:00"
    run = _blob_run(tmp_path, at)
    events, _, _ = health.read_ingest_log(run / "ingest.jsonl")
    record = events[0]

    # GIVEN a live blob: the citation resolves to its path.
    assert resolve_citation(record, run) == {"state": "live",
                                             "citation": "snapshots/a.jpg"}

    # GIVEN the blob expired away: the citation degrades, it does not break.
    (run / "snapshots" / "a.jpg").unlink()
    assert resolve_citation(record, run) == {"state": "expired",
                                             "citation": "blob expired"}


# ---------------------------------------------------------------------------
# the drill: the exit test, end to end
# ---------------------------------------------------------------------------
def test_drill_runs_the_full_cycle_with_evidence_per_phase(tmp_path):
    # GIVEN fresh scratch dirs:
    run, backup = tmp_path / "run", tmp_path / "backup"

    # WHEN the drill runs (feed → snapshot → loss → restore → replay → doc):
    report = recovery.drill(run, backup, feed_n=4, post_restore_n=2)

    # THEN every phase passed, each citing evidence off real files:
    assert report["verdict"] == "PASS" and report["failures"] == []
    names = [p["phase"] for p in report["phases"]]
    assert names == ["feed", "snapshot", "disk_loss", "restore",
                     "replay", "health_doc"]
    assert all(p["ok"] for p in report["phases"])

    phases = {p["phase"]: p for p in report["phases"]}
    # the restore reproduced the snapshot byte-for-byte:
    assert phases["restore"]["sha256"] == phases["snapshot"]["sha256"]
    assert phases["restore"]["lines"] == phases["snapshot"]["covered_lines"]
    # replay continued the sequence — no reset, no duplicates:
    assert phases["replay"]["seqs"] == [1, 2, 3, 4, 5, 6]
    assert phases["replay"]["ids_unique"] is True
    # and the health doc shows the recovered world:
    assert phases["health_doc"]["state"] == "online"
    assert phases["health_doc"]["open_gaps"] == 0
    assert phases["health_doc"]["log_torn"] is False

    # the transcript carries the same evidence, phase by phase:
    text = recovery.drill_transcript(report)
    assert "PASS" in text and all(n in text for n in names)


def test_drill_refuses_a_dirty_run_dir(tmp_path):
    # GIVEN a run dir that already holds a log (a previous drill's):
    run = tmp_path / "run"
    _write_log(run / "ingest.jsonl", _rows(2))

    # WHEN the drill is pointed at it:
    # THEN it refuses — a stale log would lie about freshness.
    with pytest.raises(RecoveryError, match="fresh directory"):
        recovery.drill(run, tmp_path / "backup")


# ---------------------------------------------------------------------------
# CLI: honest exit codes
# ---------------------------------------------------------------------------
def test_cli_drill_exits_zero_on_pass_and_one_on_refusal(tmp_path, capsys):
    # GIVEN fresh dirs:
    run, backup = tmp_path / "run", tmp_path / "backup"
    assert main(["drill", "--run-dir", str(run),
                 "--backup-dir", str(backup)]) == 0
    assert "PASS" in capsys.readouterr().out

    # GIVEN a dirty run dir: the drill refuses and exits 1.
    assert main(["drill", "--run-dir", str(run),
                 "--backup-dir", str(backup)]) == 1
    assert "refused" in capsys.readouterr().err


def test_cli_snapshot_reports_manifest_then_cadence(tmp_path, capsys):
    log = tmp_path / "run" / "ingest.jsonl"
    _write_log(log, _rows(3))
    backup = tmp_path / "backup"

    # WHEN the first snapshot is requested: a manifest is printed.
    assert main(["snapshot", "--run-dir", str(tmp_path / "run"),
                 "--backup-dir", str(backup)]) == 0
    out = capsys.readouterr().out
    assert json.loads(out)["covered_lines"] == 3

    # GIVEN the cadence is not due: the second request says so, exits 0.
    assert main(["snapshot", "--run-dir", str(tmp_path / "run"),
                 "--backup-dir", str(backup)]) == 0
    assert "not due" in capsys.readouterr().out


def test_cli_retention_is_dry_by_default_and_applies_on_request(tmp_path, capsys):
    at = "2026-01-01T00:00:00+00:00"
    run = _blob_run(tmp_path, at)
    now = str(_epoch_of(at) + 31 * DAY)

    # GIVEN an expired blob:
    assert main(["retention", "--run-dir", str(run), "--now", now]) == 0
    assert json.loads(capsys.readouterr().out)["applied"] is False
    assert (run / "snapshots" / "a.jpg").exists()

    # WHEN applied: the ledger row lands and the blob goes.
    assert main(["retention", "--run-dir", str(run), "--now", now,
                 "--apply"]) == 0
    capsys.readouterr()
    assert not (run / "snapshots" / "a.jpg").exists()
    assert (run / "retention.jsonl").exists()