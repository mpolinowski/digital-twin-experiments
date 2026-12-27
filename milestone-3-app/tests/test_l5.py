"""L5 — per-event-class retention policy + snapshot/replay rehearsal.

No mocks, no network: real sqlite files, real event logs. The headline is
the recovery rehearsal — a compacted snapshot restored from a real log and
replayed forward MUST come out state-identical to a full replay of the same
log, in every table, on three sources of increasing difficulty:

1. the committed m1 log (263 events, the store of record),
2. the run-m3 pair (266 events + findings sidecar whose one finding is
   resolved THROUGH the log — the ON CONFLICT/resolved-protection path),
3. a mid-log boundary on a seeded scenario log (the tail is non-empty).

Plus the invariants the design promises: the physical log is never mutated
(bytes pinned before/after), snapshots are new files only, and every way
the snapshot's derivation can break (truncation, alteration, torn tail,
foreign versions, existing database) refuses loudly and names the
fallback — full replay from the log, which always works.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from milestone_3_app import registry, retention
from milestone_3_app.process import run_cycle
from milestone_3_app.retention import RetentionError, recover
from milestone_3_app.store import PROJECTORS, Store

APP_DIR = Path(__file__).resolve().parents[1]
M1_LOG = APP_DIR.parent / "milestone-1-app" / "run" / "events.jsonl"
RUN_M3_DIR = APP_DIR.parent / "milestone-1-app" / "run-m3"


def _seeded_scenario_log(tmp_path: Path, scenario: str = "clean",
                         seed: int = 42) -> Path:
    """A real scenario log, built by the real deterministic engine."""
    log = tmp_path / "run" / "events.jsonl"
    store = Store(tmp_path / "run" / "plant.db", log)
    try:
        run_cycle(store, scenario=scenario, seed=seed)
    finally:
        store.close()
    return log


def _copy_log(src: Path, tmp_path: Path, name_dir: str) -> tuple[Path, Path]:
    """Byte-identical copies of a real log (+ sidecar if present) into tmp.

    The physical logs in the repo are evidence, not scratch — retention
    rehearsals never write next to them.
    """
    dst_dir = tmp_path / name_dir
    dst_dir.mkdir(parents=True)
    dst = dst_dir / "events.jsonl"
    dst.write_bytes(src.read_bytes())
    sidecar = src.parent / "findings.jsonl"
    if sidecar.exists():
        (dst_dir / "findings.jsonl").write_bytes(sidecar.read_bytes())
    return dst, dst_dir


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --- the policy covers the declared vocabulary, and only it ---------------------
def test_policy_covers_every_declared_registry_class():
    report = retention.consistency_report()
    assert report["consistent"], report["problems"]
    assert report["registry_version"] == registry.REGISTRY_VERSION
    assert len(registry.CLASSES) == 34
    assert len(retention.POLICIES) == 34


def test_policy_state_agrees_with_the_store_projector_table():
    """The policy declares, the store enforces: projected iff a projector
    exists. A class that drifts between the two is a silent lie."""
    for cls, policy in retention.POLICIES.items():
        if cls in PROJECTORS:
            assert policy.state == retention.STATE_PROJECTED, cls
        else:
            assert policy.state == retention.STATE_LOG_ONLY, cls


def test_log_retention_is_forever_for_every_class():
    """Append-only is an invariant, not a per-class choice — retention
    never prunes canonical lines."""
    for policy in retention.POLICIES.values():
        assert policy.log_retention == retention.LOG_RETENTION


def test_blob_retention_lives_on_snapshot_captured_only():
    """Camera blobs are the only payload-adjacent storage; 30 days hot is
    the design, committed evidence runs pin theirs in the repo."""
    blobbed = [c for c, p in retention.POLICIES.items()
               if p.blob_retain_s is not None]
    assert blobbed == ["snapshot_captured"]
    assert retention.BLOB_RETAIN_S == 30 * 24 * 3600


def test_policy_for_undeclared_class_is_refused():
    """Fail-closed: no policy, no default — an undeclared class must not
    silently inherit retention behavior."""
    with pytest.raises(RetentionError, match="no retention policy"):
        retention.policy_for("not_a_declared_class")


def test_policy_table_is_pure_gate_evidence():
    table = retention.policy_table()
    json.dumps(table)  # gate evidence must be serializable data
    assert table["tiers"] == {"ledger": 27, "lifecycle": 3, "telemetry": 4}
    assert {c["event_class"] for c in table["classes"]} == set(registry.CLASSES)


# --- snapshot mechanics: new files, never a rewrite, never touching the log -----
def test_snapshot_is_a_new_file_and_never_touches_the_log(tmp_path):
    log = _seeded_scenario_log(tmp_path)
    before = _sha256(log)
    manifest = retention.take_snapshot(log)
    snap = Path(manifest["path"])
    assert snap.exists()
    assert _sha256(log) == before, "the physical log must be immutable here"

    data = log.read_bytes()
    assert manifest["covered_bytes"] == len(data)  # default = last committed
    assert manifest["covered_prefix_sha256"] == hashlib.sha256(data).hexdigest()
    assert manifest["boundary_event_id"] == "EV-000263"
    assert manifest["covered_lines"] == 263
    assert manifest["findings_sidecar"] is None  # clean scenario: no sidecar
    assert snap.parent == tmp_path / "run" / "entity-snapshots"


def test_snapshot_at_an_existing_boundary_is_refused_not_overwritten(tmp_path):
    log = _seeded_scenario_log(tmp_path)
    first = retention.take_snapshot(log)
    first_bytes = Path(first["path"]).read_bytes()
    with pytest.raises(RetentionError, match="already exists"):
        retention.take_snapshot(log)
    assert Path(first["path"]).read_bytes() == first_bytes


def test_snapshot_at_a_mid_log_boundary_covers_exactly_the_prefix(tmp_path):
    log = _seeded_scenario_log(tmp_path)
    manifest = retention.take_snapshot(log, boundary_seq=100)
    assert manifest["boundary_event_id"] == "EV-000100"
    assert manifest["covered_lines"] == 100
    prefix = log.read_bytes()[:manifest["covered_bytes"]]
    assert prefix.endswith(b"\n")  # ends at the boundary line's newline
    assert b"EV-000101" not in prefix
    assert hashlib.sha256(prefix).hexdigest() == manifest["covered_prefix_sha256"]


def test_uncommitted_boundary_is_refused(tmp_path):
    log = _seeded_scenario_log(tmp_path)
    with pytest.raises(RetentionError, match="not a committed record"):
        retention.take_snapshot(log, boundary_seq=9999)


# --- the headline: recovery = replay, on real logs -------------------------------
def test_recovery_from_snapshot_matches_full_replay_on_committed_log(tmp_path):
    """The committed m1 log: the store of record itself. Snapshot at the
    final boundary (empty tail) — recovery must still be the state."""
    log, _ = _copy_log(M1_LOG, tmp_path, "m1")
    manifest = retention.take_snapshot(log)
    report = retention.recovery_report(manifest["path"], log)
    assert report["identical"], report
    assert report["total_rows"] > 0
    assert report["boundary_event_id"] == "EV-000263"


def test_recovery_matches_full_replay_on_mid_log_boundary(tmp_path):
    """Seeded scenario, boundary at 60%: the tail is non-empty and the
    folded state + tail must equal the full replay, row for row."""
    log = _seeded_scenario_log(tmp_path)
    manifest = retention.take_snapshot(log, boundary_seq=160)
    report = retention.recovery_report(manifest["path"], log)
    assert report["identical"], report
    assert report["tail_events_replayed"] == 103  # 263 - 160


def test_recovery_matches_on_run_m3_pair_sidecar_resolved_through_log(tmp_path):
    """The hardest equivalence: the findings sidecar says FND-W-001 is
    open (append-only — never rewritten), the log resolves it at
    EV-000266. Snapshot mid-pair: the dump carries the open mirror, the
    tail resolves it, the final sync must not reopen it — and the result
    must equal the full replay, status included."""
    log, _ = _copy_log(RUN_M3_DIR / "events.jsonl", tmp_path, "run-m3")
    manifest = retention.take_snapshot(log, boundary_seq=133)
    report = retention.recovery_report(manifest["path"], log)
    assert report["identical"], report
    assert report["tail_events_replayed"] == 133  # 266 - 133

    recovered = recover(manifest["path"], log, tmp_path / "rec.db")
    try:
        row = recovered.query(
            "SELECT status, event_id FROM findings WHERE finding_id = 'FND-W-001'")
    finally:
        recovered.close()
    assert len(row) == 1
    assert row[0]["status"] == "resolved"
    assert row[0]["event_id"] is None  # sidecar-mirrored row, resolution via log


def test_finding_resolved_after_the_boundary_survives_recovery(tmp_path):
    """A sidecar finding opened before the snapshot and resolved AFTER it:
    the dump carries it open, the tail resolves it, the sidecar re-sync
    must not clobber the resolution."""
    log = _seeded_scenario_log(tmp_path)
    sidecar = log.parent / "findings.jsonl"
    sidecar.write_text(json.dumps({
        "finding_id": "FND-T-001", "source": "watchdog",
        "sentence": "planted timing finding for the retention rehearsal",
        "reported_at": "2026-12-25T12:00:00+00:00", "status": "open",
        "evidence": {"check": "timing_plausibility"},
    }) + "\n")
    store = Store(tmp_path / "run" / "plant.db", log)
    try:
        resolved_id = store.emit("finding_resolved", {
            "finding_id": "FND-T-001", "source": "watchdog",
            "sentence": "planted timing finding for the retention rehearsal",
            "reported_at": "2026-12-25T12:00:00+00:00",
            "resolution": "clock skew at the cut station, adjudicated",
            "resolved_by": "human", "resolved_at": "2026-12-25T13:00:00+00:00",
        })
    finally:
        store.close()
    assert resolved_id == "EV-000264"

    # Boundary at 263: the resolution (264) is strictly after it.
    manifest = retention.take_snapshot(log, boundary_seq=263)
    recovered = recover(manifest["path"], log, tmp_path / "rec.db")
    try:
        row = recovered.query(
            "SELECT status, resolution FROM findings "
            "WHERE finding_id = 'FND-T-001'")
        full = Store(tmp_path / "full.db", log)
        try:
            full.replay()
            full_row = full.query(
                "SELECT status, resolution FROM findings "
                "WHERE finding_id = 'FND-T-001'")
        finally:
            full.close()
    finally:
        recovered.close()
    assert row[0]["status"] == "resolved"
    assert row[0]["resolution"] == "clock skew at the cut station, adjudicated"
    assert [tuple(r) for r in row] == [tuple(r) for r in full_row]


# --- refusals: the derivation can break, and recovery must say so ---------------
def test_truncated_log_below_the_boundary_refuses(tmp_path):
    log = _seeded_scenario_log(tmp_path)
    manifest = retention.take_snapshot(log, boundary_seq=100)
    data = log.read_bytes()
    log.write_bytes(data[:manifest["covered_bytes"] - 10])
    with pytest.raises(RetentionError, match="truncated"):
        recover(manifest["path"], log, tmp_path / "rec.db")


def test_altered_prefix_refuses(tmp_path):
    """One byte changed inside the covered region = the log was rewritten
    under the snapshot. The hash catches it; the refusal names the
    fallback."""
    log = _seeded_scenario_log(tmp_path)
    manifest = retention.take_snapshot(log, boundary_seq=100)
    data = bytearray(log.read_bytes())
    # Flip a byte well inside the prefix (a payload character).
    for i, b in enumerate(data):
        if b == ord("o"):
            data[i] = ord("0")
            break
    log.write_bytes(bytes(data))
    with pytest.raises(RetentionError, match="hash mismatch"):
        recover(manifest["path"], log, tmp_path / "rec.db")


def test_recover_into_an_existing_database_refuses(tmp_path):
    log = _seeded_scenario_log(tmp_path)
    manifest = retention.take_snapshot(log)
    db = tmp_path / "rec.db"
    db.write_bytes(b"not a database")
    with pytest.raises(RetentionError, match="existing database"):
        recover(manifest["path"], log, db)


def test_torn_tail_after_the_boundary_does_not_break_recovery(tmp_path):
    """Crash debris after the boundary is never committed: the store's
    quarantine discipline applies, and recovery still equals the full
    replay of the healed log."""
    log = _seeded_scenario_log(tmp_path)
    manifest = retention.take_snapshot(log, boundary_seq=100)
    with log.open("a") as fh:
        fh.write('{"at": "2026-12-25T10:0')  # mid-write flush, no newline
    report = retention.recovery_report(manifest["path"], log)
    assert report["identical"], report
    assert (log.parent / "events.jsonl.torn").exists()  # debris quarantined


def test_foreign_snapshot_versions_refuse(tmp_path):
    """Format, retention major, registry version: each mismatch refuses
    loudly and names the full-replay fallback."""
    log = _seeded_scenario_log(tmp_path)
    manifest = retention.take_snapshot(log)
    good = json.loads(Path(manifest["path"]).read_text())

    for key, value, match in (
        ("format", "some-other-format/9", "unknown snapshot format"),
        ("retention_version", "2.0.0", "retention major 2"),
        ("registry_version", "0.0.1", "the model moved under the snapshot"),
    ):
        bad = {**good, key: value}
        path = tmp_path / f"bad-{key}.json"
        path.write_text(json.dumps(bad))
        with pytest.raises(RetentionError, match=match):
            retention.load_snapshot(path)


# --- CLI: the same guarantees through the operator's front door -------------------
def test_cli_policy_check_exits_zero():
    assert retention.main(["policy", "--check"]) == 0


def test_cli_policy_prints_one_json_document(capsys):
    """One mode, one document — the table must pipe straight into json."""
    assert retention.main(["policy"]) == 0
    table = json.loads(capsys.readouterr().out)  # would raise on extra data
    assert table["snapshot_format"] == retention.SNAPSHOT_FORMAT
    assert len(table["classes"]) == 34


def test_cli_snapshot_then_rehearse_round_trip(tmp_path, capsys):
    log = _seeded_scenario_log(tmp_path)
    code = retention.main(["snapshot", "--events", str(log),
                           "--boundary-seq", "100"])
    assert code == 0
    manifest = json.loads(capsys.readouterr().out)
    code = retention.main(["rehearse", "--events", str(log),
                           "--snapshot", manifest["path"]])
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["identical"] is True
    assert report["tail_events_replayed"] == 163


def test_cli_rehearse_refusal_exits_one(tmp_path, capsys):
    log = _seeded_scenario_log(tmp_path)
    manifest = retention.take_snapshot(log, boundary_seq=100)
    data = log.read_bytes()
    log.write_bytes(data[:10])  # truncate far below the boundary
    code = retention.main(["rehearse", "--events", str(log),
                           "--snapshot", manifest["path"]])
    assert code == 1
    assert "refused" in capsys.readouterr().err