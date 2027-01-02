"""T3's retention gate: m3's policy, enforced on the new substrate.

The criteria, pinned one by one:

- Compression after the NAMED compress_after window, per-class policy
  on the TELEMETRY side only — the log side is ``forever``, and that
  half is enforced by m6's log-bytes-pinned test, not guessed here.
- Dry report by DEFAULT; ``--apply`` is explicit. A dry run leaves the
  catalog untouched — and the gate reads the catalog back to prove it.
- The canonical log's sha256 is unchanged before/after an apply (the
  log is the immutable record; this suite has no code path that opens
  it for writing, and the pin says so mechanically).
- Expired-blob citations degrade to "blob expired" — m3's rule,
  re-pinned through m6's real resolver.

The substrate is the test database (conftest's ``pg_dsn`` — twin_test
on :5433); the gates never trash the store the twin serves. No server
→ every store test skips by name with the reason printed (mission T1).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from milestone_6_app.recovery import resolve_citation

from milestone_9_app import retention
from milestone_9_app.migrate import migrate
from milestone_9_app.store import StoreError

APP_DIR = Path(__file__).resolve().parents[1]
M1_LOG = APP_DIR.parent / "milestone-1-app" / "run" / "events.jsonl"
POLICY = APP_DIR / "policies" / "retention.json"


@pytest.fixture
def built(clean_dsn, tmp_path):
    """A fresh store, built from the record — retention's subject.

    The catalog starts honest: compression off, no policy jobs (the
    ``clean_dsn`` fixture dropped the vocabulary, and the jobs die
    with the hypertable)."""
    lane = tmp_path / "audit.jsonl"
    lane.write_text("", encoding="utf-8")
    return clean_dsn, migrate(clean_dsn, audit_path=lane)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---------------------------------------------------------------------------
# the policy data — the declared window, pinned
# ---------------------------------------------------------------------------

def test_shipped_policy_carries_the_declared_window():
    # The policy is DATA — and the data says what the mission says:
    # telemetry compresses after the 30-day hot window (m3 L5's, the
    # camera JPEGs' same window) and leaves after 90 days; the log is
    # FOREVER. A drift in the file is a drift in the enforcement.
    doc = retention.load_policy(POLICY)
    assert doc["schema"] == retention.POLICY_SCHEMA
    classes = {item["class"]: item for item in doc["classes"]}
    telemetry = classes["telemetry"]
    assert telemetry["target"] == "readings"
    assert telemetry["compress_after"] == "30 days"
    assert telemetry["drop_after"] == "90 days"
    assert classes["log"]["policy"] == "forever"


# ---------------------------------------------------------------------------
# the dry default — nothing changes, mechanically proven
# ---------------------------------------------------------------------------

def test_dry_report_changes_nothing(built, capsys):
    dsn, store = built
    policy = retention.load_policy(POLICY)

    # GIVEN a fresh store and the declared policy, the pure report
    # lists exactly the work an apply WOULD do — compression off, no
    # jobs, three actions:
    report = retention.plan(store, policy)
    assert report["mode"] == "dry"
    assert report["telemetry"]["compression"]["enabled"] is False
    assert report["telemetry"]["jobs"] == []
    assert report["telemetry"]["actions"] == [
        "enable chunk compression on readings (segmentby device_id, "
        "metric / orderby ts DESC)",
        "add compression policy: compress after 30 days",
        "add retention policy: drop after 90 days"]
    # AND the log half is never touched — the report says so by name:
    assert report["log"]["policy"] == "forever"
    assert "never touched" in report["log"]["action"]

    # WHEN the CLI runs WITHOUT --apply (the default):
    code = retention.main(["--dsn", dsn, "--policy", str(POLICY)])
    err = capsys.readouterr().err
    # THEN it reports dry and changes nothing — and the catalog read-
    # back is the mechanical proof, not the exit code:
    assert code == 0
    assert "DRY REPORT" in err and "nothing changed" in err
    assert store.compression_state()["enabled"] is False
    assert store.policy_jobs() == []


def test_cli_refuses_without_a_dsn(monkeypatch, capsys):
    # No DSN, no run: the refusal names the knob (one knob, one name —
    # the same TWIN_PG_DSN every other entry point reads).
    monkeypatch.delenv(retention.DSN_ENV, raising=False)
    code = retention.main(["--policy", str(POLICY)])
    assert code == 1
    assert "no DSN" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# --apply — explicit, read back, idempotent
# ---------------------------------------------------------------------------

def test_apply_enforces_policy_and_reads_back(built):
    _, store = built
    policy = retention.load_policy(POLICY)

    # WHEN the decision is made explicit:
    report = retention.apply(store, policy)

    # THEN the report names every change it made:
    assert report["mode"] == "applied"
    assert report["applied"][0].startswith("readings: compression enabled")
    assert "compression policy added (job " in report["applied"][1]
    assert "retention policy added (job " in report["applied"][2]

    # AND the state reads back from the catalog — compression enabled
    # with the store's own layout (schema design, never policy data):
    state = store.compression_state()
    assert state["enabled"] is True
    assert state["segmentby"] == "device_id, metric"
    assert state["orderby"].startswith("ts DESC")

    # AND both jobs exist, carrying the DECLARED intervals verbatim —
    # the policy file is data, and the catalog reads it back as data:
    jobs = store.policy_jobs()
    kinds = {job["kind"] for job in jobs}
    assert kinds == {"compression", "retention"}
    by_kind = {job["kind"]: job for job in jobs}
    assert by_kind["compression"]["config"]["compress_after"] == "30 days"
    assert by_kind["retention"]["config"]["drop_after"] == "90 days"
    # The report's own read-back IS the catalog (no stale numbers):
    assert report["telemetry"]["jobs"] == jobs


def test_reapply_is_idempotent_same_jobs_unchanged(built):
    _, store = built
    policy = retention.load_policy(POLICY)

    first = retention.apply(store, policy)
    second = retention.apply(store, policy)

    # THEN the second apply changes nothing: both jobs are already in
    # place (unchanged), the SAME ids are cited, and the config is the
    # same config — idempotence is evidence, not assumption:
    assert second["applied"] == [
        "compression policy already in place (unchanged)",
        "retention policy already in place (unchanged)"]
    first_ids = sorted(job["job_id"]
                       for job in first["telemetry"]["jobs"])
    second_ids = sorted(job["job_id"]
                        for job in second["telemetry"]["jobs"])
    assert first_ids == second_ids
    assert first["telemetry"]["jobs"] == second["telemetry"]["jobs"]
    assert store.compression_state()["enabled"] is True


def test_cli_dry_is_the_default_apply_is_explicit(built, capsys):
    dsn, store = built
    argv = ["--dsn", dsn, "--policy", str(POLICY)]

    # GIVEN the CLI: no flag is a dry report ...
    assert retention.main(argv) == 0
    err = capsys.readouterr().err
    assert "DRY REPORT" in err
    assert store.policy_jobs() == []

    # ... and --apply is the explicit decision that enforces it:
    assert retention.main([*argv, "--apply"]) == 0
    err = capsys.readouterr().err
    assert "APPLYING" in err
    kinds = {job["kind"] for job in store.policy_jobs()}
    assert kinds == {"compression", "retention"}

    # AND a third run reports the policy already in place — the CLI's
    # own honesty about state, not a re-enforcement:
    assert retention.main(argv) == 0
    err = capsys.readouterr().err
    assert "nothing to do — policy already in place" in err


# ---------------------------------------------------------------------------
# malformed policy — refused by name, never guessed at
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("case,expect", [
    ("not_json", "not valid JSON"),
    ("missing_file", "policy file missing"),
    ("stranger_schema", "unknown policy schema"),
    ("no_log_class", "'log' class is missing"),
    ("log_pruned", "FOREVER"),
    ("target_redirected", "not 'readings'"),
    ("bad_interval", "Timescale grammar"),
    ("unknown_class", "unknown class"),
    ("stale_knob", "telemetry class carries unknown key"),
    ("stale_log_key", "log class carries unknown key"),
])
def test_malformed_policies_are_refused_by_name(case, expect, tmp_path):
    # Every refusal below is a decision the policy file tried to make
    # that is NOT a decision: a stranger schema, a pruned log, a
    # redirected target, an ungrammatical interval. Each is refused by
    # name — the CLI never parses a policy into a guess.
    path = tmp_path / "policy.json"
    if case == "not_json":
        path.write_text("{not json at all", encoding="utf-8")
    elif case == "missing_file":
        path = tmp_path / "no-such-policy.json"
    else:
        doc = json.loads(POLICY.read_text(encoding="utf-8"))
        if case == "stranger_schema":
            doc["schema"] = "stranger/9"
        elif case == "no_log_class":
            doc["classes"] = [c for c in doc["classes"]
                              if c["class"] != "log"]
        elif case == "log_pruned":
            next(c for c in doc["classes"]
                 if c["class"] == "log")["policy"] = "30 days"
        elif case == "target_redirected":
            next(c for c in doc["classes"]
                 if c["class"] == "telemetry")["target"] = "events"
        elif case == "bad_interval":
            next(c for c in doc["classes"]
                 if c["class"] == "telemetry")["compress_after"] = "soon"
        elif case == "unknown_class":
            doc["classes"].append({"class": "video", "policy": "forever"})
        elif case == "stale_knob":
            # The dead hot_window precedent: a key the CLI never reads
            # must fail loudly at load, not ride along silently.
            next(c for c in doc["classes"]
                 if c["class"] == "telemetry")["hot_window"] = "7 days"
        elif case == "stale_log_key":
            # Same trap, log side: the class makes one decision, and
            # a key that names no decision fails at load, not silently.
            next(c for c in doc["classes"]
                 if c["class"] == "log")["prune_after"] = "30 days"
        path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(retention.RetentionError, match=expect):
        retention.load_policy(path)


def test_store_rechecks_the_interval_grammar(built):
    # Defense in depth: the boundary validated the grammar at load, and
    # the store re-checks it — data never rides raw into SQL text, even
    # when a caller bypasses the CLI.
    _, store = built
    with pytest.raises(StoreError, match="Timescale grammar"):
        store.add_retention_policy("30 days", "soon")
    with pytest.raises(StoreError, match="Timescale grammar"):
        store.add_retention_policy("soon", "90 days")


# ---------------------------------------------------------------------------
# the canonical log — untouched, mechanically
# ---------------------------------------------------------------------------

def test_canonical_log_sha256_unchanged_by_apply(built):
    # The log class is FOREVER, and this suite's own enforcement: the
    # canonical log's sha256 is identical before and after an apply.
    # The CLI has no code path that opens the log — and the pin proves
    # the claim instead of asserting it.
    _, store = built
    policy = retention.load_policy(POLICY)
    before = _sha256(M1_LOG)
    retention.apply(store, policy)
    assert _sha256(M1_LOG) == before


# ---------------------------------------------------------------------------
# m3's rule, re-pinned — expired blobs degrade honestly
# ---------------------------------------------------------------------------

def test_expired_blob_citation_degrades_to_blob_expired(tmp_path):
    # The telemetry side prunes; the LOG still cites blobs — and a
    # citation is never broken, it is aged honestly (m3 L5's rule,
    # through m6's real resolver): a live blob cites its path, an
    # expired one degrades to "blob expired".
    live = tmp_path / "camera" / "shot.jpg"
    live.parent.mkdir()
    live.write_bytes(b"\xff\xd8\xff")
    record = {"payload": {"path": "camera/shot.jpg"}}
    assert resolve_citation(record, tmp_path) == {
        "state": "live", "citation": "camera/shot.jpg"}

    gone = {"payload": {"path": "camera/gone.jpg"}}
    assert resolve_citation(gone, tmp_path) == {
        "state": "expired", "citation": "blob expired"}

    # And a record with no blob at all is not a broken citation —
    # the same honest answer:
    assert resolve_citation({"payload": {}}, tmp_path) == {
        "state": "expired", "citation": "blob expired"}
